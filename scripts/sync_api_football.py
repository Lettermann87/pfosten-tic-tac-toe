#!/usr/bin/env python3
"""Incremental, quota-conscious API-Football player importer.

Imports one league per scheduled run (up to three pages) and remembers the
next league. Existing player records and per-league statistics are preserved.
"""
from __future__ import annotations
import json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import requests

BASE_URL="https://v3.football.api-sports.io"
API_KEY=os.getenv("API_FOOTBALL_KEY","").strip()
SEASON=int(os.getenv("API_FOOTBALL_SEASON","2024"))
DEFAULT_LEAGUES="39,140,78,135,61,2,3,848,88,94,144,203,179,71,128,253,262,307,40,45"
LEAGUES=[x.strip() for x in os.getenv("API_FOOTBALL_LEAGUES",DEFAULT_LEAGUES).split(",") if x.strip()]
MAX_PAGES=min(3,max(1,int(os.getenv("API_FOOTBALL_MAX_PAGES","3"))))
MAX_REQUESTS=max(1,int(os.getenv("API_FOOTBALL_MAX_REQUESTS","3")))
OUTPUT=Path("data/players.json")

class ApiError(RuntimeError): pass

def api_get(session: requests.Session, params: dict[str,Any]) -> dict[str,Any]:
    response=session.get(f"{BASE_URL}/players",params=params,timeout=30)
    if response.status_code==429: raise ApiError("HTTP 429: API request limit reached")
    response.raise_for_status()
    payload=response.json()
    if payload.get("errors"): raise ApiError(str(payload["errors"]))
    return payload

def normalize(item: dict[str,Any], league_id: str) -> dict[str,Any] | None:
    p=item.get("player") or {}; pid=p.get("id")
    if not pid: return None
    stat=(item.get("statistics") or [{}])[0]
    team,league=stat.get("team") or {},stat.get("league") or {}
    games,goals,cards=stat.get("games") or {},stat.get("goals") or {},stat.get("cards") or {}
    return {"id":pid,"name":p.get("name"),"firstname":p.get("firstname"),"lastname":p.get("lastname"),
      "age":p.get("age"),"nationality":p.get("nationality"),"height":p.get("height"),"weight":p.get("weight"),
      "photo":p.get("photo"),"team":{"id":team.get("id"),"name":team.get("name"),"logo":team.get("logo")},
      "league":{"id":league.get("id") or int(league_id),"name":league.get("name"),"country":league.get("country"),"season":league.get("season") or SEASON},
      "statistics":{"appearances":games.get("appearences"),"lineups":games.get("lineups"),"minutes":games.get("minutes"),
        "position":games.get("position"),"rating":games.get("rating"),"goals":goals.get("total"),"assists":goals.get("assists"),
        "yellow_cards":cards.get("yellow"),"red_cards":cards.get("red")}}

def stat_key(entry: dict[str,Any]) -> str:
    l=entry.get("league") or {}; return f"{l.get('id','?')}:{l.get('season',SEASON)}"

def merge_player(old: dict[str,Any] | None, new: dict[str,Any]) -> dict[str,Any]:
    merged=dict(old or {}); history=list(merged.get("league_stats") or [])
    if merged.get("league") and merged.get("statistics") and not history:
        history.append({"league":merged["league"],"team":merged.get("team"),"statistics":merged["statistics"]})
    snapshot={"league":new["league"],"team":new["team"],"statistics":new["statistics"]}
    key=stat_key(snapshot); history=[x for x in history if stat_key(x)!=key]; history.append(snapshot)
    merged.update(new); merged["league_stats"]=sorted(history,key=stat_key)
    return merged

def load_db() -> tuple[dict[int,dict[str,Any]],dict[str,Any]]:
    if not OUTPUT.exists(): return {},{}
    try:
        raw=json.loads(OUTPUT.read_text(encoding="utf-8"))
        records=raw.get("players",[]) if isinstance(raw,dict) else raw
        players={int(p["id"]):p for p in records if isinstance(p,dict) and p.get("id") is not None}
        return players,raw if isinstance(raw,dict) else {}
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise RuntimeError(f"Existing database cannot be read safely: {exc}") from exc

