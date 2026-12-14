from run_score_flow import DEST, DATA, Path, read, sha, write_json, verified, events, ET, codes
from collections import Counter

out=Path("output/flow-v2-regrade")
out.mkdir(exist_ok=True)
reg=read(DEST/"registration.json")
rows=read(DEST/"results.json")
cases=reg["cases"]
flips=[]
cache={}
for r in rows:
    cid=r["case"]
    c=cases[cid]
    d=DEST/f"{cid}-{r['arm']}-{r['repeat']}"
    ok=r["success"]; findings=[]; candidate=None
    if r["stop"]=="finish":
        history=read(sorted(d.glob("input-*.json"))[-1])["history"]
        artifact=next(item["observation"]["artifacts"][0] for item in reversed(history) if item.get("observation",{}).get("artifacts"))
        candidate=artifact["id"]
        folder=d/"candidates"/candidate
        rec=read(folder/"candidate.json")
        assert all(sha(folder/f)==rec["hashes"][k] for k,f in (("xml","part.musicxml"),("pdf","part.pdf")))
        t=next(x for x in read(DATA/"tasks.json") if x["id"]==c["task"])
        pid=next(x["selected"] for x in history if "selected" in x)
        xml=ET.parse(DATA/t["source"])
        t.update(part_id=pid,max_pages=t["max_pages"] if c["kind"]=="layout" else None,musical_facts=events(next(e for e in xml.findall("part") if e.get("id")==pid)))
        key=(t["source_sha256"],pid,t["max_pages"],tuple(sorted(rec["hashes"].items())))
        if key not in cache:cache[key]=verified(t,folder,rec["hashes"])
        report=cache[key];findings=sorted(codes(report))
        valid=r["route_ok"] and c["kind"]!="qa" and report["hard_pass"]
        assert bool(valid and not findings)==r["success"]
        ok=bool(valid and not(set(findings)-{"sparse_last_page"}))
    flips.append(dict(case=cid,arm=r["arm"],repeat=r["repeat"],candidate=candidate,findings=findings,old=r["success"],new=ok))
assert len(flips)==96
write_json(out/"regrade.json",dict(standard_sha256=sha(Path("docs/FLOW_DELIVERY_V2.md")),rows=flips))
for a in ("layout_only","old_flow","new_flow"):
 g=[r for r in flips if r["arm"]==a];print(a,sum(r["old"] for r in g),sum(r["new"] for r in g))

