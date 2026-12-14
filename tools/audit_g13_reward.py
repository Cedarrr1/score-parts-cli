"""Offline paired action mutations at G13's binding interface, not a model run."""
from collections import Counter
import json

import g13_memory as g
from g13_report import run


def mutate(kind, bindings, observation, index):
    if kind == "combine":
        return {"staff": bindings["pages"], "pages": bindings["staff"]}
    anchor, = [r for r in observation["history"]
               if any(n in observation["request"] for n in r["names"])]
    if kind == "parent":
        parent = anchor["parent"]
        assert index[parent]["parent"] == bindings["pages"]
        return {"pages": parent}
    assert kind == "origin"
    source = anchor["origins"]["staff"]
    assert index[source]["origins"]["staff"] == bindings["staff"]
    return {"staff": source}


def main():
    plan = g.read(g.OUT/"plan.json")
    works = g.read(g.SOURCE/"works.json")
    rows = []
    counts = {}
    for i, case in enumerate(plan["cases"]):
        assert works[i]["id"] == case["work"]
        assert g.digest(g.SOURCE/case["work"]/"audit.json") == case["audit"]
        index, pool = g.fixture(works[i], i, evidence=True)
        for test in case["tests"]:
            kind, text, gold = test
            if kind not in ("combine", "origin", "parent"):
                continue
            obs = g.observe(case, text, "graph")
            good = gold["bindings"]
            bad = mutate(kind, good, obs, index)
            assert bad != good
            for branch, values in (("gold",good), ("mutated",bad)):
                response = dict(observation=obs, model="offline-injection", seconds=0,
                                usage=dict(prompt_tokens=0,completion_tokens=0,total_tokens=0),
                                raw=json.dumps(dict(tool="preferences",arguments={"bindings":values})))
                result = run(case, test, response, index, pool)
                assert result["passed"] == (branch == "gold")
                rows.append(dict(work=case["work"],kind=kind,request=text,branch=branch,
                                 bindings=values,**result))
                summary = counts.setdefault(kind+"-"+branch,Counter())
                summary.update({k:int(result[k]) for k in ("accepted","pdf","passed","written")})
    assert len(rows) == 120
    out = g.OUT.parent/"g13-reward-audit"
    out.mkdir(exist_ok=True)
    g.save(out/"pairs.json",dict(source=g.digest(g.OUT/"plan.json"),counts=counts,rows=rows))
    print(counts)


if __name__ == "__main__":
    main()
