#!/usr/bin/env python3
"""Import the 11footy dataset without overwriting legacy player records.

11footy is CC BY-NC 4.0. This importer keeps source IDs namespaced and
stores roster membership separately from competitive appearances.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import lzma
import sqlite3
import urllib.request
import urllib.error
from pathlib import Path

OUT = Path("data/players.json")
RELEASE_API = "https://api.github.com/repos/fm-devlab/11footy-dataset/releases/latest"
ASSET_NAME = "11footy.db.xz"


def get_asset_url() -> tuple[str, str]:
    req = urllib.request.Request(RELEASE_API, headers={"Accept": "application/vnd.github+json", "User-Agent": "pfosten-tic-tac-toe"})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            release = json.load(response)
        asset = next((a for a in release.get("assets", []) if a.get("name") == ASSET_NAME), None)
        if not asset:
            raise RuntimeError(f"Latest release has no {ASSET_NAME} asset")
        return asset["browser_download_url"], release.get("tag_name", "unknown")
    except urllib.error.HTTPError as exc:
        if exc.code != 403:
            raise
        # GitHub's unauthenticated API quota can be exhausted on shared runners.
        # The releases/latest/download endpoint redirects to the current asset
        # without requiring the rate-limited REST API.
        print("GitHub API rate limit reached; using latest-release download redirect.", flush=True)
        return "https://github.com/fm-devlab/11footy-dataset/releases/latest/download/11footy.db.xz", "latest-release-redirect"


def download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "pfosten-tic-tac-toe"})
    with urllib.request.urlopen(req, timeout=180) as response, dest.open("wb") as target:
        while chunk := response.read(1024 * 1024):
            target.write(chunk)


def norm_name(value: str) -> str:
    return " ".join((value or "").casefold().split())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--release", default=None)
    args = parser.parse_args()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if not OUT.exists() and OUT.with_suffix(".json.gz").exists():
        with gzip.open(OUT.with_suffix(".json.gz"), "rt", encoding="utf-8") as source:
            OUT.write_text(source.read(), encoding="utf-8")
    old = json.loads(OUT.read_text(encoding="utf-8"))
    legacy = old.get("players", [])
    legacy_ids = {str(p.get("id")) for p in legacy}
    release = args.release or "provided-archive"

    import tempfile
    with tempfile.TemporaryDirectory(prefix="11footy-") as tmp:
        tmpdir = Path(tmp)
        archive = args.archive
        if archive is None:
            url, release = get_asset_url()
            archive = tmpdir / ASSET_NAME
            print(f"Downloading 11footy release {release}")
            download(url, archive)

        db_path = tmpdir / "11footy.db"
        with lzma.open(archive, "rb") as src, db_path.open("wb") as dst:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)

        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {"players", "teams", "competitions", "seasons", "player_season_totals", "squad_memberships"}
            missing = required - tables
            if missing:
                raise RuntimeError("11footy schema missing tables: " + ", ".join(sorted(missing)))

            players = {int(r["player_id"]): dict(r) for r in con.execute(
                "SELECT player_id,name,short_name,birth_date,usual_position_group FROM players"
            )}
            teams = {int(r["team_id"]): dict(r) for r in con.execute(
                "SELECT team_id,name,kind,country FROM teams"
            )}
            comps = {int(r["competition_id"]): dict(r) for r in con.execute(
                "SELECT competition_id,code,name,country,kind,tier FROM competitions"
            )}
            seasons = {int(r["season_id"]): dict(r) for r in con.execute(
                "SELECT season_id,competition_id,season,name,first_match_on,last_match_on FROM seasons"
            )}

            # Only club competitions; appearances must be greater than zero.
            appearance_rows = con.execute("""
                SELECT pst.player_id,pst.team_id,pst.season_id,pst.appearances,
                       pst.starts,pst.minutes,pst.goals,
                       s.competition_id
                FROM player_season_totals pst
                JOIN seasons s ON s.season_id=pst.season_id
                ORDER BY pst.player_id,pst.season_id,pst.team_id
            """).fetchall()

            by_player: dict[int, list[dict]] = {}
            for row in appearance_rows:
                player_id, team_id = int(row["player_id"]), int(row["team_id"])
                team = teams.get(team_id)
                season = seasons.get(int(row["season_id"]))
                comp = comps.get(int(row["competition_id"]))
                if not team or team.get("kind") != "club" or not season or not comp:
                    continue
                appearances = int(row["appearances"] or 0)
                if appearances <= 0:
                    continue
                by_player.setdefault(player_id, []).append({
                    "team": team["name"], "team_id": team_id,
                    "competition": comp["name"], "competition_code": comp["code"],
                    "season": season["name"] or str(season["season"]),
                    "season_year": season["season"], "season_id": int(row["season_id"]),
                    "appearances": appearances, "starts": int(row["starts"] or 0),
                    "minutes": int(row["minutes"] or 0), "goals": int(row["goals"] or 0),
                    "source": "11footy player_season_totals"
                })

            # Fill gaps in season totals from actual match participation.
            # A player counts only with positive minutes played; unused bench
            # entries (on_bench=1, minutes_played=0) are deliberately excluded.
            # Existing player-season-team totals remain authoritative and are
            # never double-counted.
            match_rows = con.execute("""
                SELECT mp.player_id,mp.team_id,s.season_id,s.season,s.name AS season_name,
                       c.competition_id,c.code AS competition_code,c.name AS competition_name,
                       COUNT(DISTINCT mp.match_id) AS appearances,
                       SUM(COALESCE(mp.minutes_played,0)) AS minutes
                FROM match_players mp
                JOIN matches m ON m.match_id=mp.match_id
                JOIN seasons s ON s.season_id=m.season_id
                JOIN competitions c ON c.competition_id=s.competition_id
                WHERE COALESCE(mp.minutes_played,0)>0
                GROUP BY mp.player_id,mp.team_id,s.season_id,s.season,s.name,
                         c.competition_id,c.code,c.name
                ORDER BY mp.player_id,s.season,mp.team_id
            """).fetchall()
            match_fallback_records = 0
            for row in match_rows:
                pid, tid = int(row["player_id"]), int(row["team_id"])
                team = teams.get(tid)
                if not team or team.get("kind") != "club":
                    continue
                season_id = int(row["season_id"])
                already_covered = any(
                    int(item.get("team_id") or -1) == tid
                    and str(item.get("season_id")) == str(season_id)
                    for item in by_player.get(pid, [])
                )
                if already_covered:
                    continue
                by_player.setdefault(pid, []).append({
                    "team": team["name"], "team_id": tid,
                    "competition": row["competition_name"],
                    "competition_code": row["competition_code"],
                    "season": row["season_name"] or str(row["season"]),
                    "season_year": row["season"],
                    "season_id": season_id,
                    "appearances": int(row["appearances"] or 0),
                    "starts": 0, "minutes": int(row["minutes"] or 0), "goals": 0,
                    "source": "11footy match_players (positive minutes)"
                })
                match_fallback_records += 1

            # National-team finals: only positive appearances in the
            # FIFA World Cup (WC) and UEFA EURO (EURO) count. Squad membership
            # or unused bench presence is not sufficient.
            national_rows = con.execute("""
                SELECT pst.player_id,pst.team_id,pst.season_id,pst.appearances,
                       pst.starts,pst.minutes,pst.goals,pst.assists,
                       c.code AS competition_code
                FROM player_season_totals pst
                JOIN seasons s ON s.season_id=pst.season_id
                JOIN competitions c ON c.competition_id=s.competition_id
                ORDER BY pst.player_id,pst.season_id,pst.team_id
            """).fetchall()
            tournament_file = Path("data/tournaments.json")
            tournament_data = json.loads(tournament_file.read_text(encoding="utf-8")) if tournament_file.exists() else {}
            winner_lookup = {}
            for key in ("world_cup", "euro"):
                for tournament in tournament_data.get(key, []):
                    code = "WC" if key == "world_cup" else "EURO"
                    winner_lookup[(code, int(tournament["year"]))] = tournament.get("winner_country_english") or tournament.get("winner")
            national_by_player: dict[int, list[dict]] = {}
            for row in national_rows:
                pid, tid = int(row["player_id"]), int(row["team_id"])
                team = teams.get(tid)
                season = seasons.get(int(row["season_id"]))
                code = row["competition_code"]
                if not team or team.get("kind") != "nation" or not season or code not in ("WC", "EURO"):
                    continue
                appearances = int(row["appearances"] or 0)
                if appearances <= 0:
                    continue
                year = int(season["season"])
                competition = "FIFA-Weltmeisterschaft" if code == "WC" else "UEFA-Europameisterschaft"
                title = "Weltmeister" if code == "WC" else "Europameister"
                winner = winner_lookup.get((code, year))
                stat = {
                    "competition": competition, "competition_code": code,
                    "year": year, "team": team["name"], "team_country": team.get("country"),
                    "appearances": appearances, "starts": int(row["starts"] or 0),
                    "minutes": int(row["minutes"] or 0), "goals": int(row["goals"] or 0),
                    "assists": int(row["assists"] or 0),
                    "champion": bool(winner and (team.get("name") == winner or team.get("country") == winner)),
                    "source": "11footy player_season_totals"
                }
                national_by_player.setdefault(pid, []).append(stat)

            # Memberships are explicitly NOT treated as appearances.
            membership_rows = con.execute("""
                SELECT player_id,team_id,from_date,to_date,shirt_number
                FROM squad_memberships ORDER BY player_id,from_date
            """).fetchall()
            memberships: dict[int, list[dict]] = {}
            for row in membership_rows:
                pid, tid = int(row["player_id"]), int(row["team_id"])
                team = teams.get(tid)
                if not team or team.get("kind") != "club":
                    continue
                memberships.setdefault(pid, []).append({
                    "team": team["name"], "team_id": tid,
                    "from_date": row["from_date"], "to_date": row["to_date"],
                    "shirt_number": row["shirt_number"],
                    "source": "11footy squad_memberships"
                })

            additions = []
            updated_existing = 0
            by_name = {}
            for person in players.values():
                by_name.setdefault(norm_name(person.get("name") or person.get("short_name") or ""), []).append(int(person["player_id"]))
            legacy_by_external_id = {str(p.get("id")): p for p in legacy if p.get("id") is not None}
            legacy_by_source_id = {}
            legacy_by_name = {}
            for record in legacy:
                if record.get("source") == "11footy" and record.get("source_player_id") is not None:
                    legacy_by_source_id[int(record["source_player_id"])] = record
                legacy_by_name.setdefault(norm_name(record.get("name", "")), []).append(record)

            for pid, person in players.items():
                stats = by_player.get(pid, [])
                member_rows = memberships.get(pid, [])
                if not stats and not member_rows and not national_by_player.get(pid):
                    continue
                external_id = f"11footy:{pid}"
                target = (legacy_by_external_id.get(external_id)
                          or legacy_by_source_id.get(pid))
                # Match a different-source legacy player only when the name
                # is unique in BOTH datasets. Ambiguous names are never merged.
                if target is None:
                    source_matches = by_name.get(norm_name(person.get("name") or person.get("short_name") or ""), [])
                    legacy_matches = legacy_by_name.get(norm_name(person.get("name") or person.get("short_name") or ""), [])
                    if len(source_matches) == 1 and len(legacy_matches) == 1:
                        target = legacy_matches[0]

                unique_teams = {}
                for item in stats:
                    unique_teams[item["team_id"]] = item["team"]
                league_stats = [{
                    "league": {"id": None, "name": item["competition"], "country": None, "season": item["season"]},
                    "team": {"id": item["team_id"], "name": item["team"], "country": teams.get(item["team_id"], {}).get("country"), "logo": None},
                    "statistics": {"appearances": item["appearances"], "position": None},
                    "season": item["season"], "source": item["source"],
                    "starts": item["starts"], "minutes": item["minutes"], "goals": item["goals"]
                } for item in stats]
                club_spells = [{
                    "club_id": item["team_id"], "club_name": item["team"],
                    "from": item["season"], "to": item["season"],
                    "appearance_count": item["appearances"],
                    "evidence_type": "competitive_appearances",
                    "source": "11footy", "verified": True
                } for item in stats]

                if target is None:
                    target = {
                        "id": external_id,
                        "name": person.get("name") or person.get("short_name") or f"Spieler {pid}",
                        "firstname": None, "lastname": None, "nationality": None,
                        "team": {"id": None, "name": None, "logo": None},
                        "league": {"id": None, "name": None, "country": None, "season": None},
                        "statistics": {"position": person.get("usual_position_group")},
                        "league_stats": [], "birth_date": person.get("birth_date"),
                        "source": "11footy", "source_player_id": pid,
                        "career_history": [], "club_spells": [],
                        "squad_memberships": [], "appearance_evidence": []
                    }
                    additions.append(target)
                else:
                    updated_existing += 1

                # Append source evidence idempotently; never replace API-Football
                # or other providers' rows/fields in the existing player record.
                target.setdefault("league_stats", [])
                known_league_rows = {(str(x.get("team", {}).get("id")), str(x.get("season")),
                                      str(x.get("league", {}).get("name")), str(x.get("source")))
                                     for x in target["league_stats"]}
                for row in league_stats:
                    key = (str(row["team"]["id"]), str(row["season"]), str(row["league"]["name"]), str(row["source"]))
                    if key not in known_league_rows:
                        target["league_stats"].append(row)
                        known_league_rows.add(key)
                target.setdefault("club_spells", [])
                known_spells = {(str(x.get("club_id")), str(x.get("from")), str(x.get("source")))
                                for x in target["club_spells"]}
                for spell in club_spells:
                    key = (str(spell["club_id"]), str(spell["from"]), str(spell["source"]))
                    if key not in known_spells:
                        target["club_spells"].append(spell)
                        known_spells.add(key)
                target.setdefault("career_history", [])
                for club_name in sorted(set(unique_teams.values())):
                    if not any(x.get("team") == club_name and x.get("source") == "11footy verified appearances"
                               for x in target["career_history"]):
                        target["career_history"].append({"team": club_name, "source": "11footy verified appearances"})
                target.setdefault("squad_memberships", [])
                known_memberships = {(str(x.get("team_id")), str(x.get("from_date")), str(x.get("to_date")))
                                     for x in target["squad_memberships"]}
                for row in member_rows:
                    key = (str(row.get("team_id")), str(row.get("from_date")), str(row.get("to_date")))
                    if key not in known_memberships:
                        target["squad_memberships"].append(row)
                        known_memberships.add(key)
                target.setdefault("appearance_evidence", [])
                known_evidence = {(str(x.get("team_id")), str(x.get("season_year")), str(x.get("competition_code")),
                                   str(x.get("appearances"))) for x in target["appearance_evidence"]}
                for row in stats:
                    key = (str(row.get("team_id")), str(row.get("season_year")), str(row.get("competition_code")),
                           str(row.get("appearances")))
                    if key not in known_evidence:
                        target["appearance_evidence"].append(row)
                        known_evidence.add(key)

            # Merge national-team tournament appearances only on a unique name
            # match, while preserving any tournament data already present.
            for person in legacy:
                matched = by_name.get(norm_name(person.get("name", "")), [])
                if len(matched) != 1:
                    continue
                stats = national_by_player.get(matched[0], [])
                if not stats:
                    continue
                person.setdefault("national_tournament_stats", [])
                known = {(x.get("competition_code"), x.get("year"), x.get("team")) for x in person["national_tournament_stats"]}
                for stat in stats:
                    key = (stat.get("competition_code"), stat.get("year"), stat.get("team"))
                    if key not in known:
                        person["national_tournament_stats"].append(stat)
                        known.add(key)
                person.setdefault("achievements", [])
                for stat in stats:
                    if stat["champion"]:
                        title = "Weltmeister" if stat["competition_code"] == "WC" else "Europameister"
                        detail = f'{stat["year"]} mit {stat["team"]}'
                        if not any(x.get("title") == title and x.get("detail") == detail for x in person["achievements"]):
                            person["achievements"].append({"title": title, "detail": detail, "source": stat["source"]})

            # Ensure new records also receive their tournament achievements.
            for person in additions:
                pid = person.get("source_player_id")
                stats = national_by_player.get(int(pid), []) if pid is not None else []
                if stats:
                    person.setdefault("national_tournament_stats", [])
                    person.setdefault("achievements", [])
                    for stat in stats:
                        if stat not in person["national_tournament_stats"]:
                            person["national_tournament_stats"].append(stat)
                        if stat["champion"]:
                            title = "Weltmeister" if stat["competition_code"] == "WC" else "Europameister"
                            detail = f'{stat["year"]} mit {stat["team"]}'
                            if not any(x.get("title") == title and x.get("detail") == detail for x in person["achievements"]):
                                person["achievements"].append({"title": title, "detail": detail, "source": stat["source"]})

            merged = legacy + additions
            for person in additions:
                pid = person.get("source_player_id")
                stats = national_by_player.get(int(pid), []) if pid is not None else []
                if stats:
                    person["national_tournament_stats"] = stats
                    person["achievements"] = person.get("achievements", [])
                    for stat in stats:
                        if stat["champion"]:
                            title = "Weltmeister" if stat["competition_code"] == "WC" else "Europameister"
                            detail = f'{stat["year"]} mit {stat["team"]}'
                            if not any(x.get("title") == title and x.get("detail") == detail for x in person["achievements"]):
                                person["achievements"].append({"title": title, "detail": detail, "source": stat["source"]})
            old["players"] = sorted(merged, key=lambda p: norm_name(p.get("name", "")))
            old["players_count"] = len(merged)
            old["elevenfooty"] = {
                "release": release,
                "imported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "players_added": len(additions),
                "players_updated": updated_existing,
                "appearance_records": sum(len(by_player.get(pid, [])) for pid in players),
                "match_player_fallback_records": match_fallback_records,
                "national_tournament_appearance_records": sum(len(national_by_player.get(pid, [])) for pid in players),
                "license": "CC BY-NC 4.0",
                "attribution": "11footy",
                "coverage_note": "Club and senior national-team World Cup/EURO appearance totals are stored separately. Positive competitive appearances qualify; match_players fills missing season totals only when minutes_played > 0. Unused bench and squad memberships do not qualify."
            }
            old["source"] = old.get("source", "Legacy database") + " + 11footy (CC BY-NC 4.0)"
            limitations = old.setdefault("limitations", [])
            note = "11footy is licensed CC BY-NC 4.0; use is limited to non-commercial purposes and requires attribution to 11footy."
            if note not in limitations:
                limitations.append(note)
            OUT.write_text(json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"release": release, "legacy_players_preserved": len(legacy),
                              "players_added": len(additions), "players_updated": updated_existing, "total_players": len(merged),
                              "appearance_records": old["elevenfooty"]["appearance_records"],
                              "national_tournament_appearance_records": old["elevenfooty"]["national_tournament_appearance_records"]}, ensure_ascii=False))
        finally:
            con.close()


if __name__ == "__main__":
    main()
