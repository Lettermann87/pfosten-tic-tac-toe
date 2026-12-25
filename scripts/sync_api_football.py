#!/usr/bin/env python3
"""Quota-conscious player sync from API-Football v3.

The free plan is restricted to three result pages per league. The importer
keeps one player per API-Football ID and preserves separate league/season
statistics so that the same player is not lost when playing in multiple cups.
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

# Major European leagues and cups, plus selected Americas and Asian leagues.
DEFAULT_LEAGUES = (
    "39,140,78,135,61,2,3,848,88,94,144,203,179,71,128,253,262,307,40,45"
)
LEAGUES = [x.strip() for x in os.getenv("API_FOOTBALL_LEAGUES", DEFAULT_LEAGUES).split(",") if x.strip()]
MAX_PAGES = min(3, max(1, int(os.getenv("API_FOOTBALL_MAX_PAGES", "3"))))
MAX_REQUESTS = max(1, int(os.getenv("API_FOOTBALL_MAX_REQUESTS", "75")))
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


def stat_key(entry: dict[str, Any]) -> str:
    league = entry.get("league") or {}
    return f"{league.get('id', 'unknown')}:{league.get('season', SEASON)}"


def merge_player(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing or {})
    history = list(merged.get("league_stats") or [])

    # Migrate the previous one-league format without losing its statistics.
    if merged.get("league") and merged.get("statistics") and not history:
        history.append({
            "league": merged["league"],
            "team": merged.get("team"),
            "statistics": merged["statistics"],
        })

    new_snapshot = {
        "league": incoming.get("league"),
        "team": incoming.get("team"),
        "statistics": incoming.get("statistics"),
    }
    key = stat_key(new_snapshot)
    history = [entry for entry in history if stat_key(entry) != key]
    history.append(new_snapshot)

    # Keep the existing top-level fields for compatibility with the game UI.
    merged.update(incoming)
    merged["league_stats"] = sorted(history, key=stat_key)
    return merged


def load_existing() -> dict[int, dict[str, Any]]:
    if not OUTPUT.exists():
        return {}
    try:
        raw = json.loads(OUTPUT.read_text(encoding="utf-8"))
        records = raw.get("players", []) if isinstance(raw, dict) else raw
        return {
            int(player["id"]): player
            for player in records
            if isinstance(player, dict) and player.get("id") is not None
        }
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(f"Could not safely read existing database: {exc}") from exc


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

    players = load_existing()
    previous_count = len(players)
    session = requests.Session()
    session.headers.update({"x-apisports-key": API_KEY})
    requests_used = 0
    leagues_loaded = 0
    league_errors: list[str] = []

    for league_id in LEAGUES:
        league_ok = False
        for page in range(1, MAX_PAGES + 1):
            if requests_used >= MAX_REQUESTS:
                print(f"Script request cap reached ({MAX_REQUESTS}); remaining leagues deferred.")
                break
            try:
                payload = api_get(session, "players", {"league": league_id, "season": SEASON, "page": page})
                requests_used += 1
            except (requests.RequestException, ValueError, ApiError) as exc:
                message = f"league {league_id}, page {page}: {exc}"
                print(f"Warning: {message}", file=sys.stderr)
                league_errors.append(message)
                break

            response = payload.get("response") or []
            for item in response:
                record = normalize_player(item, league_id)
                if record:
                    player_id = int(record["id"])
                    players[player_id] = merge_player(players.get(player_id), record)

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

    if leagues_loaded == 0 or len(players) == 0:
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
        "new_players_this_run": max(0, len(players) - previous_count),
        "players": sorted(players.values(), key=lambda p: (p.get("name") or "").casefold()),
        "limitations": [
            "Quota-limited player/statistics import; at most three pages per league on the free plan.",
            "One player record is kept per API-Football ID, with separate league_stats entries.",
            "Not a complete Transfermarkt database.",
            "Transfers, honours and full career histories are not imported.",
        ],
        "league_errors": league_errors,
    }
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Saved {len(players)} unique players ({len(players) - previous_count} new) "
        f"from {leagues_loaded}/{len(LEAGUES)} leagues using {requests_used} API calls."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
