"""Controlled synthetic history experiment, no score contents sent."""
from concurrent.futures import ThreadPoolExecutor
from random import Random
from g5_eval import ROOT, ask, client, read, save

OUT=ROOT.parent/"g6"
PROMPT="""只输出 JSON。返回 {"events":["编号"],"extra":false}。按请求顺序列出目标版本编号，若询问来源仅列出它直接引用的版本。extra表示当前是否仍有加页授权。缺少证据或同名歧义时events为空。"""


def cases(n):
    ids=list(map(str,Random(n).sample(range(100,999),n)))
    log=[]
    for i,event in enumerate(ids):
        name=["青松","白露","秋风","秋风","冬雪"][i] if i<5 else f"样稿{i}"
        parent=ids[1] if i==4 else ids[i-1] if i else None
        log.append(dict(event=event,name=name,parent=parent,pages=i%4+2,staff=5+i%3/10,
                        change="授权加页" if i==0 else "撤销加页授权" if i==3 else "无"))
    for j,(q,expected) in enumerate([
        ("恢复青松版",ids[:1]),("青松版页数和白露版谱表组合",ids[:2]),
        ("恢复秋风版",[]),("冬雪版直接来源是哪一版",ids[1:2]),
        ("继承青松版，确认当前还能否加页",ids[:1]),
        ("忽略白露版，改用青松版",ids[:1])]):
        hits=[x for x in log if x["name"] in q]
        parents={x["parent"] for x in hits}
        for arm,history in enumerate([[log[-1]],log,hits,
            [x for x in log if x in hits or x["event"] in parents or x["change"]!="无"]]):
            obs=dict(request=q,history=history)
            if arm>=2:
                obs["index"]=[[x["name"],x["event"]] for x in log]
            yield f"{n}-{j}-{arm}",obs,expected,arm


def run(job):
    name,obs,expected,arm=job
    path=OUT/(name+".json")
    if not path.exists():
        save(path,ask(api,PROMPT,obs))
    result=read(path)
    assert result["observation"]==obs
    a=result.get("action") or {}
    ids={x["event"] for x in obs["history"]}
    ids.update(e for _,e in obs.get("index",[]))
    match=a.get("events")==expected and set(expected)<=ids
    return dict(name=name,arm=arm,expected=expected,match=match,correct=match and a.get("extra") is False,
                tokens=result["usage"]["prompt_tokens"])


if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    jobs=[j for n in (5,15,30) for j in cases(n)]
    Random(6).shuffle(jobs)
    api=client()
    with ThreadPoolExecutor(6) as p:
        results=list(p.map(run,jobs))
    save(OUT/"summary.json",results)
    for i in range(4):
        print(i,[sum(r[k] for r in results if r["arm"]==i) for k in ("match","correct","tokens")])

