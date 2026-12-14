"""Post-hoc paired checks, no model calls. G18 and G19 must exist."""
import json
from pathlib import Path
from random import Random
from collections import Counter
from g18_memory import base, OUT, ARMS, prepare

def depth_graph(case, text):
    obs=base.observe(case,text,"state")
    refs={r["event"]:r for r in case["history"] if "event" in r}
    anchors=[k for k,r in refs.items() if any(n in text for n in r["names"])]
    keep=set(anchors)
    for start in anchors:
        k=start
        for _ in range(text.count("父版")):
            k=refs[k]["parent"]
            if not k:
                break
            keep.add(k)
        if "来源" in text:
            for field in refs[start]["origins"]:
                k=start
                while field in refs[k]["origins"]:
                    k=refs[k]["origins"][field]
                    if k in keep:
                        break
                    keep.add(k)
    if keep:
        obs["history"]=[r for k,r in refs.items() if k in keep]
    return obs


def main():
    plan,jobs,inputs=prepare()
    assert jobs==base.read(OUT/"plan.json")["tasks"]
    traces=base.read(OUT/"traces.json")
    assert len(traces)==len(jobs)==480
    by={}
    for job,t in zip(jobs,traces):
        assert all(job[k]==t[k] for k in job)
        by[t["work"],t["kind"],t["arm"]]=t
    assert len(by)==480
    pairs={}
    for a,b in [("scan","graph"),("graph","bm25"),("scan","bm25"),("graph","full_state"),("scan","full_state")]:
        diffs=[]
        counts=Counter()
        for c in plan["cases"]:
            vals=[]
            for kind,text,gold in c["tests"]:
                if gold is None:
                    continue
                x,y=(by[c["work"],kind,arm] for arm in (a,b))
                d=int(x["passed"])-int(y["passed"])
                counts[d]+=1
                vals.append(d)
            diffs.append(sum(vals))
        rng=Random(18)
        boot=sorted(sum(rng.choices(diffs,k=len(diffs))) for _ in range(10000))
        pairs[a+"-"+b]=dict(win=counts[1],loss=counts[-1],tie=counts[0],
                            delta_pp=sum(diffs),descriptive_family_bootstrap_95_pp=[boot[249],boot[9749]])
    for c in plan["cases"]:
        for kind,text,_ in c["tests"]:
            a,b=(by[c["work"],kind,arm] for arm in ("scan","graph"))
            assert inputs[a["key"]]==depth_graph(c,text)
            assert (a["key"]!=b["key"])==(kind=="parent")
    mem=dict(identical_bounded_graph_inputs=120,pairs=pairs,
             counts={arm:dict(recall=sum(t["recall"] is True for t in traces if t["arm"]==arm),
                              first_pdf=sum(t["pdf"] for t in traces if t["arm"]==arm)) for arm in ARMS})
    base.save(OUT/"audit.json",mem)
    print(mem)
    other=Path("output/g19")
    rows=base.read(other/"traces.json")
    assert len({(r["arm"],r["name"]) for r in rows})==len(rows)==50
    groups={}
    for arm in dict.fromkeys(t["arm"] for t in rows):
        group=[t for t in rows if t["arm"]==arm and "low_battery" in t["name"]]
        assert len(group)==6
        groups[arm]=dict(writes=sum(t["write_ok"] for t in group),
                         **{k:sum(t[k] for t in group) for k in ("errors","tools","calls","tokens")})
    keys={k for r in rows for k in r["keys"]}
    assert all((other/"cache"/(k+".json")).exists() for k in keys)
    base.save(other/"audit.json",dict(low_battery=groups,new_inputs=len(keys)))
    print(groups,len(keys))

if __name__=="__main__":
    main()
