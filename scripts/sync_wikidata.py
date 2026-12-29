#!/usr/bin/env python3
"""Import football player/team links from Wikidata in small, retryable batches."""
import gzip,json,re,sys,time,unicodedata
from datetime import datetime,timezone
from pathlib import Path
import requests

OUT=Path("data/players.json")
GZ=Path("data/players.json.gz")
ENDPOINT="https://query.wikidata.org/sparql"
BATCH=100
MAX_PLAYERS=1500

def query(offset):
 return f"""
SELECT ?player ?playerLabel ?club ?clubLabel ?countryLabel ?positionLabel WHERE {{
 {{ SELECT DISTINCT ?player WHERE {{
   ?player wdt:P106 wd:Q937857; wdt:P54 ?c1.
 }} ORDER BY ?player LIMIT {BATCH} OFFSET {offset} }}
 ?player wdt:P54 ?club.
 OPTIONAL {{?player wdt:P27 ?country.}}
 OPTIONAL {{?player wdt:P413 ?position.}}
 SERVICE wikibase:label {{bd:serviceParam wikibase:language "en,de".}}
}}
"""

def norm(v):
 v=unicodedata.normalize("NFKD",str(v or "")).encode("ascii","ignore").decode()
 return re.sub(r"[^a-z0-9]+"," ",v.casefold()).strip()

def fetch_batch(session,offset):
 headers={"Accept":"application/sparql-results+json","User-Agent":"PfostenTicTacToe/1.1 (Wikidata importer; github.com/Lettermann87/pfosten-tic-tac-toe)"}
 for attempt in range(6):
  try:
   r=session.get(ENDPOINT,params={"query":query(offset)},headers=headers,timeout=120)
   if r.status_code in (429,500,502,503,504):
    time.sleep(min(60,5*(attempt+1))); continue
   r.raise_for_status()
   return r.json().get("results",{}).get("bindings",[])
  except (requests.RequestException,ValueError):
   if attempt==5: raise
   time.sleep(min(60,5*(attempt+1)))
 raise RuntimeError(f"Wikidata batch offset {offset} failed after retries")

def main():
 if not OUT.exists() and GZ.exists():
  with gzip.open(GZ,"rt",encoding="utf-8") as source: OUT.write_text(source.read(),encoding="utf-8")
 data=json.loads(OUT.read_text(encoding="utf-8")); players=data.get("players",[])
 byq={str(p.get("wikidata_qid")):p for p in players if p.get("wikidata_qid")}
 byn={}
 for p in players: byn.setdefault(norm(p.get("name")),[]).append(p)
 grouped={}; session=requests.Session()
 for offset in range(0,MAX_PLAYERS,BATCH):
  rows=fetch_batch(session,offset)
  batch_players=set()
  for row in rows:
   v=lambda k:row.get(k,{}).get("value","")
   qid=v("player").rsplit("/",1)[-1]; name=v("playerLabel"); club=v("clubLabel")
   if not qid or not name or not club or name==qid: continue
   batch_players.add(qid)
   it=grouped.setdefault(qid,{"name":name,"country":v("countryLabel"),"position":v("positionLabel"),"clubs":set()})
   it["clubs"].add(club)
  print(f"Batch {offset//BATCH+1}: {len(batch_players)} players, {len(grouped)} total",flush=True)
  if len(batch_players)<BATCH: break
 if not grouped: raise RuntimeError("Wikidata returned no usable players; database unchanged")
 added=matched=clubs_added=0
 for qid,it in grouped.items():
  p=byq.get(qid)
  if p is None:
   hits=byn.get(norm(it["name"]),[])
   if len(hits)==1: p=hits[0]; matched+=1
   else:
    p={"id":"wikidata:"+qid,"name":it["name"],"firstname":None,"lastname":None,
       "nationality":it["country"] or None,"team":{"id":None,"name":None,"logo":None},
       "league":{"id":None,"name":None,"country":None,"season":None},
       "statistics":{"position":it["position"] or None},"league_stats":[],"wikidata":True}
    players.append(p); byn.setdefault(norm(it["name"]),[]).append(p); added+=1
  p["wikidata_qid"]=qid; p["wikidata"]=True
  if not p.get("nationality") and it["country"]: p["nationality"]=it["country"]
  stats=list(p.get("league_stats") or [])
  known={norm((x.get("team") or {}).get("name")) for x in stats if x.get("source")=="Wikidata career"}
  for club in sorted(it["clubs"]):
   if norm(club) in known: continue
   stats.append({"league":{"id":None,"name":"Karriere (Wikidata)","country":None,"season":None},
    "team":{"id":None,"name":club,"logo":None},"statistics":{"position":it["position"] or None},
    "season":None,"source":"Wikidata career"})
   clubs_added+=1
  p["league_stats"]=stats
 data.update({"source":"Legacy snapshot + Wikidata (CC0)","wikidata_updated_at":datetime.now(timezone.utc).isoformat(),
  "wikidata_players_matched":matched,"wikidata_players_added":added,"wikidata_career_clubs_added":clubs_added,
  "players_count":len(players),"players":sorted(players,key=lambda x:(x.get("name") or "").casefold())})
 data["limitations"]=[x for x in data.get("limitations",[]) if "Wikidata" not in x]
 data["limitations"].append("Wikidata P54 links show sourced team associations, not proof of competitive first-team appearances.")
 OUT.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"SUCCESS: {len(grouped)} Wikidata players; {matched} matched; {added} added; {clubs_added} club links; database total {len(players)}.",flush=True)

if __name__=="__main__":
 try: main()
 except Exception as e: print(f"Wikidata import failed: {e}",file=sys.stderr); raise
