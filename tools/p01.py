from g5_pool import ROOT, read, write_json, generate, inspect_score, sha
from score_parts.task_memory import references, checked_reference
from score_parts.layout_task import bind
from concurrent.futures import ProcessPoolExecutor


def run(c):
    e=c["work"]
    d=ROOT/e["id"]
    out=ROOT.parent/"p01"/e["id"]
    out.mkdir(parents=True,exist_ok=True)
    refs=list(references(c["score"],e["pid"]))
    for text,gold in c["tasks"]:
        try:
            t=bind(text,refs)
        except ValueError:
            assert gold["op"]=="clarify"
            continue
        if not t:
            assert gold["op"]=="clarify"
            continue
        assert t.op==gold["op"] and t.events==tuple(gold[k] for k in ("source","second") if k in gold)
        assert t.focus==gold.get("focus",0)
    gold=c["tasks"][4][1]
    if gold["op"]!="local":
        return []
    f=gold["focus"]
    ref=checked_reference(d,c["score"],e["pid"],gold["source"])
    base=next(r["part"] for r in read(d/"audit.json")["rows"] if r["part"]["file"]==ref["candidate"]["file"])
    src=d/"source.musicxml"
    audit=[]
    rows,errors=generate(out,src,dict(source_sha256=e["sha"],title=inspect_score(src)["title"]),base,
        lambda n:None,lambda:False,refine=dict(minimum=0,target=2,focus=f,stable=True,stage=3),audit=audit)
    systems=[s[0] for page in base["layout_metrics"]["pages"] for s in page][1:]
    baseline=read(d/"local.json")["focused"]["audit"]
    for a in audit:
        a["stage"]=0 if baseline else 3 if a["plan"]["system_breaks"]!=systems else 2 if a["params"][2]!=base["layout"]["spacing_system"] else 1
        a["pass"]=False
        if a["accepted"]:
            row=next(r for r in rows if r["part"]["file"]==a["file"])
            assert sha(out/a["file"])==row["part"]["layout_metrics"]["pdf_sha256"]
            old=base["layout_metrics"]["turns"]
            assert len(old)==len(a["turns"]) and [j for j,(x,y) in enumerate(zip(old,a["turns"]),1) if x["page_start"]!=y["page_start"]]==[f]
            a["pass"]=a["staff_mm"]>=ref["preferences"]["staff"]
    write_json(out/"result.json",dict(audit=audit,errors=errors,rows=rows))
    return audit


if __name__=="__main__":
    with ProcessPoolExecutor(5) as p:
        results=list(p.map(run,read(ROOT/"plan.json")["cases"]))
    for i in range(4):
        print(i,sum(any(a["stage"]<=i and a["pass"] for a in r) for r in results),sum(a["stage"]<=i for r in results for a in r))

