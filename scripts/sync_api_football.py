

import json

import os

import time

from pathlib import Path

import requests

API_KEY = os.environ.get("API_FOOTBALL_KEY")

if not API_KEY:

    raise SystemExit("API_FOOTBALL_KEY fehlt!")

BASE_URL = "https://v3.football.api-sports.io"

DATA_FILE = Path("data/players.json")

LEAGUES = [39, 140, 135, 78, 61]

SEASONS = [2024, 2025]

MAX_REQUESTS = 80

REQUEST_DELAY = 6.2

headers = {"x-apisports-key": API_KEY}

requests_made = 0

def api_get(endpoint, params):

    global requests_made

    if requests_made >= MAX_REQUESTS:

        return None

    response = requests.get(

        f"{BASE_URL}/{endpoint}",

        headers=headers,

        params=params,

        timeout=30

    )

    requests_made += 1

    response.raise_for_status()

    payload = response.json()

    if payload.get("errors"):

        raise RuntimeError(payload["errors"])

    time.sleep(REQUEST_DELAY)

    return payload

def main():

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)

    if DATA_FILE.exists():

        players = json.loads(

            DATA_FILE.read_text(encoding="utf-8")

        )

    else:

        players = []

    by_id = {

        str(player["id"]): player

        for player in players

        if player.get("id") is not None

    }

    for league in LEAGUES:

        for season in SEASONS:

            page = 1

            while requests_made < MAX_REQUESTS:

                payload = api_get(

                    "players",

                    {

                        "league": league,

                        "season": season,

                        "page": page

                    }

                )

                if payload is None:

                    break

                for item in payload.get("response", []):

                    player = item.get("player", {})

                    if player.get("id") is None:

                        continue

                    by_id[str(player["id"])] = {

                        "id": player.get("id"),

                        "name": player.get("name"),

                        "firstname": player.get("firstname"),

                        "lastname": player.get("lastname"),

                        "nationality": player.get("nationality"),

                        "age": player.get("age"),

                        "photo": player.get("photo"),

                        "statistics": item.get("statistics", []),

                        "source": "API-Football"

                    }

                paging = payload.get("paging", {})

                if page >= paging.get("total", page):

                    break

                page += 1

    DATA_FILE.write_text(

        json.dumps(

            list(by_id.values()),

            ensure_ascii=False,

            indent=2

        ),

        encoding="utf-8"

    )

    print(

        f"{len(by_id)} Spieler gespeichert. "

        f"API-Anfragen: {requests_made}"

    )

if __name__ == "__main__":

    main()
