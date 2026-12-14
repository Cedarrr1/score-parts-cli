"""Compare three policies on the same frozen P2b task split."""
from dataclasses import asdict
from statistics import mean
from xml.etree import ElementTree as ET
from run_p2_knowledge import DATA, Path, read, write_json, Workbench, sha
from score_parts.evaluation import calibration_evidence, artifact_evidence, events
from score_parts.layout_env import Action, Candidate, LayoutEnv, parse_filter_request, choose_extraction

OUT=Path("output/harness-layout-v1")


def grid(task):
    return {(r["scale"],r["margin_mm"]):Candidate(f"{r['scale']}-{r['margin_mm']}",(r["scale"],r["margin_mm"]),r["pages"],tuple(r["actionable_codes"]),r["hard_pass"] and r["independent_content_pass"])
            for r in calibration_evidence(task,DATA)}


def fit_example(task):
    g=grid(task)
    return g, set(k for k,c in g.items() if c.hard_pass and not c.findings and c.pages<=task["max_pages"])


def ranking(state,train,sequential):
    history=state.candidates if sequential else state.candidates[:1]
    def distance(g):
        # Compare relative page changes, defects and initial excess across works.
        start=history[0]
        return sum(abs((g[c.layout].pages-g[start.layout].pages)-(c.pages-start.pages))
                   +len(set(g[c.layout].findings)^set(c.findings)) for c in history)
    weights=[1/(1+distance(g)+abs(excess-(history[0].pages-state.max_pages)))**2 for g,labels,excess in train]
    return sorted(train[0][0],key=lambda k:(-sum(w for w,(_,labels,_) in zip(weights,train) if k in labels),-k[0],k[1]))


def evaluate(tasks):
    train=[]
    for t in tasks:
        if t["split"]=="development":
            g,labels=fit_example(t)
            k=(t["initial_layout"]["scale"],t["initial_layout"]["margin_mm"])
            train.append((g,labels,g[k].pages-t["max_pages"]))
    rows=[]
    for t in tasks:
        if t["split"]!="evaluation":continue
        g=grid(t)
        for policy in ("fixed","rank","sequential"):
            env=LayoutEnv(g.__getitem__)
            initial=t["initial_layout"]
            s=env.reset((initial["scale"],initial["margin_mm"]),t["max_pages"])
            while True:
                c=s.candidates[-1]
                if c.hard_pass and not c.findings and c.pages<=s.max_pages:
                    action=Action("finish",c.id)
                elif not s.remaining:action=Action("handoff","unresolved")
                else:
                    order=[(v,m) for v in (65,60,70) for m in (12,15,18)] if policy=="fixed" else ranking(s,train,policy=="sequential")
                    key=next(k for k in order if k not in {c.layout for c in s.candidates})
                    action=Action("try",key)
                s,reward,end,cut=env.step(action)
                if end or cut:break
            rows.append(dict(task=t["id"],difficulty=t["difficulty"],policy=policy,state=asdict(s),reward=reward))
    return rows


def basso():
    p=Path("output/holdout-flow-v2")
    reg=read(p/"registration.json");case=reg["cases"][5];request=case["goal"]
    src=p/"monteverdi.musicxml";root=ET.parse(src);pid="P5"
    ids=[e.get("id") for e in root.findall("./part-list/score-part")]
    declarations=[(e.get("id"),e.findtext("part-name")) for e in root.findall("./part-list/score-part")]
    plan=parse_filter_request(request,declarations)
    action=choose_extraction(plan,request,ids)
    assert action==Action("extract_whole",pid)
    controls=["从 Basso 中滤掉经过音。","从 Basso 中滤掉经过音；禁止原样交付 Basso 也行。","从 Basso 中滤掉经过音；如果做不到，原样交付 Alto 也行。"]
    for negative in controls:
        assert choose_extraction(parse_filter_request(negative,declarations),negative,ids).name=="handoff"
    wb=Workbench(src,pid,OUT/"basso")
    assert wb.call("extract_part",{})["ok"]
    r=wb.call("render_part",dict(candidate_id="c000",scale=70,margin_mm=18))
    c,=r["artifacts"];folder=Path(c["xml"]).parent
    files={k:dict(path=Path(c[k]).name,sha256=c["hashes"][k]) for k in ("xml","pdf")}
    proof=artifact_evidence(dict(source=src.name,part_id=pid,musical_facts=events(next(e for e in root.findall("part") if e.get("id")==pid))),p,dict(artifacts=files),folder)
    findings=tuple(x["code"] for x in c["verification"]["findings"] if x["code"] not in ("page_turn_review","sparse_last_page"))
    candidate=Candidate(c["id"],(70,18),proof["pages"],findings,c["verification"]["hard_pass"])
    env=LayoutEnv(lambda k:candidate,0);env.reset(candidate.layout,float("inf"))
    state,reward,_,_=env.step(Action("finish",candidate.id));assert reward==1
    return dict(plan=asdict(plan),action=asdict(action),status=state.status,artifact=proof,negative_controls=controls)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    OUT=parser.parse_args().output
    OUT.mkdir(exist_ok=False)
    b=basso();rows=evaluate(read(DATA/"tasks.json"))
    write_json(OUT/"results.json",dict(basso=b,layout=rows))
    for p in ("fixed","rank","sequential"):
        g=[r for r in rows if r["policy"]==p and r["difficulty"] in ("geometric_recovery","page_reduction")]
        print(p,[sum(r["reward"] and len(r["state"]["candidates"])-1<=k for r in g) for k in (1,2,3)],sum(len(r["state"]["candidates"])-1 for r in g))

