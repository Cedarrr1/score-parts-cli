"""Separate post-holdout probes. Scripted clarification, live model, injected first errors."""
from g7f import (OUT, read, save, client, model_context, request, action_of,
                 ThreadPoolExecutor, validate, Preferences, asdict)
from score_parts.layout_router import decide
from score_parts.layout_task import GoalSession
from score_parts.layout_task import names

DEST=OUT/"recovery"


def probe(case):
    work=case["id"]
    first=case["turns"][0]
    expected=first["binding"]
    a,b=expected["pages"],expected["staff"]
    refs={r["event"]:r for r in case["refs"]}
    name=next(names(refs[a]))
    duplicate=[dict(r,requests=["保存为"+name+"版"]) if r["event"]==b else r for r in refs.values()]
    problems=[(f"请取{name}版的页数",duplicate),("取#99999版的页数",refs.values())]
    blocked=[]
    for q,items in problems:
        try:
            model_context(q,items)
            blocked.append(False)
        except ValueError:
            blocked.append(True)
    ctx=model_context(first["q"],refs.values())
    outcomes={}
    def live(tag,obs):
        return action_of(request(api,DEST/f"{work}-{tag}.json",obs,True),True)
    def matches(action,obs):
        try:
            args=validate(obs,action)
            bindings=args.pop("bindings",{})
            state=GoalSession(Preferences())
            goal=state.apply(obs["request"],args,bindings,refs)
            return bindings==expected and asdict(goal)==first["goal"]
        except ValueError:
            return False
    vague=model_context("请把前面那版的页数上限和另一版的谱表下限组合起来",refs.values())
    response=live("vague",vague)
    outcomes["asked"]=response.get("tool")=="clarify"
    follow=model_context(f"用#{a}的页数和#{b}的谱表下限",duplicate)
    outcomes["explicit"]=matches(live("explicit",follow),follow)
    for kind,values in [("collapse",dict(pages=b,staff=b)),("missing",dict(pages=a))]:
        calls=[]
        def repair(obs):
            calls.append(obs)
            if len(calls)==1:
                return dict(tool="preferences",arguments=dict(bindings=values))
            return live(kind,obs)
        try:
            result=decide(ctx,repair)
            outcomes[kind]=matches(result,ctx)
        except ValueError:
            outcomes[kind]=False
        outcomes[kind+"_calls"]=len(calls)
    outcomes.update(duplicate=blocked[0],missing_id=blocked[1])
    return dict(work=work,**outcomes)


if __name__=="__main__":
    DEST.mkdir(exist_ok=True)
    api=client()
    cases=read(OUT/"plan.json")["cases"]
    with ThreadPoolExecutor(6) as pool:
        results=list(pool.map(probe,cases))
    summary={k:sum(x[k] for x in results) for k in results[0] if k!="work"}
    save(DEST/"summary.json",dict(summary=summary,rows=results))
    print(summary)

