#!/usr/bin/env python3
"""Import football career/team links from Wikidata (CC0)."""
import json,re,sys,unicodedata
from datetime import datetime,timezone
from pathlib import Path
import requests
OUT=Path("data/players.json")
QUERY="""
SELECT ?player ?playerLabel ?club ?clubLabel ?countryLabel ?positionLabel ?start ?end WHERE {
 { SELECT DISTINCT ?player WHERE {
   ?player wdt:P106 wd:Q937857; wdt:P54 ?c1,?c2. FILTER(?c1!=?c2)
 } LIMIT 2500 }
 ?player wdt:P54 ?club.
 OPTIONAL {?player wdt:P27 ?country.}
 OPTIONAL {?player wdt:P413 ?position.}
 OPTIONAL {?player p:P54 ?s. ?s ps:P54 ?club.
   OPTIONAL {?s pq:P580 ?start.} OPTIONAL {?s pq:P582 ?end.}}
 SERVICE wikibase:label {bd:serviceParam wikibase:language "en,de".}
}
"""
def norm(v):
 v=unicodedata.normalize("NFKD",str(v or "")).encode("ascii","ignore").decode()
 return re.sub(r"[^a-z0-9]+"," ",v.casefold()).strip()
def main():
 data=json.loads(OUT.read_text(encoding="utf-8")); players=data.get("players",[])
 byq={str(p.get("wikidata_qid")):p for p in players if p.get("wikidata_qid")}
 byn={}
 for p in players: byn.setdefault(norm(p.get("name")),[]).append(p)
 headers={"Accept":"application/sparql-results+json","User-Agent":"PfostenTicTacToe/1.0 (Wikidata importer; github.com/Lettermann87/pfosten-tic-tac-toe)"}
 r=requests.get("https://query.wikidata.org/sparql",params={"query":QUERY},headers=headers,timeout=180); r.raise_for_status()
 rows=r.json().get("results",{}).get("bindings",[])
 if not rows: raise RuntimeError("Wikidata returned no rows; database unchanged")
 grouped={}
 for row in rows:
  v=lambda k:row.get(k,{}).get("value","")
  qid=v("player").rsplit("/",1)[-1]; name=v("playerLabel"); club=v("clubLabel")
  if not qid or not name or not club or name==qid: continue
  it=grouped.setdefault(qid,{"name":name,"country":v("countryLabel"),"position":v("positionLabel"),"clubs":{}})
  cq=v("club").rsplit("/",1)[-1]
  ci=it["clubs"].setdefault(cq,{"name":club,"seasons":set()})
  years=[v(k)[:4] for k in ("start","end") if v(k)]
  if years: ci["seasons"].add("-".join(years) if len(years)==2 else years[0])
 if not grouped: raise RuntimeError("No usable Wikidata players; database unchanged")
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
  for c in it["clubs"].values():
   if norm(c["name"]) in known: continue
   seasons=sorted(c["seasons"])
   stats.append({"league":{"id":None,"name":"Karriere (Wikidata)","country":None,"season":seasons[-1] if seasons else None},
    "team":{"id":None,"name":c["name"],"logo":None},"statistics":{"position":it["position"] or None},
    "season":seasons[-1] if seasons else None,"source":"Wikidata career"})
   clubs_added+=1
  p["league_stats"]=stats
 data.update({"source":"Legacy snapshot + Wikidata (CC0)","wikidata_updated_at":datetime.now(timezone.utc).isoformat(),
  "wikidata_players_matched":matched,"wikidata_players_added":added,"wikidata_career_clubs_added":clubs_added,
  "players_count":len(players),"players":sorted(players,key=lambda x:(x.get("name") or "").casefold())})
 data["limitations"]=[x for x in data.get("limitations",[]) if "Wikidata" not in x]
 data["limitations"].append("Wikidata P54 links show sourced team associations, not proof of competitive first-team appearances.")
 OUT.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"Wikidata: {len(grouped)} players scanned; {matched} matched; {added} added; {clubs_added} club links added; total {len(players)}.")
if __name__=="__main__":
 try: main()
 except Exception as e: print(f"Wikidata import failed: {e}",file=sys.stderr); raise
