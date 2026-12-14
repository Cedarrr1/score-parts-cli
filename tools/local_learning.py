"""P6-P8 relative-action replay. All policy inputs come from observed candidates."""
from collections import defaultdict, Counter
from random import Random
from statistics import mean
from spacing_analysis import START, ROOT, LayoutEnv, Action, good, load, read, write_json
from spacing_learning import COST


def moves(history):
    seen = {c.layout for c in history}
    return {a: k for a, k in LayoutEnv.neighbors(history[-1].layout).items() if k not in seen}


def paths(history, depth):
    if not depth:
        yield ()
        return
    for a, k in LayoutEnv.neighbors(history[-1]).items():
        if k not in history:
            for rest in paths(history + (k,), depth - 1):
                yield (a,) + rest


def fixed(train, prefix):
    def cost(path):
        hits = renders = 0
        for e, g in train:
            k = prefix[-1]
            for a in path:
                if good(g[k], e["cap"]):
                    break
                k = LayoutEnv.neighbors(k)[a]
                renders += 1
            hits += good(g[k], e["cap"])
        return -hits, renders, path
    return min(paths(prefix, 4 - len(prefix)), key=cost)


def features(state, mode):
    c = state.candidates[-1]
    p = state.candidates[max(0, len(state.candidates) - 2)]
    scale, margin, spacing = c.layout
    x = [1, float(good(c, state.max_pages)), float(c.pages > state.max_pages),
         float(bool(c.findings)), state.remaining / 3, (scale - 65)/5, (margin - 15)/3, spacing/12,
         int(c.last_page_fill * 4)/4]
    if mode in ("continuous", "history", "stop"):
        x.extend([c.last_page_fill, c.side_clearance * 10])
    if mode in ("history", "stop"):
        x.extend([c.last_page_fill - p.last_page_fill, c.side_clearance - p.side_clearance,
                  max(-1, min(1, c.pages - p.pages)), (scale - p.layout[0])/5,
                  (margin - p.layout[1])/3, (spacing - p.layout[2])/12])
    return x


def options(state, mode):
    actions = list(moves(state.candidates)) if state.remaining else []
    if mode == "stop":
        return actions + ["finish", "handoff"]
    return actions


def value(model, a, x):
    return sum(w * v for w, v in zip(model[a], x))


def terminal(history, cap, action, feasible, exhausted):
    if action == "finish":
        return ("delivered", 1) if good(history[-1], cap) else ("rejected", -1)
    if len({c.layout for c in history}) == 27 and not any(good(c, cap) for c in history):
        return "certified", .5
    if exhausted:
        return "budget_stop", 0
    return ("premature", -.3) if feasible else ("unproven", 0)


def episode(e, grid, prefix, cap, mode, model, rng=None):
    env = LayoutEnv(grid.__getitem__)
    state = env.reset(prefix[0], cap)
    for k in prefix[1:]:
        state, *_ = env.step(Action("try", k))
    feasible = any(good(c, cap) for c in grid.values())
    path = []
    while True:
        x = features(state, mode)
        actions = options(state, mode)
        if mode != "stop" and (good(state.candidates[-1], cap) or not actions):
            a = "finish" if good(state.candidates[-1], cap) else "handoff"
        elif mode == "fixed":
            a = model[len(path)]
        elif rng and rng.random() < .35:
            a = rng.choice(actions)
        else:
            a = max(actions, key=lambda act: value(model, act, x))
        done = a in ("finish", "handoff")
        if done:
            status, target = terminal(state.candidates, cap, a, feasible, not state.remaining)
            env.step(Action(a, state.candidates[-1].id))
        else:
            state, *_ = env.step(Action("adjust", a))
            path.append(a)
            target = -COST
            if rng:
                future = options(state, mode)
                if mode != "stop" and good(state.candidates[-1], cap):
                    target += 1
                elif future and mode != "bandit":
                    y = features(state, mode)
                    target += max(value(model, b, y) for b in future)
        if rng and (not done or mode == "stop"):
            error = target - value(model, a, x)
            rate = .025 / sum(v*v for v in x)
            model[a] = [w + rate * error * v for w, v in zip(model[a], x)]
        if done:
            return dict(id=e["id"], path=path, status=status, reward=target - COST * len(path),
                        initial=good(grid[prefix[0]], cap), cap=cap, prefix=prefix)


def fit(train, mode, seed):
    rng = Random(seed)
    model = defaultdict(lambda: [0.] * 17)
    for _ in range(30000):
        e, g = rng.choice(train)
        k = rng.choice(list(g)) if rng.random() < .5 else START
        cap = rng.choice([e["cap"], g[k].pages, max(1, g[k].pages - 1)])
        if mode == "supervised":
            state = LayoutEnv(g.__getitem__).reset(k, cap)
            if good(g[k], cap):
                continue
            x = features(state, mode)
            for a, dest in moves(state.candidates).items():
                error = int(good(g[dest], cap)) - value(model, a, x)
                model[a] = [w + .004 * error * v for w, v in zip(model[a], x)]
        else:
            episode(e, g, (k,), cap, mode, model, rng)
    return model


if __name__ == "__main__":
    natural, diag = load()
    pairs = read(ROOT / "analysis.json")["local_2"]["examples"]
    index = {e["id"]: (e, g) for e, g in diag}
    probes = [(*index[b["id"]], (tuple(p["start"]), tuple(p["probe"])), p["cap"])
              for p in pairs for b in p["branches"]]
    excluded = {e["family"] for e, *_ in probes}
    train = [(e, g) for e, g in diag if e["family"] not in excluded and not e["id"].startswith("prefix-")]
    tests = [(e, g, (START,), e["cap"]) for e, g in natural]
    print(len(train), len(excluded), flush=True)
    plans = {prefix: fixed(train, prefix) for _, _, prefix, _ in tests + probes}
    result = dict(excluded=sorted(excluded), train=[e["family"] for e,g in train], runs={})
    for mode in ("fixed", "supervised", "bandit", "q", "continuous", "history", "stop"):
        runs = []
        for seed in range(1 if mode == "fixed" else 5):
            model = None if mode == "fixed" else fit(train, mode, seed)
            runs.append([episode(e, g, prefix, cap, mode, plans[prefix] if mode == "fixed" else model)
                         for e, g, prefix, cap in tests + probes])
        result["runs"][mode] = runs
        print(mode, [mean(sum(t["status"] == "delivered" for t in r[s]) for r in runs)
                     for s in (slice(52), slice(52,None))],
              mean(sum(len(t["path"]) for t in r[:52]) for r in runs),
              Counter(t["status"] for r in runs for t in r[:52]), flush=True)
    result["certificate_checks"] = Counter(terminal(tuple(g.values()), cap, "handoff", False, True)[0]
                                            for _,g,_,cap in tests)
    print(result["certificate_checks"])
    write_json(ROOT / "local-learning.json", result)
