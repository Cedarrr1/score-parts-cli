from g7b import OUT, read, save, Preferences, asdict

plan=read(OUT/"plan.json")
summary={}
wins={}
for arm in "ABC":
    sessions={}
    for c in plan["cases"]:
        work=c["id"]
        trace=read(OUT/f"{work}-{arm}-trace.json")
        prev=asdict(Preferences(**c["initial"]))
        assert len(trace)==8
        for i,x in enumerate(trace):
            response=read(OUT/f"{work}-{arm}-{i}.json")
            assert response["observation"]["current"]==prev
            assert response["observation"]["request"]==c["turns"][i]["request"]
            prev=x["state"]
        sessions[work]=trace
    rows=sum(sessions.values(),[])
    wins[arm]={w for w,t in sessions.items() if all(x["passed"] for x in t)}
    summary[arm]=dict(sessions=len(wins[arm]),final=sum(t[-1]["passed"] for t in sessions.values()),
        final_pdf=sum(bool(t[-1]["pdf"] and t[-1]["pdf"]==t[-1]["expected"]) for t in sessions.values()),
        refs=sum(x["ref"] is True for x in rows),errors=sum(bool(x["error"]) for x in rows),
        by_turn=[sum(t[i]["passed"] for t in sessions.values()) for i in range(8)],
        fallback=sum(x["needed"] and x["passed"] for x in rows),
        no_match=sum(not x["expected"] for x in rows),
        **{k:sum(x[k] for x in rows) for k in ("passed","tokens","violation","over","goal_loss","needed")})
    print(arm,summary[arm])
for a,b in ("AB","BC","AC"):
    summary[a+b]=[sorted(wins[a]-wins[b]),sorted(wins[b]-wins[a])]
    print(a,b,summary[a+b])
save(OUT/"summary.json",summary)
