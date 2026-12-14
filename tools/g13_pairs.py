"""Paired G13 analysis. Offline, including an exploratory path check."""
from random import Random
from collections import Counter
from g13_memory import OUT, read, save, observe
from score_parts.task_memory import lineage


def compare(traces, a, b, kinds, key="passed"):
    left = {(t["work"], t["kind"]):t[key] for t in traces if t["arm"]==a and t["kind"] in kinds}
    right = {(t["work"], t["kind"]):t[key] for t in traces if t["arm"]==b and t["kind"] in kinds}
    assert left.keys() == right.keys() and len(left) == 20 * len(kinds)
    diffs = Counter()
    wins = losses = 0
    for k, value in left.items():
        delta = int(value)-int(right[k])
        diffs[k[0]] += delta
        wins += int(delta == 1)
        losses += int(delta == -1)
    rng = Random(13)
    units = list(diffs.values())
    boot = sorted(100*sum(rng.choices(units,k=20))/len(left) for _ in range(10000))
    return dict(n=len(left), wins=wins, losses=losses, ties=len(left)-wins-losses,
                delta_pp=round(100*(wins-losses)/len(left),2), work_bootstrap_95=[boot[249],boot[9749]])


def check_paths(cases, traces):
    outcomes = {}
    for case in cases:
        for kind, text, gold in case["tests"]:
            if kind not in ("parent","origin"):
                continue
            obs = observe(case, text, "graph")
            visible = {r["event"]:r for r in obs["history"]}
            seed, = [k for k,v in visible.items() if any(n in text for n in v["names"])]
            if "父版" in text:
                path = lineage(visible,seed)
                selected = dict(pages=path[text.count("父版")])
            else:
                path = lineage(visible,seed,"staff")
                selected = dict(staff=path[-1])
            assert selected == gold["bindings"]
            trace, = [t for t in traces if t["arm"] == "graph" and t["kind"] == kind
                      and t["work"] == case["work"]]
            answer = read(OUT/(trace["key"]+".json"))["action"]["arguments"]
            model = next(iter(answer.get("bindings",answer).values()))
            expected = next(iter(selected.values()))
            assert model in visible and expected in visible
            outcomes[case["work"]+"-"+kind] = dict(path=path, model=model, selected=expected,
                                                    match=expected==model)
    return outcomes


def main():
    cases = read(OUT/"plan.json")["cases"]
    traces = read(OUT/"traces.json") + read(OUT/"diagnostic-traces.json")
    groups = dict(current=["swap","grant"], history=["combine","parent","origin"])
    groups["deliver"] = groups["current"] + groups["history"]
    groups["all"] = groups["deliver"] + ["ambiguous"]
    results = {}
    for a,b in [("graph","full"),("graph","state"),("state","full"),("full_state","full"),
                ("graph","full_state")]:
        res = {k:compare(traces,a,b,v) for k,v in groups.items()}
        res["pdf"] = compare(traces,a,b,groups["deliver"],key="pdf")
        results[a+"-"+b] = res
        print(a,b,[(k,v["wins"],v["losses"],v["work_bootstrap_95"]) for k,v in res.items()])
    paths = check_paths(cases,traces)
    hidden = {arm:sum(r["pdf"] and not r["passed"] for r in traces if r["arm"]==arm)
              for arm in ("state","graph","full","full_state")}
    usage = {t["key"]:t["total"] for t in traces}
    print("PDF false positives", hidden, "calls",len(usage),"tokens",sum(usage.values()))
    print("wrong path depths",Counter((k.split("-")[-1],v["path"].index(v["model"])
                                    if v["model"] in v["path"] else -1)
                                    for k,v in paths.items() if not v["match"]))
    save(OUT/"pairs.json",dict(comparisons=results, paths=paths, pdf_false_positives=hidden,
                              calls=len(usage), tokens=sum(usage.values())))


if __name__ == "__main__":
    main()

