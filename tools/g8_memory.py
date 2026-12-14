"""Synthetic paired memory retrieval and reasoning benchmark, no PDF rendering."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
from pathlib import Path
import hashlib
import json
import sys
from g5_eval import ask, client, save, read, MODEL

OUT = Path("output/g8")
PROMPT = """只输出 JSON {"path":["事件编号"],"grant":"unknown"}。path 按要求依次列出编号字符串。版本来源按从目标到父节点顺序列出，组合按请求顺序。证据缺失或同名歧义则 path=[]。只有询问授权才填 grant 为 active、revoked、expired 或 unknown，并且 path 仅列当前分支最后一次授权变更的事件编号。无变更返回空数组和 unknown。记录按时间升序，id为字符串。"""
if "--explicit" in sys.argv:
    OUT = OUT / "explicit"
    PROMPT = """只输出 JSON，必须有 path 和 grant 两个键。记录按时间升序。按题型选用以下独立规则。
恢复某版：path=[对应的id字符串]。组合：path=[页数来源id,谱表来源id]。查三代：path=[目标id,父id,祖父id,曾祖父id]。这三种题一律 grant="unknown"，不检查授权。
仅当问题询问授权：path=[该分支最近一次非空授权变更id]，grant 为 active、revoked 或 expired。若没有变更则 path=[] 且 grant="unknown"。
任何题型下，找不到所需记录或名称重复时 path=[] 且 grant="unknown"。"""


def build(n, branches, seed):
    rng = Random(seed)
    ids = list(map(str, rng.sample(range(100, 999), n)))
    log = []
    branch = "B1"
    for i, key in enumerate(ids):
        name = ["青石","晨星","林海","蓝湾","林海"][i] if i<5 else f"草稿{i}"
        parent = ids[i-1] if i and i<=3 else rng.choice(ids[:i]) if i else ""
        b = f"B{i%branches+1}"
        change = ""
        if b==branch and i==0 and seed%4!=3:
            change = "active"
        if b==branch and i==branches and seed%4 in (1,2):
            change = ["","revoked","expired"][seed%4]
        if b!=branch and i%3==1:
            change = "active"
        log.append(dict(id=key,name=name,parent=parent,branch=b,grant=change,
                        pages=rng.randint(1,5),staff=round(rng.uniform(4,7),2)))
    changes=[r for r in log if r["branch"]==branch and r["grant"]]
    last=changes[-1] if changes else None
    return dict(n=n,branches=branches,log=log,tests=[
        ("direct","恢复晨星版",ids[1:2],"unknown",ids[1:2]),
        ("combine","页数取青石，谱表取蓝湾", [ids[0],ids[3]],"unknown",[ids[0],ids[3]]),
        ("chain","从蓝湾起列出自身及向上三代的全部来源",ids[3::-1],"unknown",ids[3::-1]),
        ("ambiguous","恢复林海版",[],"unknown",[ids[2],ids[4]]),
        ("grant","B1 分支当前加页授权状态？",[last["id"]] if last else [],
         last["grant"] if last else "unknown",[last["id"]] if last else [])])


def views(c,t):
    kind,q,_,_,support=t
    rows=c["log"]
    text=[f'{r["id"]} {r["branch"]} 采用{r["name"]} 父={r["parent"]} 加页变更={r["grant"]} 最多{r["pages"]}页 谱表{r["staff"]}毫米' for r in rows]
    hits=[i for i,r in enumerate(rows) if r["name"] in q or
          ("授权" in q and r["branch"] in q and r["grant"])]
    graph={r["id"]:r for r in rows}
    keep=set()
    for i in hits:
        k=rows[i]["id"]
        for _ in range(4 if "来源" in q else 1):
            if not k:
                break
            keep.add(k)
            k=graph[k]["parent"]
    index=[{k:r[k] for k in ("id","name","branch","pages","staff")} for r in rows]
    # Follow parent IDs by scanning the original text log, without an adjacency index.
    scanned = set(hits)
    if "来源" in q:
        for _ in range(3):
            parents={text[i].split("父=")[1].split(" ")[0] for i in scanned}
            scanned.update(i for i,line in enumerate(text) if line.split()[0] in parents)
    for arm in range(7):
        indices=([len(rows)-1],range(len(rows)),hits,hits,
                 [i for i,r in enumerate(rows) if r["id"] in keep],
                 [i for i,r in enumerate(rows) if r["id"] in support],sorted(scanned))[arm]
        data=(rows,text,text,index,rows,rows,text)[arm]
        for budget in ("full","bounded"):
            visible=list(indices)
            if budget=="bounded":
                visible=visible[-6:]
            obs=dict(request=q,history=[data[i] for i in visible])
            cover=set(support)<={rows[i]["id"] for i in visible}
            if kind=="grant" and not support and (arm in (0,3) or (arm==1 and len(visible)<len(rows))):
                cover=False
            if arm==3 and kind in ("grant","chain") and support:
                cover=False
            yield arm,budget,obs,cover


def fetch(item):
    key,obs=item
    path=OUT/(key+".json")
    if not path.exists():
        save(path,ask(api,PROMPT,obs))
    r=read(path)
    assert r["observation"]==obs
    return r


if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    cases=[build(n,b,i*3+j) for i,n in enumerate((5,20,50,100)) for j,b in enumerate((1,3,5))]
    plan=dict(model=MODEL,prompt=PROMPT,cases=cases,budget="full and last six retrieved records")
    path=OUT/"plan.json"
    if not path.exists():
        save(path,plan)
    assert read(path)==json.loads(json.dumps(plan))
    queries={}
    trials=[]
    for i,c in enumerate(cases):
        for t in c["tests"]:
            kind,q,expected,permission,support=t
            for arm,budget,obs,coverage in views(c,t):
                key=hashlib.sha256(json.dumps(obs,sort_keys=True).encode()).hexdigest()[:24]
                queries[key]=obs
                trials.append(dict(case=i,kind=kind,arm=arm,budget=budget,key=key,
                                   expected=expected,permission=permission,coverage=coverage))
    jobs=list(queries.items())
    Random(8).shuffle(jobs)
    print(len(jobs),flush=True)
    api=client()
    with ThreadPoolExecutor(8) as pool:
        responses=dict(zip((k for k,_ in jobs),pool.map(fetch,jobs)))
    for r in trials:
        resp=responses[r["key"]]
        a=resp["action"]
        match=a.get("path")==r["expected"] and a.get("grant")==r["permission"]
        r.update(exact=match,grounded=match and r["coverage"],tokens=resp["usage"]["prompt_tokens"])
    save(OUT/"traces.json",trials)
    summary=[]
    for mode in ("full","bounded"):
        for arm in range(7):
            group=[r for r in trials if r["arm"]==arm and r["budget"]==mode]
            counts={k:sum(r[k] for r in group) for k in ("coverage","exact","grounded","tokens")}
            by=[sum(r["grounded"] for r in group if r["kind"]==t[0]) for t in cases[0]["tests"]]
            print(mode,arm,list(counts.values()),by)
            summary.append(dict(budget=mode,arm=arm,by=by,**counts))
    save(OUT/"summary.json",summary)
