"""Reuse identical prefixes, since the conditional authorization is the final turn."""
from flash_eval import ROOT, Preferences, guarded, check, save, asdict, json

if __name__ == "__main__":
    total = 0
    for i in range(60):
        trace = json.loads((ROOT/f"m4-{i:03}-retrieve.json").read_text(encoding="utf8"))
        state = Preferences()
        for j,t in enumerate(trace):
            obs = t["reply"]["observation"]
            assert obs["current"] == asdict(state)
            action = guarded(t["reply"]["action"],obs["request"])
            if j < 2:
                assert action == t["reply"]["action"]
            try:
                state = state.propose(action)
            except ValueError:
                pass
            t["actual"] = asdict(state)
            t["correct"] = check(action,t["expected"]) and t["actual"]==t["gold"]
        total += all(t["correct"] for t in trace)
        save(ROOT/f"m4-{i:03}-protected.json", trace)
    print(total)

