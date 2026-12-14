"""Offline paired G5 scoring. Never call the parser during replay."""
from collections import Counter
from statistics import pvariance
from g5_eval import ROOT, read, save, Preferences, resolve, ARMS, checked_reference, sha


def local_result(d, gold, mode, ref):
    run = read(d/"local.json")
    data = run[mode]
    audit = [a for a in data["audit"] if a["accepted"]]
    choices = data["candidates"]
    assert len(audit) == len(choices)
    focus = gold["focus"]
    valid = [c["id"] for c, a in zip(choices, audit)
             if c["changed"] == [focus] and len(c["systems"]) == ref["pages"]
             and a["staff_mm"] >= ref["preferences"]["staff"] and (d/a["file"]).exists()]
    detail = dict(count=len(choices), valid=valid, collateral=sum(
        bool(set(c["changed"]) - {focus}) for c in choices), attempts=len(data["audit"]))
    if mode == "focused" and len(choices)>1:
        def rank(c):
            rest = c["turns"][focus-1]["rest_seconds"]
            return (rest if rest is not None else -1, -pvariance(c["systems"]))
        detail["review"] = run["review"]["action"]["id"]
        detail["best"] = max(choices,key=rank)["id"]
    return ("pdf" if 1 in valid else "invalid_first" if choices else "no_candidate"), detail


def execute(d, rows, facts, gold, mode):
    op = gold["op"]
    if op == "clarify":
        return "clarify", {}
    ref = facts[gold["source"]]
    if op == "restore":
        return "pdf", dict(event=ref["event"])
    if op == "local":
        return local_result(d,gold,mode,ref)
    cap = ref["preferences"]["pages"]
    staff = facts[gold.get("second", gold["source"])]["preferences"]["staff"]
    fallback = op == "fallback"
    if fallback:
        staff = 5
    pref = Preferences(pages=cap, staff=staff, priority="省纸", fallback_pages=cap+1 if fallback else 0)
    result, note = resolve(rows,pref,complete=True)
    feasible = [r for r in rows if r["pages"] <= cap+int(fallback) and r["staff_mm"] >= staff]
    key = lambda r:(r["pages"],-r["staff_mm"])
    detail = dict(cap=cap,staff=staff,note=note)
    if not feasible:
        assert not result
        return "pool_empty", detail
    assert result and key(result[0]) == min(map(key,feasible))
    return "pdf", dict(detail,file=result[0]["part"]["file"],expanded=result[0]["pages"]>cap)


def main():
    plan = read(ROOT/"plan.json")
    assert len({c["work"]["family"] for c in plan["cases"]}) == len(plan["cases"]) == 20
    traces = []
    diagnostic = []
    for case in plan["cases"]:
        e = case["work"]
        d = ROOT/e["id"]
        rows = read(d/"audit.json")["rows"]
        assert sha(d/"source.musicxml")==e["sha"]
        for r in rows:
            assert sha(d/r["part"]["file"]) == r["part"]["layout_metrics"]["pdf_sha256"]
        facts = {f["event"]:f for f in case["facts"]}
        for event in facts:
            checked_reference(d,case["score"],e["pid"],event)
        for i,(request,gold) in enumerate(case["tasks"]):
            for arm,memory in ARMS.items():
                action,visible,tokens = gold,set(facts),0
                if memory != "oracle":
                    reply = read(ROOT/f"{e['id']}-{i}-{memory}.json")
                    obs = reply["observation"]
                    assert obs["request"] == request and reply["model"] == plan["model"]
                    visible = {x["event"] for x in [obs["current"],*obs.get("history",[]),*obs.get("versions",[])]}
                    action = reply.get("action") or {}
                    tokens = reply["usage"]["prompt_tokens"]
                match = all(action.get(k)==v for k,v in gold.items())
                grounded = match and all(gold[k] in visible for k in ("source","second") if k in gold)
                if arm == "E" and gold["op"] == "local":
                    repaired = dict(action)
                    matches = [v["event"] for v in obs["versions"]
                               if any(name+"版" in request and any(name in s for s in v["requests"])
                                      for name in ("排练","舞台","校样"))]
                    if len(matches)==1 and action.get("op")=="local":
                        repaired.setdefault("source",matches[0])
                    correct = all(repaired.get(k)==v for k,v in gold.items())
                    diagnostic.append(dict(work=e["id"], repaired=correct,
                                           fixed=local_result(d,gold,"fixed",facts[gold["source"]]),
                                           focused=local_result(d,gold,"focused",facts[gold["source"]])))
                status,detail = "unresolved",{}
                if grounded:
                    status,detail = execute(d,rows,facts,gold,"fixed" if arm in "ABC" else "focused")
                traces.append(dict(work=e["id"],task=i,arm=arm,op=gold["op"],action=action,
                                   match=match,grounded=grounded,tokens=tokens,status=status,detail=detail))
    summary = {}
    for arm in ARMS:
        group = [t for t in traces if t["arm"]==arm]
        summary[arm] = dict(grounded=sum(t["grounded"] for t in group),
                            prompts=sum(t["tokens"] for t in group),
                            status=Counter(t["status"] for t in group),
                            expanded=sum(t["detail"].get("expanded",False) for t in group),
                            by_task=[sum(t["grounded"] for t in group if t["task"]==i) for i in range(6)])
    save(ROOT/"traces.json",traces)
    save(ROOT/"diagnostic.json",diagnostic)
    print("alias",sum(x["repaired"] for x in diagnostic))
    for mode in ("fixed","focused"):
        print(mode,Counter(x[mode][0] for x in diagnostic),
              "any valid",sum(bool(x[mode][1]["valid"]) for x in diagnostic),
              "collateral",sum(x[mode][1]["collateral"] for x in diagnostic),
              "attempts",sum(x[mode][1]["attempts"] for x in diagnostic))
    print(Counter((t["op"],t["status"]) for t in traces if t["arm"]=="F"))
    save(ROOT/"summary.json",summary)
    for arm, result in summary.items():
        print(arm,result)


if __name__=="__main__":
    main()
