"""Non-destructive migration check, with G14's original runner and separate code hashes."""
from pathlib import Path
from g14_baseline import ROOT, read, write_json, sha, run

out = ROOT.parent/"g15"
before = read(out/"before.json")
for file, digest in before.items():
    assert sha(Path(file)) == digest, file
plan = read(ROOT/"plan.json")
assert sha(Path("tools/g14_baseline.py")) == plan["runner"]
assert read(ROOT/"freeze.json")["sha"] == sha(ROOT/"plan.json")
for case in plan["cases"]:
    assert sha(ROOT/case["work"]["id"]/"audit.json")==case["audit"]
stored = read(ROOT/"field-schema/traces.json")
actions = {t["context"]["request"]:t["action"] for t in stored if t["context"]}
summary = {}
for arm, reference, hook in [
    ("B",read(ROOT/"baseline.json"),None),
    ("C",stored,lambda ctx:actions[ctx["request"]])]:
    replay=run(plan["cases"],hook)
    assert len(replay)==len(reference)==324
    for row, old in zip(replay,reference):
        # The missing-node diagnostic now comes from the shared graph walker.
        if row["kind"]=="broken":
            assert row["reason"]=="历史依赖缺失或存在循环" and old["reason"]
            row["reason"]=old["reason"]
        assert row=={k:v for k,v in old.items() if k not in ("action","usage")}, row
    summary[arm]=dict(equal=len(replay),passed=sum(r["passed"] for r in replay))
print(summary)
write_json(out/"parity.json",dict(results=summary, policies={
    name:sha(Path("src/score_parts")/(name+".py")) for name in [*plan["policies"],"execution"]}))

