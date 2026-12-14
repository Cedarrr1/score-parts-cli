"""Exploratory tabular learning on diagnostic works, evaluated on natural scores."""
from collections import Counter, defaultdict
from random import Random
from spacing_analysis import START, ROOT, LayoutEnv, Action, good, load, write_json, read

COST = .03


def context(candidate, cap):
    return (min(1, max(-1, candidate.pages - cap)), candidate.findings,
            int(candidate.last_page_fill * 4))


def learn(pool, seed, future):
    rng = Random(seed)
    values = defaultdict(Counter)
    visits = Counter()
    for _ in range(30000):
        e, grid = rng.choice(pool)
        start = rng.choice(list(grid)) if rng.random() < .5 else START
        cap = rng.choice([e["cap"], grid[start].pages, max(1, grid[start].pages - 1)])
        env = LayoutEnv(grid.__getitem__)
        state = env.reset(start, cap)
        available = sorted(set(grid) - {start})
        while state.remaining and not good(state.candidates[-1], cap):
            key = (context(state.candidates[-1], cap), state.remaining)
            estimates = values[key]
            if rng.random() < .45:
                action = rng.choice(available)
            else:
                action = max(available, key=estimates.__getitem__)
            state, *_ = env.step(Action("try", action))
            available.remove(action)
            last = state.candidates[-1]
            target = int(good(last, cap)) - COST
            if future and state.remaining and not good(last, cap):
                following = values[context(last, cap), state.remaining]
                target += max(following[k] for k in available)
            visits[key, action] += 1
            estimates[action] += (target - estimates[action]) / visits[key, action] ** .7
    return values


def supervised(pool):
    counts = defaultdict(Counter)
    for e, grid in pool:
        for initial in grid.values():
            for cap in {e["cap"], initial.pages, max(1, initial.pages - 1)}:
                if not good(initial, cap):
                    counts[context(initial, cap)].update(k for k, c in grid.items() if good(c, cap))
    return counts


def evaluate(test, policy, model):
    traces = []
    for e, grid in test:
        cap = e["cap"]
        env = LayoutEnv(grid.__getitem__)
        state = env.reset(START, cap)
        path = []
        while state.remaining and not good(state.candidates[-1], cap):
            available = sorted(set(grid) - {c.layout for c in state.candidates})
            if policy == "fixed":
                choice = model[len(path)]
            else:
                if policy == "supervised":
                    weights = model[context(state.candidates[0], cap)]
                else:
                    weights = model[context(state.candidates[-1], cap), state.remaining]
                choice = max(available, key=weights.__getitem__)
            state, *_ = env.step(Action("try", choice))
            path.append(choice)
        last = state.candidates[-1]
        decision = Action("finish", last.id) if good(last, cap) else Action("handoff", "unresolved")
        state, reward, *_ = env.step(decision)
        feasible = any(good(c, cap) for c in grid.values())
        traces.append(dict(id=e["id"], path=path, status=state.status, feasible=feasible,
                           reward=reward - COST * len(path)))
    return dict(hits=[sum(t["status"] == "delivered" and len(t["path"]) <= b for t in traces)
                      for b in range(4)], renders=sum(len(t["path"]) for t in traces),
                missed=sum(t["feasible"] and t["status"] != "delivered" for t in traces),
                mean_reward=round(sum(t["reward"] for t in traces) / len(test), 5), traces=traces)


if __name__ == "__main__":
    natural, diag = load()
    train = [(e, g) for e, g in diag if not e["id"].startswith("prefix-")]
    assert len({e["family"] for e, _ in train}) == len(train)
    order = read(ROOT / "analysis.json")["27"]["dev"]["order"]
    runs = {"fixed": evaluate(natural, "fixed", list(map(tuple, order))),
            "supervised": evaluate(natural, "supervised", supervised(train))}
    for method in ("bandit", "q"):
        for seed in range(5):
            model = learn(train, seed, method == "q")
            runs[f"{method}-{seed}"] = evaluate(natural, method, model)
    for name, run in runs.items():
        print(name, run["hits"], run["renders"], run["missed"], run["mean_reward"])
    write_json(ROOT / "learning.json", dict(train_families=len(train), cost=COST, runs=runs))
