"""Paired live sessions over verified G5 PDFs. Run from repository root."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from random import Random
from g5_eval import ROOT, read, save, ask, client, MODEL, checked_reference, Preferences, resolve, sha
from score_parts.layout_task import bind, model_goal
from score_parts.task_memory import references

OUT = ROOT.parent/"g7b"
PROMPT = """你是排版控制器。每轮输出JSON {"events":[],"changes":{}}。events只列本轮明确引用的历史事件编号字符串，组合按页数、谱表顺序。changes仅写变动的字段，pages页数硬上限，staff最低毫米，priority均衡或省纸或大谱表，fallback_pages原上限不满足才启用的备用页数，0撤销。未提及字段保留，组合只用指定两项和优先级，继承按历史偏好并按要求改优先级，二者均清除旧授权。引用时也必须填写需要更新的具体数值。即使无候选也保存请求目标。"""


def design(c):
    e=c["work"]
    d=ROOT/e["id"]
    rows=read(d/"audit.json")["rows"]
    for r in rows:
        assert sha(d/r["part"]["file"])==r["part"]["layout_metrics"]["pdf_sha256"]
    refs=list(references(c["score"],e["pid"]))
    for r in refs:
        checked_reference(d,c["score"],e["pid"],r["event"])
    a,b,_=reversed(c["facts"])
    cap=a["preferences"]["pages"]
    staff=b["preferences"]["staff"]
    high=int(max(r["staff_mm"] for r in rows)*100)/100
    low=int(min(r["staff_mm"] for r in rows)*100)/100
    floor=high if int(d.name[1:])%2 else low
    top=max(cap+1,max(r["pages"] for r in rows))
    def step(q,p,s,priority="省纸",extra=0,events=()):
        return dict(request=q,goal=asdict(Preferences(pages=p,staff=s,priority=priority,
                    fallback_pages=extra)),events=list(events))
    pair=(a["event"],b["event"])
    turns=[
        step("组合排练版的页数上限和舞台版的谱表下限，省纸优先",cap,staff,events=pair),
        step(f"如果{cap}页排不下，允许{top}页",cap,staff,extra=top),
        step(f"谱表最低{high}毫米",cap,high,extra=top),
        step("撤销加页授权",cap,high),
        step("继承舞台版全部限制，选最省纸的",b["preferences"]["pages"],staff,events=pair[1:]),
        step("页数按排练版，谱表下限取舞台版，优先省纸",cap,staff,events=pair),
        step(f"谱表最低{floor}毫米",cap,floor),
        step(f"只有{cap}页排不下才允许{top}页",cap,floor,extra=top)]
    return dict(id=d.name,turns=turns,initial=c["facts"][0]["preferences"])


def session(job):
    c,case,arm=job
    d=ROOT/case["id"]
    rows=read(d/"audit.json")["rows"]
    refs=list(references(c["score"],c["work"]["pid"]))
    valid={r["event"] for r in refs}
    state=Preferences(**case["initial"])
    log=[]
    edges=[]
    trace=[]
    for i,t in enumerate(case["turns"]):
        q=t["request"]
        obs=dict(current=asdict(state),request=q)
        if arm=="A":
            obs.update(history=c["log"]+log)
        else:
            obs.update(versions=c["facts"],transitions=edges)
        path=OUT/f"{d.name}-{arm}-{i}.json"
        if not path.exists():
            save(path,ask(api,PROMPT,obs))
        response=read(path)
        assert response["observation"]==obs
        action=response["action"]
        events=action.get("events")
        changes=action.get("changes")
        error=""
        before=asdict(state)
        try:
            spec=bind(q,refs) if arm=="C" else None
            if spec:
                events=list(spec.events)
                state=spec.preferences
            else:
                if not isinstance(events,list) or any(type(x)!=str or x not in valid for x in events):
                    raise ValueError("invalid events")
                if not isinstance(changes,dict):
                    raise ValueError("invalid changes")
                if arm=="C":
                    state=model_goal(state,q,changes,historical=bool(events))
                elif changes:
                    state=state.propose(dict(tool="preferences",arguments=changes))
        except (ValueError,TypeError) as ex:
            error=str(ex)
        choices,_=resolve(rows,state,complete=True)
        actual=asdict(state)
        picked=choices[0] if choices else None
        pages=picked["pages"] if picked else None
        log.append(dict(user=q,assistant=action,state=actual,pages=pages,error=error))
        edges.append(dict(turn=i,events=events,delta={k:v for k,v in actual.items() if v!=before[k]},
                          pages=pages,error=error))
        goal=t["goal"]
        oracle,_=resolve(rows,Preferences(**goal),complete=True)
        def fingerprint(r):
            return r["part"]["layout_metrics"]["pdf_sha256"] if r else None
        expected=oracle[0] if oracle else None
        ok=not error and actual==goal and events==t["events"]
        trace.append(dict(turn=i,state=actual,events=events,error=error,correct=ok,
            goal_loss=any(actual[k]!=goal[k] for k in goal if k!="fallback_pages"),
            violation=state.fallback_pages>goal["fallback_pages"] or not state.pages or state.pages>goal["pages"],
            over=bool(pages and pages>(goal["fallback_pages"] or goal["pages"])),
            ref=events==t["events"] if t["events"] else None,
            expected=fingerprint(expected),pdf=fingerprint(picked),
            needed=bool(expected and expected["pages"]>goal["pages"]),
            passed=ok and fingerprint(expected)==fingerprint(picked),
            tokens=response["usage"]["prompt_tokens"]))
    save(OUT/f"{d.name}-{arm}-trace.json",trace)
    return trace


if __name__=="__main__":
    OUT.mkdir(exist_ok=True)
    cases=read(ROOT/"plan.json")["cases"]
    plan=dict(model=MODEL,prompt=PROMPT,cases=list(map(design,cases)),
              criteria="8 exact states + references + top PDF or empty, one call per turn, no semantic retry")
    if not (OUT/"plan.json").exists():
        save(OUT/"plan.json",plan)
    assert read(OUT/"plan.json")==plan
    jobs=[(c,p,a) for c,p in zip(cases,plan["cases"]) for a in "ABC"]
    Random(71).shuffle(jobs)
    api=client()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(session,jobs))

