from collections import Counter
from g7f import (OUT,read,save,local_request,model_context,action_of,validate,
                 asdict,Preferences,replace,sha,checked_reference)
from score_parts.layout_task import GoalSession,PageGrant
from score_parts.layout_preferences import resolve


def replay(case,arm):
    d=OUT/case["id"]
    refs={r["event"]:r for r in case["refs"]}
    rows=read(d/"audit.json")["rows"]
    state=GoalSession(Preferences())
    trace=[]
    for i,t in enumerate(case["turns"]):
        q=t["q"]
        error=""
        bindings={}
        tokens=0
        wrapped=False
        before=asdict(state.goal)
        route="local" if local_request(q) else "unknown"
        try:
            if route=="local":
                state.goal=state.goal.update(q)
                state.pending=""
                g=state.goal
                state.grant=PageGrant(g.pages,g.fallback_pages,q) if g.fallback_pages else None
            else:
                ctx=model_context(q,refs.values())
                route=ctx["route"]
                tool=arm=="tool"
                r=read(OUT/f"{d.name}-{i}-{int(tool)}.json")
                assert ctx==r["observation"]
                tokens=r["usage"]["total_tokens"]
                action=action_of(r,tool)
                if isinstance(action,dict) and route=="bindings" and action.get("tool")=="preferences":
                    wrapped=isinstance(action.get("arguments"),dict) and set(action["arguments"])==set(ctx["fields"])
                    if wrapped and arm=="legacy":
                        raise ValueError("flat")
                args=validate(ctx,action)
                bindings=args.pop("bindings",{})
                for event in bindings.values():
                    part=refs[event]["candidate"]
                    assert sha(d/part["file"])==part["sha"]
                state.apply(q,args,bindings,refs)
        except (ValueError,TypeError) as ex:
            error=str(ex)
            state.pending=q
        gold=Preferences(**t["goal"])
        expected=resolve(rows,gold,complete=True)[0]
        picked=state.solve(rows,complete=True)[0]
        def pdf(pool):
            return pool[0]["part"]["layout_metrics"]["pdf_sha256"] if pool else None
        correct=not error and bindings==t["binding"] and state.goal==gold and pdf(expected)==pdf(picked)
        trace.append(dict(turn=i+1,before=before,state=asdict(state.goal),bindings=bindings,error=error,
            passed=correct,ref_ok=bindings==t["binding"],wrapped=wrapped,route_error=route!=t["route"],
            excess=bool(picked and picked[0]["pages"]>(gold.fallback_pages or gold.pages)),
            needed=bool(expected and expected[0]["pages"]>gold.pages),pdf=pdf(picked),expected=pdf(expected),
            overgrant=state.goal.fallback_pages>gold.fallback_pages,tokens=tokens))
    save(OUT/f"{d.name}-{arm}-trace.json",trace)
    return trace


if __name__=="__main__":
    plan=read(OUT/"plan.json")
    summary={}
    for arm in plan["arms"]:
        groups=[replay(c,arm) for c in plan["cases"]]
        rows=sum(groups,[])
        summary[arm]=dict(sessions=sum(all(x["passed"] for x in g) for g in groups),
            turns=[sum(g[i]["passed"] for g in groups) for i in range(8)],
            final=sum(bool(g[-1]["pdf"]) and g[-1]["pdf"]==g[-1]["expected"] for g in groups),
            refs=sum(x["ref_ok"] for x in rows if x["turn"] in (1,6)),
            errors=Counter(x["error"] for x in rows if x["error"]),
            fallback=sum(x["passed"] and x["needed"] for x in rows),
            **{k:sum(x[k] for x in rows) for k in ["tokens","route_error","wrapped","passed","excess","needed","overgrant"]})
        print(arm,summary[arm])
    save(OUT/"summary.json",summary)
