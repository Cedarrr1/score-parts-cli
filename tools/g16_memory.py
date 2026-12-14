"""MemoryAgentBench FactConsolidation held-out queries. Official scoring functions only."""
import ast
import hashlib
import json
import re
import string
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from g10_eval import OUT as DATA, duckdb, pack, retrieve, read, save, MODEL, PROMPT, ask, client
from score_parts.execution import FieldStore

OUT = Path("output/g16")
METRIC = Path("tmp/mab/utils/eval_other_utils.py")
PATTERN = re.compile(r"(.+? (?:was born in the city of|died in the city of|plays the position of|is a citizen of|is located in|is married to|was written by|was created by|was performed by|is the capital of)|The .+? of .+? is) .+")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metric():
    # Load just these two standalone upstream functions without unrelated NLP packages.
    source = ast.parse(METRIC.read_text(encoding="utf8"))
    selected = [n for n in source.body if isinstance(n,ast.FunctionDef)
                and n.name in ("normalize_answer","substring_exact_match_score")]
    assert len(selected)==2
    env = dict(re=re,string=string)
    exec(compile(ast.Module(body=selected,type_ignores=[]),str(METRIC),"exec"),env)
    return env["substring_exact_match_score"]


def current(facts):
    store=FieldStore({})
    for index,text in enumerate(facts):
        m=PATTERN.match(re.sub(r"^\d+\. ","",text))
        store.update({m[1] if m else index:index})
    return set(store.current().values())


def design():
    cases,inputs=[],{}
    used={r["id"] for r in read(DATA/"facts.json")}
    for context,qs,answers,meta in duckdb.read_parquet(str(DATA/"cr.parquet")).fetchall():
        ids=meta["qa_pair_ids"]
        if "_6k_" not in ids[0]:
            continue
        facts=[s for s in context.splitlines() if re.match(r"^\d+\. ",s)]
        active=current(facts)
        for i,q in enumerate(qs):
            if ids[i] in used:
                continue
            orders=retrieve(facts,q,True)
            for arm,mode in [("full","full"),("bm25","bm25"),("state","bm25"),
                             ("graph","graph"),("hybrid","graph")]:
                order=list(range(len(facts))) if arm=="full" else orders[mode]
                if arm in ("state","hybrid"):
                    order=[j for j in order if j in active]
                picked=order if arm=="full" else pack(facts,order,512)
                obs=dict(question=q,facts=[facts[j] for j in picked])
                key=hashlib.sha256(json.dumps([PROMPT,MODEL,obs]).encode()).hexdigest()
                inputs[key]=obs
                cases.append(dict(id=ids[i],key=key,arm=arm,gold=answers[i]))
    assert len(cases)==750
    return cases,inputs


def main():
    (OUT/"replies").mkdir(parents=True,exist_ok=True)
    cases,inputs=design()
    plan=dict(model=MODEL,prompt=PROMPT,data=digest(DATA/"cr.parquet"),metric=digest(METRIC),
              core=digest(Path("src/score_parts/execution.py")),script=digest(Path(__file__)),
              cases=cases,budget="512 evidence tokens except full",seed=16)
    assert plan["data"]==read(DATA/"cr.parquet.meta")["sha256"]
    if not (OUT/"plan.json").exists():
        save(OUT/"plan.json",plan)
    assert plan==read(OUT/"plan.json")
    keys=list(inputs)
    Random(16).shuffle(keys)
    pending=[k for k in keys if not (OUT/"replies"/(k+".json")).exists()]
    print("unique",len(keys),"pending",len(pending),flush=True)
    if pending:
        api=client()
        def fetch(key):
            save(OUT/"replies"/(key+".json"),ask(api,PROMPT,inputs[key]))
        fetch(pending[0])
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(fetch,pending[1:]))
    score=metric()
    for case in cases:
        r=read(OUT/"replies"/(case["key"]+".json"))
        assert r["observation"]==inputs[case["key"]]
        pred=r["action"].get("answer")
        ok=isinstance(pred,str) and any(score(pred,a) for a in case["gold"] if a)
        case.update(correct=ok,prompt=r["usage"]["prompt_tokens"],total=r["usage"]["total_tokens"])
    save(OUT/"traces.json",cases)
    groups={arm:[c for c in cases if c["arm"]==arm] for arm in ("full","bm25","state","graph","hybrid")}
    summary={}
    for arm,rows in groups.items():
        summary[arm]=dict(sh=sum(t["correct"] for t in rows if "_sh_" in t["id"]),
                          mh=sum(t["correct"] for t in rows if "_mh_" in t["id"]),
                          **{k:sum(r[k] for r in rows) for k in ("correct","prompt","total")})
    for left,right in (("state","bm25"),("hybrid","graph"),("hybrid","state")):
        pairs=[(a["correct"],b["correct"]) for a,b in zip(groups[left],groups[right],strict=True)]
        summary[left+"-"+right]=dict(wins=pairs.count((True,False)),losses=pairs.count((False,True)))
    summary["unique"]=len(keys)
    summary["actual_tokens"]=sum({r["key"]:r["total"] for r in cases}.values())
    print(summary)
    save(OUT/"summary.json",summary)


if __name__=="__main__":
    main()
