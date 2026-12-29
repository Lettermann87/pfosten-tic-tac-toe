#!/usr/bin/env python3
"""Build compact, gzip-compressed player shards for memory-friendlier mobile loading."""
import gzip, json, sys
from pathlib import Path

SOURCE = Path("data/players.json")
OUT = Path("data")
CHUNK_SIZE = 2000
KEEP = {
    "id", "name", "firstname", "lastname", "nationality", "team", "league",
    "statistics", "league_stats", "photo", "achievements", "verified_clubs",
    "achievement_sources", "tournament_stats", "national_tournament_stats",
    "career_history", "club_spells", "squad_memberships", "appearance_evidence", "wikidata_qid",
    "source", "source_player_id", "birth_date"
}

def main():
    if not SOURCE.exists():
        raise FileNotFoundError("data/players.json is required to build player shards")
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    people = data.get("players") or []
    if not people:
        raise RuntimeError("Refusing to publish an empty player database")
    for old in OUT.glob("players-[0-9][0-9][0-9].json.gz"):
        old.unlink()
    chunks = []
    for start in range(0, len(people), CHUNK_SIZE):
        batch = [{k: v for k, v in p.items() if k in KEEP and v is not None} for p in people[start:start+CHUNK_SIZE]]
        name = f"players-{len(chunks):03d}.json.gz"
        payload = json.dumps({"players": batch}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with (OUT / name).open("wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=9, mtime=0) as zipped:
                zipped.write(payload)
        chunks.append(name)
    metadata = {k: v for k, v in data.items() if k != "players"}
    metadata.update({"players_count": len(people), "chunk_count": len(chunks),
                     "chunk_size": CHUNK_SIZE, "chunks": chunks,
                     "storage_format": "compact-gzip-shards-v1"})
    (OUT / "players-manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"players": len(people), "chunks": len(chunks), "chunk_size": CHUNK_SIZE}))

if __name__ == "__main__":
    try: main()
    except Exception as exc:
        print(f"Shard build failed: {exc}", file=sys.stderr)
        raise
