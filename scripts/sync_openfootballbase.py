#!/usr/bin/env python3
"""Import OpenFootballBase squad history into the game's compact player database.

The importer reads the latest public release, verifies its manifest checksums,
and adds player/club/season facts without replacing API-Football statistics.
"""
from __future__ import annotations

import hashlib
import io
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
import requests

REPO_API = "https://api.github.com/repos/florentfougeres/OpenFootballBase-Data/releases/latest"
OUTPUT = Path("data/players.json")
USER_AGENT = "PfostenTicTacToe-data-import/1.0"


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    root = destination.resolve()
    for member in archive.getmembers():
        target = (destination / member.name).resolve()
        if target != root and root not in target.parents:
            raise RuntimeError(f"Unsafe archive path: {member.name}")
    archive.extractall(destination)


def load_release_archive(session: requests.Session, work: Path) -> tuple[Path, dict]:
    # The repository's REST API endpoint is not consistently exposed by
    # GitHub's release API; the stable /releases/latest/download URL redirects
    # directly to the current immutable release asset.
    download_url = (
        "https://github.com/florentfougeres/OpenFootballBase-Data/"
        "releases/latest/download/openfootballbase-data.tar.gz"
    )
    archive_path = work / "openfootballbase-data.tar.gz"
    with session.get(download_url, stream=True, timeout=(30, 240)) as download:
        download.raise_for_status()
        final_url = download.url
        with archive_path.open("wb") as out:
            for chunk in download.iter_content(1024 * 1024):
                if chunk:
                    out.write(chunk)
    tag_match = re.search(r"/download/([^/]+)/", final_url)
    tag = tag_match.group(1) if tag_match else "latest"
    release = {
        "tag_name": tag,
        "html_url": f"https://github.com/florentfougeres/OpenFootballBase-Data/releases/tag/{tag}",
    }
    extracted = work / "dataset"
    extracted.mkdir()
    with tarfile.open(archive_path, "r:gz") as archive:
        safe_extract(archive, extracted)
    manifest_path = next(extracted.rglob("manifest.json"), None)
    if not manifest_path:
        raise RuntimeError("OpenFootballBase archive does not contain manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Validate any manifest entries that expose a relative path and SHA-256.
    entries = manifest.get("files", [])
    if isinstance(entries, dict):
        entries = [{"path": k, **(v if isinstance(v, dict) else {"sha256": v})} for k, v in entries.items()]
    for entry in entries:
        rel = entry.get("path") or entry.get("file")
        digest = entry.get("sha256") or entry.get("sha")
        if not rel or not digest:
            continue
        file_path = next(extracted.rglob(Path(rel).name), None)
        if file_path and file_path.is_file():
            actual = hashlib.sha256(file_path.read_bytes()).hexdigest()
            if actual.lower() != str(digest).lower():
                raise RuntimeError(f"SHA-256 mismatch for {rel}")
    return extracted, release

def find_squad_files(root: Path) -> list[Path]:
    files = [p for p in root.rglob("*.parquet") if "squad" in p.parts]
    if not files:
        files = [p for p in root.rglob("*.parquet") if p.parent.name.lower() == "squad"]
    if not files:
        raise RuntimeError("No squad/*.parquet files found in OpenFootballBase release")
    return files


def main() -> int:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {"players": []}
    existing = old.get("players", [])
    with tempfile.TemporaryDirectory(prefix="openfootballbase-") as tmp:
        root, release = load_release_archive(session, Path(tmp))
        squad_files = find_squad_files(root)
        escaped = ", ".join("'" + str(p).replace("'", "''") + "'" for p in squad_files)
        con = duckdb.connect()
        try:
            description = con.execute(
                f"DESCRIBE SELECT * FROM read_parquet([{escaped}], union_by_name=true)"
            ).fetchall()
            columns = {row[0].casefold(): row[0] for row in description}
            def pick(*names):
                return next((columns[n] for n in names if n in columns), None)
            player_col = pick("player", "player_name", "name")
            club_col = pick("club", "club_name", "team")
            if not player_col or not club_col:
                raise RuntimeError("Squad schema is missing player/club columns: " + ", ".join(columns))
            qid_col = pick("player_qid", "wikidata_qid", "qid")
            nationality_col = pick("nationality", "nationality_name")
            position_col = pick("position", "position_label", "position_name")
            league_col = pick("competition", "league", "competition_name", "league_name")
            season_col = pick("season", "season_name")
            confidence_col = pick("confidence",)
            selected = [player_col, club_col]
            for col in (qid_col, nationality_col, position_col, league_col, season_col, confidence_col):
                if col and col not in selected:
                    selected.append(col)
            sql_cols = ", ".join('"' + c.replace('"', '""') + '"' for c in selected)
            rows = []
            for squad_file in squad_files:
                file_path = "'" + str(squad_file).replace("'", "''") + "'"
                season_match = re.search(r"(20\d{2})[-/](\d{2,4})", squad_file.name)
                path_season = (season_match.group(1) + "-" + season_match.group(2)) if season_match else ""
                file_rows = con.execute(
                    f"SELECT {sql_cols} FROM read_parquet({file_path}, union_by_name=true)"
                ).fetchall()
                rows.extend(tuple(row) + (path_season,) for row in file_rows)
        finally:
            con.close()

        ix = {name: i for i, name in enumerate(selected)}
        def val(row, col):
            return row[ix[col]] if col else None

        # Group squad rows by stable Wikidata QID; fall back to a conservative
        # normalized full name only where the source has no QID.
        grouped = {}
        for row in rows:
            name = str(val(row, player_col) or "").strip()
            club = str(val(row, club_col) or "").strip()
            if not name or not club:
                continue
            qid = val(row, qid_col)
            key = "qid:" + str(qid) if qid else "name:" + norm(name)
            if key == "name:":
                continue
            season = val(row, season_col) or row[-1]
            season = str(season or "")
            item = grouped.setdefault(key, {
                "id": "ofb:" + str(qid) if qid else "ofb-name:" + norm(name),
                "name": name, "firstname": None, "lastname": None,
                "nationality": None, "team": {"id": None, "name": club, "logo": None},
                "league": {"id": None, "name": None, "country": None, "season": None},
                "statistics": {"position": None},
                "league_stats": [], "openfootballbase": True,
                "wikidata_qid": str(qid) if qid else None,
            })
            if not item["nationality"] and nationality_col:
                item["nationality"] = val(row, nationality_col)
            position = val(row, position_col) if position_col else None
            league = val(row, league_col) if league_col else None
            snapshot = {
                "league": {"id": None, "name": str(league) if league else None, "country": None, "season": season},
                "team": {"id": None, "name": club, "logo": None},
                "statistics": {"position": str(position) if position else None},
                "season": season,
            }
            signature = (club.casefold(), season, str(position or "").casefold())
            if not any((x.get("team", {}).get("name", "").casefold(), str(x.get("season", "")), str(x.get("statistics", {}).get("position") or "").casefold()) == signature for x in item["league_stats"]):
                item["league_stats"].append(snapshot)
            if season and (not item["league"].get("season") or season > str(item["league"].get("season"))):
                item["team"] = snapshot["team"]
                item["league"] = snapshot["league"]
                item["statistics"] = snapshot["statistics"]

        # Merge exact full-name matches into API-Football records; never merge
        # ambiguous names. QID remains the OpenFootballBase identity.
        api_by_name = defaultdict(list)
        for player in existing:
            full = " ".join(x for x in (player.get("firstname"), player.get("lastname")) if x)
            if full:
                api_by_name[norm(full)].append(player)
            if player.get("name"):
                api_by_name[norm(player["name"])].append(player)
        imported = 0
        for item in grouped.values():
            qid = item.get("wikidata_qid")
            target = next((p for p in existing if qid and p.get("wikidata_qid") == qid), None)
            if target is None:
                matches = api_by_name.get(norm(item["name"]), [])
                unique = {id(p): p for p in matches}
                if len(unique) == 1:
                    target = next(iter(unique.values()))
                else:
                    existing.append(item)
                    imported += 1
                    continue
            target["openfootballbase"] = True
            if qid:
                target["wikidata_qid"] = qid
            target["openfootballbase_stats"] = item["league_stats"]
            if not target.get("nationality"):
                target["nationality"] = item.get("nationality")
            history = list(target.get("league_stats") or [])
            for snap in item["league_stats"]:
                key = (snap["team"]["name"], snap.get("season"))
                if not any((x.get("team") or {}).get("name") == key[0] and str(x.get("season", "")) == str(key[1]) for x in history):
                    history.append(snap)
            target["league_stats"] = history

    old.update({
        "source": "API-Football v3 + OpenFootballBase",
        "openfootballbase_release": release.get("tag_name"),
        "openfootballbase_release_url": release.get("html_url"),
        "openfootballbase_updated_at": datetime.now(timezone.utc).isoformat(),
        "openfootballbase_players_imported": imported,
        "players_count": len(existing),
        "players": sorted(existing, key=lambda p: (p.get("name") or "").casefold()),
    })
    old.setdefault("limitations", [])
    old["limitations"] = [x for x in old["limitations"] if "OpenFootballBase" not in x]
    old["limitations"].append(
        "OpenFootballBase adds historical squad membership, club, position and nationality where available. Coverage is limited to published squads; career statistics, transfers and honours are not all represented as playable categories."
    )
    OUTPUT.write_text(json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OpenFootballBase {release.get('tag_name')}: {len(grouped)} unique squad players; {imported} added; total {len(existing)}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"OpenFootballBase import failed: {exc}", file=sys.stderr)
        raise
