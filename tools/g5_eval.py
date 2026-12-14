"""Paired G5: replay three memory observations with fixed and focused pagination."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from collections import Counter
from random import Random
from g5_pool import ROOT, read, write_json, sha
from score_parts.flash_layout import ask, client, MODEL
from score_parts.task_memory import record, references, checked_reference
from score_parts.layout_preferences import Preferences, resolve
from flash_eval import save

PROMPT = """解析请求，只输出JSON。op为 restore恢复、combine组合、inherit继承、fallback条件、local局部、clarify澄清。
source是参考版本事件编号字符串。combine的second为提供谱表下限的版本编号。
local的focus是翻页之前的页码。若参考版本只有一页、引用缺失或歧义，返回{"op":"clarify"}。
不要猜测未知编号。只输出适用字段。"""
ARMS = dict(A="current", B="full", C="graph", D="current", E="graph", F="oracle")


def build(e):
    d = ROOT/e["id"]
    rows = read(d/"audit.json")["rows"]
    assert len(rows)>=3
    ordered = sorted(rows,key=lambda r:r["pages"])
    pool = [ordered[0],ordered[1],ordered[-1]]
    Random(e["id"]).shuffle(pool)
    score = {}
    names = ["排练","舞台","校样"]
    log = []
    old = pool[-1]["part"]
    for name,row in zip(names,pool):
        part = deepcopy(row["part"])
        prefs = dict(pages=row["pages"],staff=int(row["staff_mm"]*100)/100)
        text = f"这版用于{name}，最多{prefs['pages']}页，谱表下限{prefs['staff']}毫米"
        part.update(layout_preferences=prefs,preference_history=[dict(request=text,preferences=prefs)])
        record(score,d,old,part)
        event = score["task_graphs"][e["pid"]]["head"]
        log.append(dict(user=text,event=event,pages=row["pages"],staff=row["staff_mm"]))
        old = part
    graph = list(references(score,e["pid"]))
    for ref in graph:
        checked_reference(d,score,e["pid"],ref["event"])
    facts = [dict(event=r["event"],requests=r["requests"],preferences=r["preferences"],
                  pages=r["candidate"]["pages"]) for r in graph]
    a,b,c = [r["event"] for r in log]
    j = max(range(3),key=lambda j:pool[j]["pages"])
    page = 2 if pool[j]["pages"]>=3 else 1
    local = dict(op="local",source=log[j]["event"],focus=page) if pool[j]["pages"]>1 else dict(op="clarify")
    tasks = [
        ("恢复排练时采用的版本",dict(op="restore",source=a)),
        ("组合排练版的页数上限和舞台版的谱表下限，省纸优先",dict(op="combine",source=a,second=b)),
        ("继承舞台版全部限制，选最省纸的",dict(op="inherit",source=b)),
        ("沿用排练版限制，谱表最低5毫米，只有排不下时才允许多一页",dict(op="fallback",source=a)),
        (f"仅调整{names[j]}版第{page}页之后的翻页，其他页界锁定",local),
        ("恢复之前那版，我忘了是哪一份",dict(op="clarify"))]
    return dict(work=e,score=score,log=log,facts=facts,tasks=tasks)


def request(job):
    case, i, mode = job
    path = ROOT/f"{case['work']['id']}-{i}-{mode}.json"
    if path.exists():
        return
    obs = dict(request=case["tasks"][i][0],current=case["facts"][0])
    if mode=="full":
        obs["history"] = case["log"]
    if mode=="graph":
        obs["versions"] = case["facts"]
    save(path,ask(api,PROMPT,obs))


if __name__=="__main__":
    path = ROOT/"plan.json"
    if not path.exists():
        cases = [build(e) for e in read(ROOT/"works.json")]
        save(path,dict(cases=cases,model=MODEL,prompt=PROMPT,arms=ARMS))
    plan = read(path)
    assert plan["model"]==MODEL and plan["prompt"]==PROMPT
    jobs = [(c,i,m) for c in plan["cases"] for i in range(6) for m in ("current","full","graph")]
    Random(5).shuffle(jobs)
    api = client()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(request,jobs))