def main() -> int:
    if not API_KEY: print("Missing API_FOOTBALL_KEY secret",file=sys.stderr); return 2
    if not LEAGUES: print("No leagues configured",file=sys.stderr); return 2
    if SEASON not in (2022,2023,2024): print("Free plan configured for seasons 2022-2024 only",file=sys.stderr); return 2

    players,old=load_db(); before=len(players)
    state=old.get("sync_state") or {}
    league_index=int(state.get("next_league_index",0)) % len(LEAGUES)
    raw_pages=state.get("league_pages") or {}
    league_pages={league:int(raw_pages.get(league,1) or 0) for league in LEAGUES}
    if not any(page>0 for page in league_pages.values()):
        league_pages={league:1 for league in LEAGUES}

    session=requests.Session(); session.headers.update({"x-apisports-key":API_KEY})
    used=0; errors=[]; processed=[]; completed=[]
    next_index=league_index
    # Rotate between leagues on every request. Store a separate page cursor for
    # each league so three daily calls cover three leagues instead of one.
    while used<MAX_REQUESTS:
        chosen=None
        for offset in range(len(LEAGUES)):
            idx=(next_index+offset)%len(LEAGUES)
            if league_pages[LEAGUES[idx]]>0:
                chosen=idx
                break
        if chosen is None:
            # All configured leagues have been scanned; begin a fresh refresh cycle.
            league_pages={league:1 for league in LEAGUES}
            chosen=next_index
        league_id=LEAGUES[chosen]
        page=league_pages[league_id]
        try:
            payload=api_get(session,{"league":league_id,"season":SEASON,"page":page})
            used+=1
        except (requests.RequestException,ValueError,ApiError) as exc:
            errors.append(f"league {league_id}, page {page}: {exc}")
            print(errors[-1],file=sys.stderr)
            break

        for item in payload.get("response") or []:
            record=normalize(item,league_id)
            if record:
                pid=int(record["id"])
                players[pid]=merge_player(players.get(pid),record)

        if league_id not in processed:
            processed.append(league_id)
        paging=payload.get("paging") or {}
        current=int(paging.get("current") or page)
        total=int(paging.get("total") or current)
        if not payload.get("response") or current>=total or page>=MAX_PAGES:
            league_pages[league_id]=0
            completed.append(league_id)
        else:
            league_pages[league_id]=current+1
        next_index=(chosen+1)%len(LEAGUES)
        if used<MAX_REQUESTS:
            time.sleep(1.1)

    if used==0:
        print("No API request completed; database and cursor remain unchanged.")
        return 0

    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    data={**old,"source":"API-Football v3","season":SEASON,
      "updated_at":datetime.now(timezone.utc).isoformat(),"leagues_requested":LEAGUES,
      "leagues_loaded":len(processed),"last_run_leagues":processed,
      "last_run_completed_leagues":completed,"requests_used":used,
      "players_count":len(players),"new_players_this_run":max(0,len(players)-before),
      "sync_state":{"next_league_index":next_index,"next_league_id":LEAGUES[next_index],"league_pages":league_pages},
      "players":sorted(players.values(),key=lambda p:(p.get("name") or "").casefold()),
      "limitations":["The daily request budget is spread across leagues; each league's pages resume on later runs.",
       "At most three result pages are imported per league on the free plan.",
       "One player record per API-Football ID; league_stats retains separate competition seasons.",
       "This is not a complete Transfermarkt database; transfers, honours and full career histories are not imported."],
      "league_errors":errors}
    OUTPUT.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"Processed leagues {processed}; completed {completed}; {len(players)} unique players ({len(players)-before} new); {used} requests. Next league: {LEAGUES[next_index]}.")
    return 0

if __name__=="__main__": raise SystemExit(main())
