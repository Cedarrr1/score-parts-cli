"""Check saved G14 traces, pairing, evidence coverage and model usage offline."""
from collections import Counter
from random import Random
from g14_baseline import ROOT, load, report, read, write_json, sha


def main():
    cases=load()
    tasks={(c["work"]["id"], t["kind"]):t for c in cases for t in c["tasks"]}
    b=read(ROOT/"baseline.json")
    assert report(b)==read(ROOT/"baseline-summary.json")
    result=dict(plan=sha(ROOT/"plan.json"), baseline=sha(ROOT/"baseline.json"), cases=len(tasks))
    for arm in ("field","field-schema"):
        directory=ROOT/arm
        calls=read(directory/"calls.json")
        assert calls["source"]==result["plan"] and calls["baseline"]==result["baseline"]
        if arm=="field-schema":
            assert calls["inputs"]==read(ROOT/"field"/"calls.json")["inputs"]
        rows=read(directory/"traces.json")
        assert len(tasks)==len(rows)==len(b)
        summary=read(directory/"summary.json")
        for k,v in report(rows).items():
            assert summary[k]==v
        unit=Counter()
        seen=set()
        counts=Counter()
        for orig,r in zip(b,rows,strict=True):
            work,kind=r["work"],r["kind"]
            assert (work,kind)==(orig["work"],orig["kind"]) and (work,kind) not in seen
            seen.add((work,kind))
            task=tasks[work,kind]
            if task["goal"] is not None:
                unit[work]+=int(r["passed"])-int(orig["passed"])
            if not orig["context"]:
                assert orig==r
            else:
                assert r["context"]==orig["context"] and task["text"]==r["context"]["request"]
                counts[("answerable" if r["positive"] else "ambiguous")+"_"+r["action"]["tool"]]+=1
            if r["write"]:
                assert r["sha"]==task["sha"] and r["path"]==task["path"]
                assert r["goal"]==task["goal"] and r["origins"]==task["sources"]
            if not task["goal"]:
                assert not r["edit"] and not r["write"]
        assert len(calls["inputs"])==sum(counts.values())
        rng=Random(1400)
        gains=list(unit.values())
        n=len(gains)
        denom=summary["deliver"]["n"]
        boot=sorted(sum(rng.choices(gains,k=n))*100/denom for _ in range(10000))
        result[arm]=dict(calls=dict(counts),family_gain=dict(unit),improved=sum(x>0 for x in gains),
                         delta_pp=round(100*sum(gains)/denom,2),
                         descriptive_95_pp=[round(boot[j],2) for j in (249,9749)])
    print(result)
    write_json(ROOT/"audit-summary.json",result)


if __name__=="__main__":
    main()

