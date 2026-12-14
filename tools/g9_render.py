"""Paired audit of 27 global layouts, local K-best and combined pools."""
from concurrent.futures import ProcessPoolExecutor
from g5_pool import ROOT,read,write_json,generate,inspect_score,sha

OUT=ROOT.parent/"g9"
SOURCE=ROOT.parent/"g7f"


def render(e):
    w=e["id"]
    src=SOURCE/w/"source.musicxml"
    d=OUT/w
    d.mkdir(exist_ok=True)
    assert sha(src)==e["sha"]
    score=dict(title=inspect_score(src)["title"],source_sha256=e["sha"])
    original=dict(id=e["pid"],file="part.pdf",expected_measures=e["bars"])
    base=max(read(src.parent/"audit.json")["rows"],key=lambda r:(r["pages"],r["staff_mm"]))
    assert sha(src.parent/base["part"]["file"])==base["part"]["layout_metrics"]["pdf_sha256"]
    for mode in ("global","local","extended"):
        path=d/(mode+".json")
        if path.exists():
            continue
        audit=[]
        refine=None if mode=="global" else dict(focus=1,stable=True,minimum=0,target=2,stage=2)
        if mode=="extended":
            refine["reflow_only"]=True
        rows,errors=generate(d,src,score,base["part"] if refine else original,
                             lambda n:None,lambda:False,refine=refine,audit=audit)
        for r in rows:
            p=r["part"]
            assert sha(d/p["file"])==p["layout_metrics"]["pdf_sha256"]
        write_json(path,dict(base=base,rows=rows,errors=errors,audit=audit))
        print(w,mode,len(rows),len(audit),flush=True)


if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    works=[e for e in read(SOURCE/"works.json") if e["id"] in {"g03","g04","g08","g10","g13","g14"}]
    plan=dict(works=works,reference="max pages then staff",local="change first turn only, preserve page count and staff to .03 mm",
              global_goal="minimum pages then maximum staff")
    if not (OUT/"plan.json").exists():
        write_json(OUT/"plan.json",plan)
    assert read(OUT/"plan.json")==plan and len(works)==6
    with ProcessPoolExecutor(6) as p:
        list(p.map(render,works))

