"""Recheck on-disk artifacts and reconstruct the paired results."""
from collections import Counter

from run_p2_knowledge import codes, read, sha, verified, write_json
from run_p2_knowledge_replication import DEST, tasks


def main():
    rows = read(DEST/"results.json")
    reg = read(DEST/"registration.json")
    inputs = read(DEST/"inputs.json")
    assert sha(DEST/"inputs.json") == reg["inputs_sha256"]
    triples = [[r["task"], r["repeat"], r["arm"]] for r in rows]
    assert sorted(triples) == sorted(reg["cells"]) and len(set(map(tuple, triples))) == 48
    task_map = tasks()
    child_count = 0
    for r in rows:
        name, arm = r["task"], r["arm"]
        dest = DEST/f"{name}-{r['repeat']}-{arm}"
        assert read(dest/"result.json") == r
        history = [{"system": inputs["system"] + ("\n"+inputs["skill"] if arm=="skill" else "")},
                   {"task": inputs["frames"][name]}]
        target_steps = []
        children = []
        for event in r["events"]:
            step = event["step"]
            assert read(dest/f"input-{step}.json") == history
            if "observation" in event:
                history.append({"action": event["action"], "observation": event["observation"]})
            if "child" in event:
                folder = dest/"candidates"/event["child"]
                report = verified(task_map[name], folder, read(folder/"candidate.json")["hashes"])
                assert report == event["validated"]
                children.append(event["child"])
                if report["hard_pass"] and not codes(report):
                    target_steps.append(step)
        assert sorted(children) == sorted(p.name for p in (dest/"candidates").iterdir() if p.name != "c000")
        assert target_steps == r["target_steps"] and len(children) == r["modifications"] <= 2
        assert len(r["events"]) <= 5
        child_count += len(children)
    out = dict(cells=len(rows), verified_children=child_count)
    for arm in ("none", "skill"):
        a = [r for r in rows if r["arm"] == arm]
        for group in ("repair", "geometric_recovery", "page_reduction", "already_satisfied"):
            g = [r for r in a if r["difficulty"] == group or
                 (group == "repair" and r["difficulty"] != "already_satisfied")]
            out[arm+"_"+group] = dict(n=len(g), targets=sum(bool(r["target_steps"]) for r in g),
                modified=sum(bool(r["modifications"]) for r in g),
                target_and_finish=sum(bool(r["target_steps"]) and r["stop"] == "finish" for r in g),
                zero_mod_finish=sum(not r["modifications"] and r["stop"] == "finish" for r in g),
                stops=Counter(r["stop"] for r in g), decisions=sum(len(r["events"]) for r in g),
                tokens=sum(e["usage"]["tokens_in"]+e["usage"]["tokens_out"] for r in g for e in r["events"]))
    paired = Counter()
    per_task = {}
    for name, t in task_map.items():
        if t["difficulty"] == "already_satisfied":
            continue
        c = Counter()
        for rep in range(3):
            pair = {r["arm"]: bool(r["target_steps"]) for r in rows if r["task"] == name and r["repeat"] == rep}
            key = ("both" if pair["none"] else "skill_only") if pair["skill"] else ("none_only" if pair["none"] else "neither")
            c[key] += 1
        per_task[name] = c
        paired.update(c)
    out.update(paired=paired, per_task=per_task)
    write_json(DEST/"summary.json", out)
    print(out)


if __name__ == "__main__":
    main()
