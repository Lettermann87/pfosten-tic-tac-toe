#!/usr/bin/env python3
"""Integration test: merge 11footy evidence into legacy players without data loss."""
import json
import lzma
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORTER = ROOT / "scripts" / "sync_11footy.py"

def make_archive(path):
    raw = path.with_suffix(".db")
    con = sqlite3.connect(raw)
    con.executescript("""
      CREATE TABLE players(player_id INTEGER PRIMARY KEY,name TEXT,short_name TEXT,birth_date TEXT,usual_position_group TEXT);
      CREATE TABLE teams(team_id INTEGER PRIMARY KEY,name TEXT,kind TEXT,country TEXT);
      CREATE TABLE competitions(competition_id INTEGER PRIMARY KEY,code TEXT,name TEXT,country TEXT,kind TEXT,tier INTEGER);
      CREATE TABLE seasons(season_id INTEGER PRIMARY KEY,competition_id INTEGER,season INTEGER,name TEXT,first_match_on TEXT,last_match_on TEXT);
      CREATE TABLE player_season_totals(player_id INTEGER,team_id INTEGER,season_id INTEGER,appearances INTEGER,starts INTEGER,minutes INTEGER,goals INTEGER,assists INTEGER);
      CREATE TABLE squad_memberships(player_id INTEGER,team_id INTEGER,from_date TEXT,to_date TEXT,shirt_number INTEGER);
      CREATE TABLE matches(match_id INTEGER PRIMARY KEY,season_id INTEGER);
      CREATE TABLE match_players(match_id INTEGER,team_id INTEGER,player_id INTEGER,minutes_played INTEGER,on_bench INTEGER,started INTEGER);
    """)
    con.executemany("INSERT INTO players VALUES(?,?,?,?,?)", [
        (1, "Alex Example", None, "1990-01-01", "Midfielder"),
        (2, "New Player", None, "1995-01-01", "Forward"),
        (3, "Match Substitute", None, "1997-01-01", "Forward"),
        (4, "Unused Bench", None, "1998-01-01", "Goalkeeper"),
    ])
    con.execute("INSERT INTO teams VALUES(10,'Example FC','club','Germany')")
    con.execute("INSERT INTO competitions VALUES(20,'L1','Test League','Germany','league',1)")
    con.execute("INSERT INTO seasons VALUES(30,20,2020,'2020/21','2020-08-01','2021-05-30')")
    con.execute("INSERT INTO matches VALUES(40,30)")
    con.executemany("INSERT INTO match_players VALUES(?,?,?,?,?,?)", [
        (40,10,3,25,0,0),
        (40,10,4,0,1,0),
    ])
    con.executemany("INSERT INTO player_season_totals VALUES(?,?,?,?,?,?,?,?)", [
        (1,10,30,12,8,900,2,1),
        (2,10,30,5,2,200,1,0),
    ])
    con.commit()
    con.close()
    with lzma.open(path, "wb") as out, raw.open("rb") as src:
        out.write(src.read())

def run_import(cwd, archive):
    subprocess.run([sys.executable, str(IMPORTER), "--archive", str(archive), "--release", "test-fixture"],
                   cwd=cwd, check=True, capture_output=True, text=True)

with tempfile.TemporaryDirectory(prefix="pfosten-11footy-test-") as tmp:
    work = Path(tmp)
    (work / "data").mkdir()
    archive = work / "fixture.db.xz"
    make_archive(archive)
    legacy = {
        "source": "legacy + API-Football",
        "players": [{
            "id": 99, "name": "Alex Example", "source": "api-football",
            "league_stats": [{
                "league": {"name": "API League"}, "team": {"id": 7, "name": "API Club"},
                "season": "2024", "source": "API-Football"
            }],
            "career_history": [{"club": "Historic Club", "source": "legacy"}]
        }]
    }
    (work / "data" / "players.json").write_text(json.dumps(legacy), encoding="utf-8")
    run_import(work, archive)
    first = json.loads((work / "data" / "players.json").read_text(encoding="utf-8"))
    assert len(first["players"]) == 3, "existing player, season-total player and match-only substitute must be imported"
    alex = next(p for p in first["players"] if p["id"] == 99)
    assert any(x.get("source") == "API-Football" for x in alex["league_stats"]), "API-Football rows must survive"
    assert any(x.get("source") == "11footy player_season_totals" for x in alex["league_stats"]), "club appearances must merge into the legacy player"
    assert any(x.get("verified") is True and x.get("appearance_count") == 12 for x in alex["club_spells"]), "verified club spell must be created"
    assert any(x.get("club") == "Historic Club" for x in alex["career_history"]), "legacy career history must survive"
    assert len([p for p in first["players"] if p["name"] == "New Player"]) == 1
    substitute = next(p for p in first["players"] if p["name"] == "Match Substitute")
    assert any(x.get("source") == "11footy match_players (positive minutes)" and x.get("appearances") == 1 for x in substitute["appearance_evidence"]), "positive match minutes must fill missing season totals"
    assert not any(p["name"] == "Unused Bench" for p in first["players"]), "unused bench players must not be imported as appearances"

    run_import(work, archive)
    second = json.loads((work / "data" / "players.json").read_text(encoding="utf-8"))
    alex2 = next(p for p in second["players"] if p["id"] == 99)
    assert len(second["players"]) == 3, "second import must not add duplicates"
    assert sum(x.get("source") == "11footy player_season_totals" for x in alex2["league_stats"]) == 1, "league evidence must be idempotent"
    assert len([x for x in alex2["club_spells"] if x.get("source") == "11footy"]) == 1, "club spells must be idempotent"
    print("11footy importer integration passed: merge, API preservation, verified spells, idempotency.")
