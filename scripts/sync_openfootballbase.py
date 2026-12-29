#!/usr/bin/env python3
"""Import OpenFootballBase career spells into the game's player database.

Downloads are handled by the workflow (gh release download), so the exact
asset name from the latest public release is used rather than guessing it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
import tempfile
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import duckdb

OUTPUT = Path("data/players.json")


def norm(value: object) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.getmembers():
        target = (destination / member.name).resolve()
        if target != root and root not in target.parents:
            raise RuntimeError(f"Unsafe archive path: {member.name}")
    archive.extractall(destination, filter="data")


def parquet_files(root: Path, table: str) -> list[Path]:
    return [p for p in root.rglob("*.parquet")
            if table in {part.casefold() for part in p.parts[:-1]}
            or p.stem.casefold().startswith(table.casefold() + ".")
            or p.stem.casefold() == table.casefold()]


def columns_for(con: duckdb.DuckDBPyConnection, files: list[Path]) -> dict[str, str]:
    if not files:
        return {}
    paths = "[" + ",".join("'" + str(p).replace("'", "''") + "'" for p in files) + "]"
    return {row[0].casefold(): row[0] for row in con.execute(
        f"DESCRIBE SELECT * FROM read_parquet({paths}, union_by_name=true)"
    ).fetchall()}


def pick(columns: dict[str, str], *names: str) -> str | None:
    return next((columns[n] for n in names if n in columns), None)


def read_table(con: duckdb.DuckDBPyConnection, files: list[Path]):
    if not files:
        return [], {}
    paths = "[" + ",".join("'" + str(p).replace("'", "''") + "'" for p in files) + "]"
    cols = columns_for(con, files)
    return con.execute(
        f"SELECT * FROM read_parquet({paths}, union_by_name=true)"
    ).fetchdf().to_dict("records"), cols


def verify_manifest(root: Path) -> dict:
    manifests = list(root.rglob("manifest.json"))
    if not manifests:
        raise RuntimeError("OpenFootballBase archive has no manifest.json")
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    entries = manifest.get("files", [])
    if isinstance(entries, dict):
        entries = [{"path": k, **(v if isinstance(v, dict) else {"sha256": v})}
                   for k, v in entries.items()]
    checked = 0
    for entry in entries:
        rel = entry.get("path") or entry.get("file")
        digest = entry.get("sha256") or entry.get("sha")
        if not rel or not digest:
            continue
        candidates = list(root.rglob(Path(rel).name))
        if not candidates:
            raise RuntimeError(f"Manifest file missing: {rel}")
        actual = hashlib.sha256(candidates[0].read_bytes()).hexdigest()
        if actual.lower() != str(digest).lower():
            raise RuntimeError(f"SHA-256 mismatch for {rel}")
        checked += 1
    print(f"Manifest verified: {checked} files.")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    if not args.archive.is_file():
        raise RuntimeError(f"Archive not found: {args.archive}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {"players": []}
    existing = old.get("players", [])
    by_qid = {str(p.get("wikidata_qid")): p for p in existing if p.get("wikidata_qid")}
    by_name: dict[str, list[dict]] = defaultdict(list)
    for p in existing:
        full = " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x)
        if full:
            by_name[norm(full)].append(p)
        if p.get("name"):
            by_name[norm(p["name"])].append(p)

    with tempfile.TemporaryDirectory(prefix="ofb-import-") as tmp:
        root = Path(tmp) / "dataset"
        root.mkdir()
        with tarfile.open(args.archive, "r:gz") as tf:
            safe_extract(tf, root)
        manifest = verify_manifest(root)

        careers = parquet_files(root, "career")
        profiles = parquet_files(root, "player_profile")
        clubs = parquet_files(root, "club")
        if not careers:
            raise RuntimeError("No career/*.parquet files found in release archive.")

        con = duckdb.connect()
        try:
            career_rows, cc = read_table(con, careers)
            profile_rows, pc = read_table(con, profiles)
            club_rows, bc = read_table(con, clubs)
        finally:
            con.close()

        # Build identity/name lookups for schemas where career rows only carry IDs.
        profile_by_id = {}
        for row in profile_rows:
            pid = pick(pc, "player_id", "id")
            if pid and row.get(pid) is not None:
                profile_by_id[str(row[pid])] = row
        club_by_id = {}
        for row in club_rows:
            cid = pick(bc, "club_id", "id")
            if cid and row.get(cid) is not None:
                club_by_id[str(row[cid])] = row

        player_name_col = pick(cc, "player_name", "name", "player")
        club_name_col = pick(cc, "club_name", "name_club", "club")
        player_id_col = pick(cc, "player_id")
        club_id_col = pick(cc, "club_id")
        player_qid_col = pick(cc, "player_qid", "wikidata_qid")
        club_qid_col = pick(cc, "club_qid")
        start_col = pick(cc, "start_year", "year_start", "from_year")
        end_col = pick(cc, "end_year", "year_end", "to_year")
        if not player_name_col and not (player_id_col and profile_by_id):
            raise RuntimeError("Career schema has no player name or joinable player_id. "
                               f"Columns: {', '.join(cc.values())}")
        if not club_name_col and not (club_id_col and club_by_id):
            raise RuntimeError("Career schema has no club name or joinable club_id. "
                               f"Columns: {', '.join(cc.values())}")

        def profile_name(row):
            if player_name_col and row.get(player_name_col):
                return str(row[player_name_col]).strip()
            profile = profile_by_id.get(str(row.get(player_id_col)))
            if not profile:
                return ""
            return str(profile.get(pick(pc, "name_en", "name", "label", "name_fr")) or "").strip()

        def club_name(row):
            if club_name_col and row.get(club_name_col):
                return str(row[club_name_col]).strip()
            club = club_by_id.get(str(row.get(club_id_col)))
            if not club:
                return ""
            return str(club.get(pick(bc, "name_en", "name", "label", "name_fr")) or "").strip()

        grouped: dict[str, dict] = {}
        source_rows = 0
        for row in career_rows:
            name, club = profile_name(row), club_name(row)
            if not name or not club:
                continue
            qid = row.get(player_qid_col) if player_qid_col else None
            if not qid and player_id_col:
                profile = profile_by_id.get(str(row.get(player_id_col)), {})
                qid_col = pick(pc, "wikidata_qid", "player_qid")
                qid = profile.get(qid_col) if qid_col else None
            key = "qid:" + str(qid) if qid else "name:" + norm(name)
            if key == "name:":
                continue
            start = row.get(start_col) if start_col else None
            end = row.get(end_col) if end_col else None
            years = [str(x) for x in (start, end) if x is not None]
            season = "-".join(years) if len(years) == 2 and years[0] != years[1] else (years[0] if years else "")
            item = grouped.setdefault(key, {"name": name, "qid": str(qid) if qid else None, "clubs": {}})
            club_key = norm(club)
            entry = item["clubs"].setdefault(club_key, {"name": club, "seasons": set()})
            if season:
                entry["seasons"].add(season)
            source_rows += 1

        imported = 0
        merged = 0
        career_clubs = 0
        for item in grouped.values():
            qid = item["qid"]
            target = by_qid.get(qid) if qid else None
            if target is None:
                matches = {id(p): p for p in by_name.get(norm(item["name"]), [])}
                if len(matches) == 1:
                    target = next(iter(matches.values()))
            if target is None:
                target = {
                    "id": "ofb:" + qid if qid else "ofb-name:" + norm(item["name"]),
                    "name": item["name"], "firstname": None, "lastname": None,
                    "nationality": None, "team": {"id": None, "name": None, "logo": None},
                    "league": {"id": None, "name": None, "country": None, "season": None},
                    "statistics": {"position": None}, "league_stats": [],
                    "openfootballbase": True
                }
                existing.append(target)
                imported += 1
            else:
                merged += 1
            if qid:
                target["wikidata_qid"] = qid
                by_qid[qid] = target
            target["openfootballbase"] = True
            # Preserve career data from other sources; OpenFootballBase career
            # listings prove historical membership, not competitive appearances.
            target.setdefault("career_history", [])
            target.setdefault("club_spells", [])
            history = list(target.get("league_stats") or [])
            for club in item["clubs"].values():
                seasons = sorted(club["seasons"])
                career_clubs += 1
                if not any(x.get("club", "").casefold() == club["name"].casefold()
                           and x.get("source") == "OpenFootballBase"
                           and x.get("seasons") == seasons for x in target["career_history"]):
                    target["career_history"].append({
                        "club": club["name"], "seasons": seasons,
                        "source": "OpenFootballBase"
                    })
                if not any(x.get("club_name", "").casefold() == club["name"].casefold()
                           and x.get("source") == "OpenFootballBase" for x in target["club_spells"]):
                    target["club_spells"].append({
                        "club_id": None, "club_name": club["name"],
                        "from": seasons[0] if seasons else None,
                        "to": seasons[-1] if seasons else None,
                        "appearance_count": None,
                        "evidence_type": "career_membership_only",
                        "source": "OpenFootballBase", "verified": False
                    })
                # The game's existing club-vs-club matcher reads team.name
                # from league_stats. Add one deduplicated historical club entry.
                snapshot = {
                    "league": {"id": None, "name": "Karriere (OpenFootballBase)",
                               "country": None, "season": seasons[-1] if seasons else None},
                    "team": {"id": None, "name": club["name"], "logo": None},
                    "statistics": {"position": None},
                    "season": seasons[-1] if seasons else None,
                    "source": "OpenFootballBase career"
                }
                if not any((x.get("team") or {}).get("name", "").casefold() == club["name"].casefold()
                           and x.get("source") == "OpenFootballBase career" for x in history):
                    history.append(snapshot)
            target["league_stats"] = history

    old.update({
        "source": "API-Football v3 + OpenFootballBase careers",
        "openfootballbase_release": manifest.get("release") or manifest.get("version") or "latest",
        "openfootballbase_updated_at": datetime.now(timezone.utc).isoformat(),
        "openfootballbase_career_rows_read": source_rows,
        "openfootballbase_players_matched": merged,
        "openfootballbase_players_added": imported,
        "openfootballbase_career_clubs": career_clubs,
        "players_count": len(existing),
        "players": sorted(existing, key=lambda p: (p.get("name") or "").casefold()),
    })
    old.setdefault("limitations", [])
    old["limitations"] = [x for x in old["limitations"]
                          if "OpenFootballBase" not in x]
    old["limitations"].append(
        "OpenFootballBase career spells add historical club membership. Career coverage "
        "depends on source pages and is not proof of match appearances in every season."
    )
    OUTPUT.write_text(json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OpenFootballBase: {source_rows} career rows read; {len(grouped)} players; "
          f"{merged} matched; {imported} added; {career_clubs} club spells; "
          f"{len(existing)} total players.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"OpenFootballBase import failed: {exc}", file=sys.stderr)
        raise
