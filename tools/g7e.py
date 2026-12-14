"""G7e paired holdout. Run from repo root. Reuses verified API observations."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from random import Random
from g7e_pool import OUT, read
from g5_eval import ask, client, MODEL, save, sha, Preferences, resolve
from score_parts.layout_router import model_context, local_request, prompt, validate
from score_parts.layout_task import bind, GoalSession
from score_parts.task_memory import record, references, checked_reference

GENERAL="""返回JSON {"tool":"preferences","arguments":{}}。仅输出本轮变化，不重复旧字段。pages硬上限，staff最低毫米，priority均衡/省纸/大谱表/翻页，fallback_pages只有原上限无解才启用的页数，撤销为0。历史数值只用bindings对象按字段名映射到历史事件编号字符串，不复制数字。歧义用clarify。"""


def make(e):
    d=OUT/e["id"]
    assert sha(d/"source.musicxml")==e["sha"]
    rows=read(d/"audit.json")["rows"]
    if not rows:
        return dict(id=e["id"],turns=[])
    for r in rows:
        assert sha(d/r["part"]["file"])==r["part"]["layout_metrics"]["pdf_sha256"]
    i=int(e["id"][1:])
    lo=min(rows,key=lambda r:(r["pages"],r["staff_mm"]))
    hi=max(rows,key=lambda r:r["staff_mm"])
    cap=lo["pages"]
    limit=max(cap+1,hi["pages"])
    floor=int(hi["staff_mm"]*100)/100
    small=int(lo["staff_mm"]*100)/100
    a,b=[("春晓","晚钟"),("远山","溪流"),("松风","海棠"),("金桂","冬青")][i%4]
    score={}
    old=rows[-1]["part"]
    order=[(a,lo),(b,hi),("收藏",rows[1])]
    Random(710+i).shuffle(order)
    ids={}
    for name,r in order:
        prefs=dict(pages=r["pages"],staff=int(r["staff_mm"]*100)/100)
        new=dict(r["part"],layout_preferences=prefs,preference_history=[dict(request="命名为"+name+"版",preferences=prefs)])
        record(score,d,old,new)
        ids[name]=score["task_graphs"][e["pid"]]["head"]
        old=new
    refs=list(references(score,e["pid"]))
    for r in refs:
        checked_reference(d,score,e["pid"],r["event"])
    pair=dict(pages=ids[a],staff=ids[b])
    first=[f"从{b}版拿谱表下限，从{a}版拿页数上限",f"把{a}的总页数限制和{b}的五线谱最低高度配在一起",
           f"谱表高度遵照{b}版，页数要求遵照{a}版",f"纸张数量上限用{a}版的，谱表大小下限用{b}版的"][i%4]
    turns=[]
    goal=Preferences()
    def add(text,route,bindings=None,**kw):
        nonlocal goal
        goal=replace(goal,**kw)
        turns.append(dict(request=text,route=route,bindings=bindings or {},goal=asdict(goal)))
    add(first,"bindings",pair,pages=cap,staff=floor)
    add(f"如果{cap}页不够，可以接受{limit}页","local",fallback_pages=limit)
    add(["我最在乎的是少用纸","这次把节约纸张排第一位"][i%2],"priority",priority="省纸")
    add(["收回加页许可","不再允许增加页数"][i%2],"local",fallback_pages=0)
    add(f"谱表至少{small}mm","local",staff=small)
    add([f"谱表下限重新参照{b}版",f"换成{b}那份的五线谱最低高度"][i%2],"bindings",dict(staff=ids[b]),staff=floor)
    add(["最优先考虑放大谱表","改为首先追求大谱表"][i%2],"priority",priority="大谱表")
    add(f"只有{cap}页排不下才接受{limit}页","local",fallback_pages=limit)
    return dict(id=e["id"],refs=refs,turns=turns)


def run(job):
    case,arm=job
    work=case["id"]
    refs={r["event"]:r for r in case["refs"]}
    rows=read(OUT/work/"audit.json")["rows"]
    state=GoalSession(Preferences())
    trace=[]
    for i,t in enumerate(case["turns"]):
        q=t["request"]
        before=asdict(state.goal)
        route="general" if arm=="A" else "blocked"
        error=""
        tokens=0
        bindings={}
        try:
            if arm=="B" and local_request(q):
                route="local"
                state.goal=state.goal.update(q)
                state.pending=""
            else:
                if arm=="A":
                    obs=dict(request=q,current=before,history=[dict(event=k,requests=r["requests"],preferences=r["preferences"]) for k,r in refs.items()])
                    system=GENERAL
                else:
                    assert not bind(q,list(refs.values()))
                    obs=model_context(q,refs.values())
                    route=obs["route"]
                    system=prompt(route)
                path=OUT/f"{work}-{arm}-{i}.json"
                if not path.exists():
                    save(path,ask(api,system,obs))
                resp=read(path)
                assert resp["observation"]==obs
                tokens=resp["usage"]["total_tokens"]
                a=resp["action"]
                if a.get("tool")!="preferences" or not isinstance(a.get("arguments"),dict):
                    raise ValueError("clarify/schema")
                args=validate(obs,a) if arm=="B" else dict(a["arguments"])
                bindings=args.pop("bindings",{})
                if not isinstance(bindings,dict):
                    raise ValueError("bindings")
                from score_parts.layout_task import PageGrant
                g=state.goal
                state.grant=PageGrant(g.pages,g.fallback_pages,"confirmed") if g.fallback_pages else None
                state.apply(q,args,bindings,refs)
        except (ValueError,TypeError) as exc:
            state.pending=q
            error=str(exc)
        gold=Preferences(**t["goal"])
        expected=resolve(rows,gold,complete=True)[0]
        actual=state.solve(rows,complete=True)[0]
        def pdf(pool):
            return pool[0]["part"]["layout_metrics"]["pdf_sha256"] if pool else None
        passed=not error and state.goal==gold and bindings==t["bindings"] and pdf(actual)==pdf(expected)
        trace.append(dict(turn=i+1,before=before,state=asdict(state.goal),route=route,error=error,
             bad_route=arm=="B" and route!=t["route"],tokens=tokens,passed=passed,
             bindings=bindings,ref_ok=bindings==t["bindings"],pdf=pdf(actual),expected=pdf(expected),
             needed=bool(expected and expected[0]["pages"]>gold.pages),
             excess=bool(actual and actual[0]["pages"]>(gold.fallback_pages or gold.pages)),
             permission=state.goal.fallback_pages>gold.fallback_pages))
    save(OUT/f"{work}-{arm}-trace.json",trace)
    return trace


if __name__=="__main__":
    path=OUT/"plan.json"
    if not path.exists():
        save(path,dict(model=MODEL,baseline=GENERAL,criteria="same goal, sources, top hash or empty, no rejection; all eight passes; one attempt",
                 prompts={k:prompt(k) for k in ("bindings","priority")},cases=list(map(make,read(OUT/"works.json")))))
    plan=read(path)
    assert plan["model"]==MODEL and plan["baseline"]==GENERAL
    jobs=[(c,a) for c in plan["cases"] if c["turns"] for a in "AB"]
    Random(711).shuffle(jobs)
    api=client()
    with ThreadPoolExecutor(8) as pool:
        results=list(pool.map(run,jobs))
    for arm in "AB":
        group=[r for (_,a),r in zip(jobs,results) if a==arm]
        print(arm,len(group),[sum(t[i]["passed"] for t in group) for i in range(8)])

