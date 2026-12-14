"""Render paired K-best paths for the same reference, independently of parser success."""
from concurrent.futures import ProcessPoolExecutor
from g5_pool import ROOT, read, write_json, generate, inspect_score, sha
from score_parts.flash_layout import ask, client


def run(case):
    e = case["work"]
    d = ROOT/e["id"]
    gold = case["tasks"][4][1]
    if gold["op"]!="local" or (d/"local.json").exists():
        return
    ref = case["facts"][next(i for i,f in enumerate(case["facts"]) if f["event"]==gold["source"])]
    graph = case["score"]["task_graphs"][e["pid"]]
    key = next(t for s,r,t in graph["edges"] if s==ref["event"] and r=="accepts")
    base = next(r for r in read(d/"audit.json")["rows"] if r["part"]["file"]==graph["nodes"][key]["file"])
    src = d/"source.musicxml"
    score = dict(source_sha256=e["sha"],title=inspect_score(src)["title"])
    results = {}
    focus = gold["focus"]
    baseline = base["part"]["layout_metrics"]["turns"]
    for name, boundary in (("fixed",0),("focused",focus)):
        audit = []
        rows,errors = generate(d,src,score,base["part"],lambda n:None,lambda:False,
            refine=dict(minimum=0,target=2,focus=boundary,stable=bool(boundary)),audit=audit)
        candidates = []
        for i,row in enumerate(rows,1):
            metrics = row["part"]["layout_metrics"]
            assert sha(d/row["part"]["file"])==metrics["pdf_sha256"]
            diff = [j for j,(a,b) in enumerate(zip(baseline,metrics["turns"]),1)
                    if a["page_start"]!=b["page_start"]]
            candidates.append(dict(id=i,changed=diff,turns=metrics["turns"],
                                   systems=list(map(len,metrics["pages"]))))
        results[name] = dict(audit=audit,candidates=candidates,errors=errors)
    choices = results["focused"]["candidates"]
    if len(choices)>1:
        results["review"] = ask(client(),
            'Return JSON {"id":1,"reason":"理由"}. Choose highest verified rest on requested turn, then lowest variance in system counts. Unknown ranks last.',
            dict(focus=focus,candidates=choices))
    write_json(d/"local.json",results)


if __name__=="__main__":
    with ProcessPoolExecutor(5) as pool:
        list(pool.map(run,read(ROOT/"plan.json")["cases"]))
