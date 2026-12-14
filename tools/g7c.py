"""Paired G7c evaluation on the frozen G7b requests."""
from g7b import ROOT, OUT as OLD, MODEL, read, save, ask, client, Random, ThreadPoolExecutor, asdict, Preferences, design
from score_parts.layout_task import GoalSession
from score_parts.task_memory import references

OUT=ROOT.parent/"g7c"
BASE="""只输出JSON {"changes":{}}。changes仅写用户本轮要求更新的字段，pages上限、staff谱表下限、priority均衡或省纸或大谱表、fallback_pages条件备用页数，0撤销。组合或继承清除授权，由程序执行。"""
PROMPTS=[BASE+"另返回events数组，按页数、谱表顺序列出去重的历史事件编号字符串。changes中包含历史数值。",
         BASE+"另返回bindings对象，把各历史字段pages和staff分别映射到来源事件编号字符串。继承全部限制时两个字段均绑定。changes不得包含绑定的数值或历史授权。"]


def run(job):
    c,plan,arm=job
    work=plan["id"]
    rows=read(ROOT/work/"audit.json")["rows"]
    refs={x["event"]:x for x in references(c["score"],c["work"]["pid"])}
    session=GoalSession(Preferences(**plan["initial"]))
    bound=arm in "CD"
    history=[]
    trace=[]
    for i,t in enumerate(plan["turns"]):
        q=t["request"]
        obs=dict(current=asdict(session.goal),request=q)
        if arm in "AC":
            obs["history"]=c["log"]+history
        else:
            obs.update(versions=c["facts"],transitions=[{k:v for k,v in h.items() if k not in ("user","action")} for h in history])
        path=OUT/f"{work}-{arm}-{i}.json"
        if not path.exists():
            save(path,ask(api,PROMPTS[int(bound)],obs))
        response=read(path)
        assert response["observation"]==obs
        a=response["action"]
        before=asdict(session.goal)
        err=""
        b=a.get("bindings",{}) if bound else {}
        ev=a.get("events",[]) if not bound else []
        try:
            if not isinstance(b,dict) or not isinstance(ev,list) or not isinstance(a.get("changes"),dict):
                raise ValueError("invalid schema")
            if bound:
                ev=list(dict.fromkeys(b[k] for k in ("pages","staff") if k in b))
            if any(not isinstance(e,str) or e not in refs for e in ev):
                raise ValueError("unknown event")
            session.apply(q,a["changes"],b,refs,historical=bool(ev))
        except (ValueError,TypeError) as ex:
            err=str(ex)
            session.pending=q
        choices,_=session.solve(rows,complete=True)
        pages=choices[0]["pages"] if choices else None
        state=asdict(session.goal)
        history.append(dict(user=q,action=a,events=ev,delta={k:v for k,v in state.items() if v!=before[k]},pages=pages,error=err))
        gold=t["goal"]
        ids=t["events"]
        correct=(b==({"pages":ids[0],"staff":ids[-1]} if ids else {})) if bound else ev==ids
        from score_parts.layout_preferences import resolve
        expected=resolve(rows,Preferences(**gold),complete=True)[0]
        def pdf(pool):
            return pool[0]["part"]["layout_metrics"]["pdf_sha256"] if pool else None
        trace.append(dict(passed=not err and correct and state==gold and pdf(choices)==pdf(expected),
                          state=state,error=err,ref=correct,pdf=pdf(choices),expected=pdf(expected),
                          over=bool(pages and pages>(gold["fallback_pages"] or gold["pages"])),
                          tokens=response["usage"]["prompt_tokens"]))
    save(OUT/f"{work}-{arm}-trace.json",trace)
    return trace


def oracle(c,p):
    refs={r["event"]:r for r in c["facts"]}
    old=read(OLD/f"{p['id']}-B-5.json")
    x,y=old["action"]["events"]
    s=GoalSession(Preferences(**old["observation"]["current"]))
    return asdict(s.apply(p["turns"][5]["request"],dict(priority="省纸"),dict(pages=x,staff=y),refs))==p["turns"][5]["goal"]


if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    cases=read(ROOT/"plan.json")["cases"]
    plans=read(OLD/"plan.json")["cases"]
    assert list(map(design,cases))==plans
    print("oracle",sum(oracle(c,p) for c,p in zip(cases,plans)),flush=True)
    spec=dict(model=MODEL,prompts=PROMPTS,cases=plans)
    if not (OUT/"plan.json").exists():
        save(OUT/"plan.json",spec)
    assert read(OUT/"plan.json")==spec
    jobs=[(c,p,a) for c,p in zip(cases,plans) for a in "ABCD"]
    Random(7).shuffle(jobs)
    api=client()
    with ThreadPoolExecutor(8) as pool:
        results=list(pool.map(run,jobs))
    summary={}
    for arm in "ABCD":
        group=[r for j,r in zip(jobs,results) if j[2]==arm]
        rows=sum(group,[])
        summary[arm]=dict(sessions=sum(all(x["passed"] for x in r) for r in group),
            turns=[sum(r[i]["passed"] for r in group) for i in range(8)],
            final=sum(r[-1]["pdf"]==r[-1]["expected"] for r in group),
            errors=sum(bool(x["error"]) for x in rows),
            **{k:sum(x[k] for x in rows) for k in ("over","passed","tokens")})
        print(arm,summary[arm])
    save(OUT/"summary.json",summary)
