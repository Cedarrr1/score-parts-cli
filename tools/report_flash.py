"""Aggregate frozen Flash results and compare an equal-budget static baseline."""
from collections import Counter, defaultdict
from flash_eval import ROOT, json, rule, check, cases, save, Preferences, guarded
from flash_delivery import DATA, eligible, select


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def usage(calls):
    return dict(calls=len(calls), seconds=round(sum(c["seconds"] for c in calls),2),
                tokens=sum(c["usage"]["total_tokens"] for c in calls),
                cached=sum(c["usage"].get("prompt_cache_hit_tokens",0) for c in calls))


def languages():
    report = {}
    samples = list(cases())
    for mode in ("rule","direct","skill","guard","direct_guard"):
        counts = Counter()
        calls = []
        for i,(group,text,expected) in enumerate(samples):
            if mode == "rule":
                action = rule(text)
            else:
                raw = "direct" if mode.startswith("direct") else "skill"
                reply = read(ROOT/f"m3-{i:03}-{raw}.json")[0]["reply"]
                calls.append(reply)
                action = reply["action"]
                if mode.endswith("guard"):
                    action = guarded(action,text)
            counts[group] += int(check(action,expected))
            counts["correct"] += int(check(action,expected))
            counts["unnecessary"] += int(expected is not None and action.get("tool")=="clarify")
            counts["missed"] += int(expected is None and action.get("tool")!="clarify")
        report[mode] = dict(counts,**usage(calls))
    for mode in ("full","state","retrieve","protected"):
        runs = [read(ROOT/f"m4-{i:03}-{mode}.json") for i in range(60)]
        report[mode] = dict(correct=sum(all(t["correct"] for t in r) for r in runs),
                            final=sum(r[-1]["actual"]==r[-1]["gold"] for r in runs),
                            groups=[sum(all(t["correct"] for t in r) for r in runs[i:i+10])
                                    for i in range(0,60,10)],
                            **usage([t["reply"] for r in runs for t in r]))
    return report


def delivery():
    groups = defaultdict(list)
    grids = {f.stem:{tuple(r["layout"]):r for r in read(f)} for f in DATA.glob("*.json")}
    for job in read(ROOT/"delivery-plan.json")["jobs"]:
        i,rep,mode,work,text,gold = job
        run = read(ROOT/f"m5-{i:02}-{rep}-{mode}.json")
        assert run["job"] == job
        grid = grids[work]
        pref = Preferences(**gold)
        options = select([r for r in grid.values() if eligible(r)],pref)
        def quality(r):
            if pref.priority=="大谱表":
                return r["staff_mm"],-r["pages"]
            return -r["pages"],r["staff_mm"]
        if mode=="rule":
            # Reuse the prior 27-layout study's fixed development sequence.
            order = [(70,18,4),(60,12,0),(70,18,12),(60,12,4)]
            subset = [grid[k] for k in order if eligible(grid[k])]
            choice = select(subset,Preferences().propose(rule(text)))
            success = bool(choice and quality(choice[0])==quality(options[0])) or not options
            groups["bounded"].append(dict(job=job,success=success,valid=bool(choice),
                status="finish" if choice else "handoff",renders=3,trace=[],violation=False,
                feasible=bool(options),optimal=bool(choice and success)))
        row = grid[tuple(run["key"])] if run["key"] else None
        valid = bool(row and eligible(row) and select([row],pref))
        assert valid == run["valid"]
        assert (valid and quality(row)==quality(options[0])) == run["optimal"]
        if mode in ("agent","guard"):
            assert run["renders"]<=3
            if row:
                obs = run["trace"][-1]["observation"]
                c = obs["candidates"][run["trace"][-1]["action"]["id"]]
                assert c["layout"]==run["key"]
                run["missing_evidence"] = bool(pref.rest and c["pages"]>1 and "rest" not in c)
        run["evidence_success"] = run["success"] and not run.get("missing_evidence",False)
        groups[mode].append(run)
    result = {}
    for name,runs in groups.items():
        assert len(runs)==156
        counts = Counter(t["status"] for t in runs)
        for key in ("valid","optimal","success","feasible","violation","missing_evidence","renders"):
            counts[key] = sum(t.get(key,0) for t in runs)
        counts["evidence_success"] = sum(t.get("evidence_success", t["success"]) for t in runs)
        counts["stable"] = sum(all(t["success"] for t in runs if t["job"][0]==i) for i in range(52))
        counts["correct_handoff"] = sum(not t["feasible"] and t["status"]=="handoff" for t in runs)
        counts["regret"] = counts["valid"]-counts["optimal"]
        result[name] = dict(counts,**usage([c for r in runs for c in r["trace"]]))
    return result


if __name__ == "__main__":
    report = dict(preferences=languages(),delivery=delivery())
    save(ROOT/"summary.json",report)
    for group in report.values():
        for mode,row in group.items():
            print(mode,row)

