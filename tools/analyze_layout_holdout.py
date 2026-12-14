"""Evaluate frozen policies and pair strictly matched feedback probes."""
from collections import defaultdict,Counter
from itertools import combinations
from build_layout_holdout import OUT,PARAMS,read,write_json
from evaluate_layout_env import DATA,fit_example,ranking,Candidate,LayoutEnv,Action
from pathlib import Path

def load_grid(d):
    rows=read(d/"grid.json");assert len(rows)==9
    return {(x["scale"],x["margin"]):Candidate(f"{x['scale']}-{x['margin']}",(x["scale"],x["margin"]),x["pages"],tuple(x["findings"]),x["hard"]) for x in rows}

def good(c,cap):
    return c.hard_pass and c.pages<=cap and not c.findings

def train_data():
    data=[]
    for t in read(DATA/"tasks.json"):
        if t["split"]=="development":
            g,labels=fit_example(t)
            k=t["initial_layout"]
            data.append((g,labels,g[k["scale"],k["margin_mm"]].pages-t["max_pages"]))
    return data

def episode(grid,start,cap,policy,train,probe=None):
    env=LayoutEnv(grid.__getitem__);s=env.reset(start,cap)
    tries=[];outcomes=[]
    while True:
        last=s.candidates[-1]
        if good(last,cap):action=Action("finish",last.id)
        elif not s.remaining:action=Action("handoff","unresolved")
        else:
            order=[(v,m) for v in (65,60,70) for m in (12,15,18)] if policy=="fixed" else ranking(s,train,policy=="sequential")
            choice=probe if not tries and probe else next(x for x in order if x not in {c.layout for c in s.candidates})
            action=Action("try",choice);tries.append(choice)
        s,reward,end,cut=env.step(action)
        if end or cut:return dict(tries=tries,pages_findings=outcomes,success=bool(reward))
        outcomes.append((s.candidates[-1].pages,s.candidates[-1].findings))

def metrics(rows):
    out={}
    for policy in ("fixed","rank","sequential"):
        g=[x[policy] for x in rows];out[policy]=dict(n=len(g),hits=[sum(x["success"] and len(x["tries"])<=b for x in g) for b in range(4)],renders=sum(len(x["tries"]) for x in g),
            first_failed=sum(bool(x["tries"]) and (not x["success"] or len(x["tries"])>1) for x in g))
    diff=Counter();saved=0
    for x in rows:
        a,b=x["rank"],x["sequential"]
        assert a["tries"][:1]==b["tries"][:1]
        if a["success"] and b["success"]:
            diff["both"]+=1;saved+=len(a["tries"])-len(b["tries"])
        elif b["success"]:diff["sequential_only"]+=1
        elif a["success"]:diff["static_only"]+=1
        else:diff["neither"]+=1
        if a["tries"]!=b["tries"]:
            diff["divergent_tasks"]+=1
            advantage=(b["success"]-a["success"]) or (len(a["tries"])-len(b["tries"]) if a["success"] else 0)
            diff["beneficial" if advantage>0 else "harmful" if advantage<0 else "neutral"]+=1
    out["paired"]=dict(diff,saved_on_joint_success=saved)
    return out

def find_pairs(pool):
    groups=defaultdict(lambda:[[],[]])
    for e,g in pool:
        for start,probe in ((a,b) for a in PARAMS for b in PARAMS if a!=b):
            a,b=g[start],g[probe]
            drop=b.pages<a.pages and "sparse_last_page" in b.findings
            flat=(a.pages,a.findings)==(b.pages,b.findings)
            if not (drop or flat):continue
            for cap in range(1,a.pages+1):
                ok={k for k,c in g.items() if k not in (start,probe) and good(c,cap)}
                if not ok or good(a,cap) or good(b,cap):continue
                groups[start,probe,a.pages,a.findings,cap][0 if drop else 1].append((e,ok))
    witnesses={}
    for (s,q,p,f,cap),(ds,fs) in groups.items():
        for a,aa in ds:
            for b,bb in fs:
                if a["family"]==b["family"]:continue
                best=lambda choices:min(choices,key=lambda k:(-k[0],k[1]))
                if best(aa)==best(bb):continue
                pair=tuple(sorted((a["id"],b["id"])))
                row=dict(drop=a["id"],flat=b["id"],start=s,probe=q,cap=cap,initial_pages=p,initial_findings=f,
                         acceptable_drop=sorted(aa),acceptable_flat=sorted(bb),optimal_drop=best(aa),optimal_flat=best(bb),disjoint=not bool(aa&bb))
                if pair not in witnesses or row["disjoint"]>witnesses[pair]["disjoint"]:witnesses[pair]=row
    return list(witnesses.values())

def main():
    reg=read(OUT/"registration.json");entries=reg["entries"][:]
    extra=OUT/"diagnostic-extension.json"
    if extra.exists():entries+=read(extra)["entries"]
    ext=OUT/"natural-extension-v3.json"
    if ext.exists():entries+=read(ext)["entries"]
    instrumental=OUT/"instrumental-extension.json"
    if instrumental.exists():entries+=read(instrumental)["entries"]
    train=train_data();natural=[];pool=[];failed=[]
    for e in entries:
        if e["family"].endswith("3.1_old"):continue
        d=OUT/e["id"]
        if not(d/"grid.json").exists():
            failed.append((e["id"],e["split"],read(d/"failure.json") if (d/"failure.json").exists() else {"error":"calibration_incomplete"}));continue
        g=load_grid(d)
        if e["split"]=="diagnostic":pool.append((e,g));continue
        natural.append(dict(id=e["id"],feasible=any(good(c,e["cap"]) for c in g.values()),**{p:episode(g,(70,18),e["cap"],p,train) for p in ("fixed","rank","sequential")}))
    pairs=find_pairs(pool);byid={e["id"]:g for e,g in pool};diag=[]
    for pair in pairs:
        for branch in ("drop","flat"):
            key=pair[branch];g=byid[key]
            diag.append(dict(pair=(pair["drop"],pair["flat"]),branch=branch,id=key,**{p:episode(g,pair["start"],pair["cap"],p,train,pair["probe"]) for p in ("fixed","rank","sequential")}))
    out=dict(natural=metrics(natural),diagnostic=metrics(diag),diagnostic_works=len(pool),pairs=len(pairs),disjoint=sum(p["disjoint"] for p in pairs),
             natural_feasible=sum(x["feasible"] for x in natural),failed=failed,alias_excluded="monteverdi/madrigal.3.1_old")
    write_json(OUT/"natural.json",natural);write_json(OUT/"diagnostic.json",dict(pairs=pairs,traces=diag));write_json(OUT/"summary.json",out);print(out)

if __name__=="__main__":main()






