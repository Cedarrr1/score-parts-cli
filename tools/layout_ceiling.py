"""Frozen development choice and retrospective fixed-order coverage."""
from itertools import permutations
from analyze_layout_holdout import OUT, PARAMS, DATA, read, write_json, fit_example, load_grid, good


def entries():
    names = ("registration", "natural-extension-v3", "diagnostic-extension", "instrumental-extension")
    return [e for name in names for e in read(OUT / f"{name}.json")["entries"]
            if not e["family"].startswith("demos/") and not e["family"].endswith("3.1_old")]


def score(order, cases):
    hits = [0] * 4
    renders = 0
    for initial, valid in cases:
        choices = [initial] + [k for k in order if k != initial][:3]
        first = next((i for i, k in enumerate(choices) if k in valid), 4)
        renders += min(first, 3)
        for i in range(first, 4):
            hits[i] += 1
    return dict(order=order, hits=hits, renders=renders)


def optimum(cases, actions, budget):
    def key(row):
        return (-row["hits"][budget], row["renders"], row["order"])
    # A fourth priority is needed only when the initial layout varies.
    size = budget + int(len({k for k, _ in cases}) > 1)
    return min((score(order, cases) for order in permutations(actions, size)), key=key)


if __name__ == "__main__":
    dev = []
    for task in read(DATA / "tasks.json"):
        if task["split"] == "development":
            layout = task["initial_layout"]
            dev.append(((layout["scale"], layout["margin_mm"]), fit_example(task)[1]))
    selected = optimum(dev, PARAMS, 3)
    natural = []
    for e in entries():
        if e["split"] == "natural":
            grid = load_grid(OUT / e["id"])
            natural.append(((70, 18), {k for k, c in grid.items() if good(c, e["cap"])}))
    actions = [k for k in PARAMS if k != (70, 18)]
    result = dict(development=selected, frozen=score(selected["order"], natural),
                  feasible=sum(bool(valid) for _, valid in natural), n=len(natural))
    result["posthoc"] = []
    for budget in (1, 2, 3):
        best = optimum(natural, actions, budget)
        result["posthoc"].append(dict(budget=budget, order=best["order"], hits=best["hits"][budget]))
    write_json(OUT / "static-ceiling.json", result)
    print(result)
