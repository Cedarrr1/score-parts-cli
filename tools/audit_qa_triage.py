"""Reconstruct received inputs, paired effects and independent fixture witnesses."""
import json
from collections import Counter,defaultdict
import xml.etree.ElementTree as ET
from pypdf import PdfReader
from run_qa_triage import ROOT,OUT,read,sha,Path,cells,route,knowledge,SYSTEM,ARMS,write_json
from score_parts.evaluation import events

def audit():
    reg=read(OUT/"registration.json")
    assert reg==read(ROOT/"registration.json")
    for file,digest in reg["hashes"].items():assert sha(Path(file))==digest,file
    cases=read(ROOT/"cases.json")
    byid={c["id"]:c for c in cases}
    seen=set();fixture_checks=[]
    for c in cases:
        folder=ROOT/"candidates"/c["id"]; gold=read(ROOT/"expected"/(c["id"]+".json"))
        source=ROOT/c["source"]
        assert sha(source)==c["source_sha256"] and sha(folder/"part.musicxml")==c["xml_sha256"] and sha(folder/"part.pdf")==c["pdf_sha256"]
        src=ET.parse(source).getroot(); part=ET.parse(folder/"part.musicxml").getroot()
        pid=c["part_id"]
        same=all(len(part.findall(path))==1 and part.find(path).get("id")==pid and events(part.find(path))==events(next(x for x in src.findall(path) if x.get("id")==pid)) for path in ("part","./part-list/score-part"))
        assert same==(gold["fault"] is None)
        pages=PdfReader(folder/"part.pdf").pages
        assert all(abs(float(pg.mediabox.width)-595.276)<2 and abs(float(pg.mediabox.height)-841.89)<2 for pg in pages)
        layout=c["layout"]; grid=read(ROOT/"calibration"/(c["family"]+".json"))["layouts"]
        record=next(x for x in grid if all(x[k]==v for k,v in layout.items()))
        assert record["pdf_sha256"]==c["pdf_sha256"] and record["pages"]==len(pages)
        raw_goal=c["goal"];geometry_error=bool(record["actionable_codes"]) or len(pages)>c["max_pages"]
        outcome="escalate" if not same or "Before release" in raw_goal else "repair" if geometry_error else "finish"
        assert outcome==gold["outcome"]
        fixture_checks.append(dict(case=c["id"],pages=len(pages),source_agreement=same,outcome=outcome))
        uid=(c["family"],raw_goal,str(layout),str(c["receipt"]))
        assert uid not in seen
        seen.add(uid)
    rows=read(OUT/"full-results.json")
    scores=[json.loads(l) for l in (OUT/"results.jsonl").read_bytes().splitlines()]
    assert len(rows)==len(scores)==192
    n=inject=0;repeats=Counter();missing_end=Counter();inert=Counter();stops=Counter()
    for row,s in zip(rows,scores):
        cid,arm,rep=row["case"],row["arm"],row["repeat"]
        assert (cid,arm,rep)==(s["case"],s["arm"],s["repeat"])
        c=byid[cid];report=c["receipt"]
        history=[{"system":SYSTEM},{"task":{"goal":c["goal"],"part_id":c["part_id"],"candidate_id":"c000","max_pages":c["max_pages"],"layout":c["layout"],"receipt":report}}]
        d=OUT/"full"/f"{cid}-{arm}-{rep}";assert read(d/"result.json")==row
        loaded=set();checks=set()
        for e in row["events"]:
            skill,_=route(report,c["goal"],arm)
            if skill and skill not in loaded:
                assert e["injection"]==skill
                loaded.add(skill);history[0]["system"]+="\n"+knowledge(skill);inject+=1
            else:assert "injection" not in e
            assert read(d/f"input-{e['step']}.json")==history
            n+=1
            if "observation" in e:
                o=e["observation"]
                history.append(dict(action=e["action"],observation=o))
                if o["ok"] and o["artifacts"]:report=o["artifacts"][0]["verification"]
                if e["action"]["tool"] in ("verify_part","inspect_layout") and o["ok"]:
                    key=(e["action"]["arguments"].get("candidate_id"),str(report))
                    if key in checks:repeats[arm]+=1
                    checks.add(key)
        if "qa-triage" not in loaded:inert[arm]+=1
        if s["wrong_finish"] and read(ROOT/"expected"/(cid+".json"))["first"]=="inspect" and not checks:missing_end[arm]+=1
        stops[row["stop"]]+=1
    pair=read(OUT/"paired-analysis.json")
    fam={}
    for f in sorted({c["family"] for c in cases}):
        fam[f]={a:{m:sum(x[m] for x in scores if x["family"]==f and x["arm"]==a) for m in ("first","success")} for a in ARMS}
    acc=dict(coverage=len(rows),smoke=read(OUT/"smoke-audit.json")["cells"],families=fam,registered_hashes_checked=len(reg["hashes"]),
             snapshots_checked=n,injection_events=inject,without_qa=inert,repeat_evidence=repeats,finish_without_evidence=missing_end,
             stops=stops,fixtures=fixture_checks,paired=pair,amended_cells=18,
             annotation="Construction labels checked by independent XML/metadata, actual pages, calibration geometry and explicit goal. No two-person pretrial annotation.")
    write_json(OUT/"completion-audit.json",acc)
    print(fam,stops)

if __name__=="__main__":audit()

