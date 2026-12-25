#!/usr/bin/env python3
"""Quota-conscious player sync from API-Football v3.

Required: API_FOOTBALL_KEY
Optional:
  API_FOOTBALL_SEASON=2024 (Free plan supports 2022-2024)
  API_FOOTBALL_LEAGUES=39,140,78,135,61
  API_FOOTBALL_MAX_PAGES=3
  API_FOOTBALL_MAX_REQUESTS=80
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://v3.football.api-sports.io"
API_KEY = os.getenv("API_FOOTBALL_KEY", "").strip()
SEASON = int(os.getenv("API_FOOTBALL_SEASON", "2024"))
LEAGUES = [x.strip() for x in os.getenv("API_FOOTBALL_LEAGUES", "39,140,78,135,61").split(",") if x.strip()]
MAX_PAGES = min(3, max(1, int(os.getenv("API_FOOTBALL_MAX_PAGES", "3"))))
MAX_REQUESTS = max(1, int(os.getenv("API_FOOTBALL_MAX_REQUESTS", "80")))
OUTPUT = Path("data/players.json")


class ApiError(RuntimeError):
    pass


def api_get(session: requests.Session, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    response = session.get(f"{BASE_URL}/{endpoint}", params=params, timeout=30)
    if response.status_code == 429:
        raise ApiError("HTTP 429: API request limit reached.")
    response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise ApiError(f"API-Football error for {endpoint}: {payload['errors']}")
    return payload


def normalize_player(item: dict[str, Any], league_id: str) -> dict[str, Any] | None:
    player = item.get("player") or {}
    player_id = player.get("id")
    if not player_id:
        return None
    stat = (item.get("statistics") or [{}])[0]
    team, league = stat.get("team") or {}, stat.get("league") or {}
    games, goals, cards = stat.get("games") or {}, stat.get("goals") or {}, stat.get("cards") or {}
    return {
        "id": player_id,
        "name": player.get("name"),
        "firstname": player.get("firstname"),
        "lastname": player.get("lastname"),
        "age": player.get("age"),
        "nationality": player.get("nationality"),
        "height": player.get("height"),
        "weight": player.get("weight"),
        "photo": player.get("photo"),
        "team": {"id": team.get("id"), "name": team.get("name"), "logo": team.get("logo")},
        "league": {
            "id": league.get("id") or int(league_id),
            "name": league.get("name"),
            "country": league.get("country"),
            "season": league.get("season") or SEASON,
        },
        "statistics": {
            "appearances": games.get("appearences"),
            "lineups": games.get("lineups"),
            "minutes": games.get("minutes"),
            "position": games.get("position"),
            "rating": games.get("rating"),
            "goals": goals.get("total"),
            "assists": goals.get("assists"),
            "yellow_cards": cards.get("yellow"),
            "red_cards": cards.get("red"),
        },
    }


def main() -> int:
    if not API_KEY:
        print("Missing API_FOOTBALL_KEY environment variable.", file=sys.stderr)
        return 2
    if not LEAGUES:
        print("No league IDs configured.", file=sys.stderr)
        return 2
    if SEASON not in (2022, 2023, 2024):
        print("Free API-Football plans support seasons 2022, 2023 and 2024 only.", file=sys.stderr)
        return 2

    session = requests.Session()
    session.headers.update({"x-apisports-key": API_KEY})
    players: dict[int, dict[str, Any]] = {}
    requests_used = 0
    leagues_loaded = 0

    for league_id in LEAGUES:
        league_ok = False
        for page in range(1, MAX_PAGES + 1):
            if requests_used >= MAX_REQUESTS:
                print(f"Script request cap reached ({MAX_REQUESTS}).")
                break
            try:
                payload = api_get(session, "players", {"league": league_id, "season": SEASON, "page": page})
                requests_used += 1
            except (requests.RequestException, ValueError, ApiError) as exc:
                print(f"Warning: league {league_id}, page {page}: {exc}", file=sys.stderr)
                break
            response = payload.get("response") or []
            for item in response:
                record = normalize_player(item, league_id)
                if record:
                    players[record["id"]] = record
            paging = payload.get("paging") or {}
            current = int(paging.get("current") or page)
            total = int(paging.get("total") or current)
            league_ok = True
            if not response or current >= total:
                break
            time.sleep(1.2)
        if league_ok:
            leagues_loaded += 1
        if requests_used < MAX_REQUESTS:
            time.sleep(1.2)

    if leagues_loaded == 0 or not players:
        print("No usable player data returned; existing database left unchanged.", file=sys.stderr)
        return 1

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "source": "API-Football v3",
        "season": SEASON,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "leagues_requested": LEAGUES,
        "leagues_loaded": leagues_loaded,
        "requests_used": requests_used,
        "players_count": len(players),
        "players": sorted(players.values(), key=lambda p: (p.get("name") or "").casefold()),
        "limitations": [
            "Quota-limited player/statistics import.",
            "Not a complete Transfermarkt database.",
            "Transfers, honours and full career histories are not imported.",
        ],
    }
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(players)} players from {leagues_loaded} league(s) using {requests_used} API calls.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
