"""Recompute trace outcomes against the calibrated grids."""
from statistics import mean
from spacing_analysis import START, ROOT, good, load, read
from spacing_learning import COST

natural, diag = load()
data = read(ROOT / "learning.json")
for name, run in data["runs"].items():
    assert len(run["traces"]) == len(natural)
    for t, (entry, grid) in zip(run["traces"], natural):
        assert entry["id"] == t["id"]
        path = [START] + list(map(tuple, t["path"]))
        assert len(path) == len(set(path)) <= 4
        assert all(not good(grid[k], entry["cap"]) for k in path[:-1])
        delivered = good(grid[path[-1]], entry["cap"])
        assert t["status"] == ("delivered" if delivered else "budget_stop")
        assert delivered or len(path) == 4
        assert t["reward"] == int(delivered) - COST * (len(path) - 1)
for prefix in ("fixed", "supervised", "bandit", "q"):
    runs = [run for name, run in data["runs"].items() if name.startswith(prefix)]
    print(prefix, [mean(r["hits"][i] for r in runs) for i in (1, 2, 3)],
          mean(r["renders"] for r in runs), mean(r["mean_reward"] for r in runs))
print("checked", len(data["runs"]) * len(natural))

