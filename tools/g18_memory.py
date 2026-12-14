"""G18. Reuse frozen G13 inputs, never overwrite G13. Default offline."""
import json
import math
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random

import g13_memory as base
from g13_report import run, summarize

OUT = Path("output/g18")
LIMIT = 7
ARMS = ("full_state", "bm25", "scan", "graph")


def terms(s):
    return (
        re.findall(r"\d+", s) + re.findall(r"(?=([\u4e00-\u9fff]{2}))", s))


def lexical(records, text):
    """BM25 over version descriptions. Ties prefer more recent records."""
    labels = {"pages": "页数上限", "staff": "谱表下限", "rest": "翻页休止",
              "priority": "首选目标", "secondary": "次选目标"}
    docs = []
    for r in records:
        s = " ".join(n+"版" for n in r["names"]) + " 编号 "+r["event"]
        s += " 父版 "+str(r["parent"]) if r["parent"] else ""
        s += "".join(" "+labels.get(f,f)+"来源 "+v for f,v in r["origins"].items())
        s += "".join(" "+labels.get(f,f)+" "+str(v) for f,v in r["goal"].items())
        docs.append(Counter(terms(s)))
    df = Counter(t for d in docs for t in d)
    n = len(docs)
    avg = sum(sum(d.values()) for d in docs)/n
    query = terms(text)
    def score(d):
        norm = 1.2 * (.25 + .75 * sum(d.values())/avg)
        return sum(math.log(1+(n-df[t]+.5)/(df[t]+.5)) * 2.2*d[t]/(d[t]+norm)
                   for t in query if d[t])
    ranks = sorted(((score(d), i) for i,d in enumerate(docs)), reverse=True)
    return {records[i]["event"] for s,i in ranks[:LIMIT] if s>0}


def scan(records, text, bounded=True):
    """Scan chronological JSON lines, rescan by ID per hop. No prebuilt graph."""
    lines = [json.dumps(r,ensure_ascii=False) for r in records]
    todo = [r["event"] for r in map(json.loads,lines) if any(n in text for n in r["names"])]
    limit = text.count("父版") if bounded else LIMIT
    keep = set()
    for depth in range(LIMIT):
        if not todo:
            break
        targets, todo = set(todo)-keep, []
        for r in map(json.loads,lines):
            if r["event"] not in targets:
                continue
            keep.add(r["event"])
            if len(keep) == LIMIT:
                return keep
            if "父版" in text and depth < limit and r["parent"]:
                todo.append(r["parent"])
            if "来源" in text:
                todo.extend(r["origins"].values())
    return keep


def observe(case, text, arm):
    if arm=="full_state":
        return dict(base.observe(case,text,"full"), current=case["current"])
    if arm=="graph":
        obs=base.observe(case,text,"graph")
        assert len(obs.get("history",[]))<=LIMIT
        return obs
    obs=base.observe(case,text,"state")
    records=[r for r in case["history"] if "event" in r]
    if any(n in text for r in records for n in r["names"]):
        keep = lexical(records,text) if arm=="bm25" else scan(records,text)
        if keep:
            obs["history"]=[r for r in records if r["event"] in keep]
    return obs


def prepare():
    plan=base.read(base.OUT/"plan.json")
    assert plan["model"]==base.MODEL and plan["prompt"]==base.PROMPT
    jobs, inputs = [], {}
    for case in plan["cases"]:
        records=[r for r in case["history"] if "event" in r]
        for kind,text,gold in case["tests"]:
            expected=set((gold or {}).get("bindings",{}).values())
            graph=observe(case,text,"graph")
            closure={r["event"] for r in graph.get("history",[])}
            assert scan(records,text,False)==closure
            for arm in ARMS:
                obs=observe(case,text,arm)
                key=base.fingerprint([base.MODEL,base.PROMPT,obs])
                inputs[key]=obs
                shown={r["event"] for r in obs.get("history",[]) if "event" in r}
                jobs.append(dict(work=case["work"],kind=kind,arm=arm,key=key,
                                 evidence=sorted(shown),same_graph=obs==graph,
                                 recall=expected<=shown if expected else None))
    return plan,jobs,inputs


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    plan,jobs,inputs=prepare()
    assert len(jobs)==480
    frozen=dict(source=base.digest(base.OUT/"plan.json"),model=base.MODEL,prompt=base.PROMPT,
                methods="Full state+history. Version retrieval on named requests only, cap 7. "
                        "BM25 Chinese bigrams. Linear JSON scans stop at requested depth. "
                        "Graph retains G13 full ancestor chain. Dedupe equal inputs. "
                        "G13 strict score /100, clarify /20, recall /60, logical tokens /120.",
                hashes={f:base.digest(Path(f)) for f in (
                    "tools/g18_memory.py","tools/g13_memory.py","tools/g13_report.py","src/score_parts/flash_layout.py")},
                tasks=jobs)
    path=OUT/"plan.json"
    if not path.exists():
        base.save(path,frozen)
    assert base.read(path)==frozen
    def cache(key):
        old=base.OUT/(key+".json")
        return old if old.exists() else OUT/old.name
    missing=[k for k in inputs if not cache(k).exists()]
    Random(18).shuffle(missing)
    print("unique",len(inputs),"missing",len(missing),flush=True)
    for arm in ARMS:
        group=[j for j in jobs if j["arm"]==arm]
        print(arm,sum(j["same_graph"] for j in group),Counter(j["kind"] for j in group if j["recall"]),flush=True)
    if missing and "--run" not in sys.argv:
        return
    if missing:
        api=base.client()
        def fetch(key):
            response=base.ask(api,base.PROMPT,inputs[key])
            base.save(OUT/(key+".json"),response)
        fetch(missing[0])
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(fetch,missing[1:]))
    works=base.read(base.SOURCE/"works.json")
    traces=[]
    for i,case in enumerate(plan["cases"]):
        assert works[i]["id"]==case["work"] and base.digest(base.SOURCE/case["work"]/"audit.json")==case["audit"]
        index,rows=base.fixture(works[i],i,evidence=True)
        for ref in case["history"]:
            if "event" in ref:
                original=index[ref["event"]]
                assert (ref["goal"],ref["parent"],ref["origins"])==(original["preferences"],original["parent"],original["origins"])
        for test in case["tests"]:
            for arm in ARMS:
                job=jobs[len(traces)]
                response=base.read(cache(job["key"]))
                assert response["observation"]==inputs[job["key"]] and response["model"]==base.MODEL
                traces.append(dict(**job,**run(case,test,response,index,rows)))
    summary=summarize(traces)
    base.save(OUT/"traces.json",traces)
    base.save(OUT/"summary.json",summary)
    for arm,s in summary.items():
        print(arm,s["all"]["prompt"],{k:v["passed"] for k,v in s["by"].items()})


if __name__=="__main__":
    main()
