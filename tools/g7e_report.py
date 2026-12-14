from collections import Counter
from g7e import OUT, read, save, GoalSession, Preferences, resolve, asdict, validate, model_context

cases=read(OUT/"plan.json")["cases"]
stats={}
for arm in ("A","B","B_replay"):
    groups=[]
    for c in cases:
        if not c["turns"]:
            continue
        w=c["id"]
        rows=read(OUT/w/"audit.json")["rows"]
        refs={r["event"]:r for r in c["refs"]}
        trace=read(OUT/f"{w}-{arm[0]}-trace.json")
        prev=asdict(Preferences())
        current=Preferences()
        for i,(x,t) in enumerate(zip(trace,c["turns"])):
            assert x["before"]==prev
            prev=x["state"]
            if arm!="B_replay":
                continue
            q=t["request"]
            err=""
            b={}
            try:
                if x["route"]=="local":
                    current=current.update(q)
                else:
                    r=read(OUT/f"{w}-B-{i}.json")
                    ctx=model_context(q,refs.values())
                    assert ctx==r["observation"]
                    a=r["action"]
                    args=a.get("arguments",{})
                    if ctx["route"]=="bindings" and set(args)==set(ctx["fields"]):
                        x["wrapped"]=True
                        a=dict(a,arguments=dict(bindings=args))
                    args=validate(ctx,a)
                    b=args.pop("bindings",{})
                    from score_parts.layout_task import model_goal,compile_fields
                    current=compile_fields(current,q,args,b,refs) if b else model_goal(current,q,args)
            except (ValueError,TypeError) as ex:
                err=str(ex)
            out=resolve(rows,current,complete=True)[0] if not err else []
            pdf=out[0]["part"]["layout_metrics"]["pdf_sha256"] if out else None
            x.update(passed=not err and b==t["bindings"] and asdict(current)==t["goal"] and pdf==x["expected"],
                     ref_ok=b==t["bindings"],pdf=pdf,error=err,state=asdict(current),
                     excess=bool(out and out[0]["pages"]>(t["goal"]["fallback_pages"] or t["goal"]["pages"])),
                     permission=current.fallback_pages>t["goal"]["fallback_pages"])
        groups.append(trace)
    allrows=sum(groups,[])
    s=dict(sessions=sum(all(x["passed"] for x in g) for g in groups),
        final=sum(g[-1]["pdf"]==g[-1]["expected"] and bool(g[-1]["pdf"]) for g in groups),
        turns=[sum(g[i]["passed"] for g in groups) for i in range(8)],
        calls=sum(bool(x["tokens"]) for x in allrows),wrapped=sum(x.get("wrapped",False) for x in allrows),
        refs=sum(x["ref_ok"] for x in allrows if x["turn"] in (1,6)),
        errors=Counter(x["error"] for x in allrows if x["error"]),
        **{k:sum(x[k] for x in allrows) for k in ["passed","tokens","bad_route","excess","permission","needed"]})
    print(arm,s)
    stats[arm]=s
save(OUT/"summary.json",stats)
