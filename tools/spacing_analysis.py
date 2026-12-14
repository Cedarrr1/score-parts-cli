"""Static ceilings and paired probes on the three-dimensional layout grid."""
from collections import Counter
from itertools import product
from layout_spacing import ROOT, entries, read, write_json
from layout_ceiling import optimum, score
from layout_branches import diagnose, winning_moves
from analyze_layout_holdout import Candidate, LayoutEnv, Action, good

START = (70, 18, 4)


def load():
    pool = []
    for e in entries():
        grid = {}
        for file in sorted((ROOT / e["id"]).glob("*/results.json")):
            for row in read(file):
                key = tuple(row["layout"])
                grid[key] = Candidate(str(key), key, row["pages"], tuple(row["findings"]),
                                      row["hard"], row["fill"], row["side"])
        assert set(grid) == set(product((60, 65, 70), (12, 15, 18), (0, 4, 12))), e["id"]
        pool.append((e, grid))
    natural = [(e, g) for e, g in pool if e["split"] == "natural"]
    diag = [(e, g) for e, g in pool if e["split"] == "diagnostic"]
    assert not {e["family"] for e, _ in diag} & {e["family"] for e, _ in natural}
    return natural, diag


def cases(pool):
    return [(START, {k for k, c in g.items() if good(c, e["cap"])}) for e, g in pool]


def static(natural, diag):
    # Use one complete source per training family.
    train = [(e, g) for e, g in diag if not e["id"].startswith("prefix-")]
    tests = cases(natural)
    output = {}
    for size in (9, 27):
        actions = [k for k in natural[0][1] if k != START and (size == 27 or k[2] == 4)]
        dev = optimum(cases(train), actions, 3)
        ceiling = [optimum(tests, actions, b)["hits"][b] for b in (1, 2, 3)]
        output[str(size)] = dict(dev=dev, frozen=score(dev["order"], tests), posthoc=ceiling,
                                 feasible=sum(bool(valid & set(actions + [START])) for _, valid in tests))
    return output


def choose(history, cap, train, mode, remaining, swap=None):
    current = history[-1].layout
    keys = [c.layout for c in history]
    options = set(LayoutEnv.neighbors(current).values()) - set(keys)
    if not options:
        return None
    weights = Counter()
    for _, grid in train:
        distance = 0
        for i, observed in enumerate(history):
            if mode == "static" and i:
                break
            ref = grid[observed.layout]
            if i == 1 and swap is not None:
                observed = swap
            distance += abs(ref.pages - observed.pages) + len(set(ref.findings) ^ set(observed.findings))
            if mode != "discrete":
                distance += 5 * abs(ref.last_page_fill - observed.last_page_fill)
                distance += 5 * abs(ref.side_clearance - observed.side_clearance)
        for move in winning_moves(grid, tuple(keys), cap, remaining, True):
            weights[move] += (1 + distance) ** -2
    return min(options, key=lambda k: (-weights[k], k))


def fixed_path(initial, probe, cap, train):
    paths = []
    for first in LayoutEnv.neighbors(probe).values():
        if first == initial.layout:
            continue
        for second in LayoutEnv.neighbors(first).values():
            if second not in (probe, initial.layout):
                paths.append((first, second))

    def quality(path):
        total = early = 0
        for _, grid in train:
            ref = grid[initial.layout]
            distance = abs(ref.pages - initial.pages) + len(set(ref.findings) ^ set(initial.findings))
            distance += 5 * (abs(ref.last_page_fill - initial.last_page_fill)
                             + abs(ref.side_clearance - initial.side_clearance))
            weight = (1 + distance) ** -2
            total += weight * any(good(grid[k], cap) for k in path)
            early += weight * good(grid[path[0]], cap)
        return -total, -early, path

    return min(paths, key=quality)


def ablate(pairs, pool, remaining=2):
    indexed = {e["id"]: (e, g) for e, g in pool}
    traces = []
    for pair in pairs:
        left, right = [indexed[b["id"]] for b in pair["branches"]]
        exclude = {left[0]["family"], right[0]["family"]}
        train = [(e, g) for e, g in pool if e["family"] not in exclude and not e["id"].startswith("prefix-")]
        start, probe, cap = pair["start"], pair["probe"], pair["cap"]
        for branch, (entry, grid), (_, other) in zip(pair["branches"], (left, right), (right, left)):
            row = dict(id=entry["id"], excluded=sorted(exclude))
            plan = fixed_path(grid[start], probe, cap, train) if remaining == 2 else None
            for mode in ("static", "discrete", "continuous", "swapped"):
                env = LayoutEnv(grid.__getitem__, limit=remaining + 1)
                env.reset(start, cap)
                state, *_ = env.step(Action("try", probe))
                path = []
                while state.remaining and not good(state.candidates[-1], cap):
                    if mode == "static" and plan:
                        choice = plan[len(path)]
                    else:
                        choice = choose(state.candidates, cap, train, mode, state.remaining,
                                        other[probe] if mode == "swapped" else None)
                    if choice is None:
                        break
                    path.append(choice)
                    state, *_ = env.step(Action("try", choice))
                row[mode] = dict(path=path, correct=bool(path and path[0] in branch["moves"]),
                                 success=good(state.candidates[-1], cap))
            traces.append(row)
    return traces


if __name__ == "__main__":
    natural, diag = load()
    result = static(natural, diag)
    result["changed"] = sum(any((c.pages, c.findings) != (g[s, m, 4].pages, g[s, m, 4].findings)
                                for (s, m, _), c in g.items()) for e, g in natural)
    print(result, flush=True)
    for local in (False, True):
        for remaining in (1, 2):
            name = f"{'local' if local else 'absolute'}_{remaining}"
            report = diagnose(diag, local, remaining)
            result[name] = report
            print(name, report["counts"], report["family_pairs"], flush=True)
    from dataclasses import replace
    locked = [(e, {k[:2]: replace(c, layout=k[:2]) for k, c in g.items() if k[2] == 4})
              for e, g in diag]
    result["locked_2"] = diagnose(locked, True, 2)
    for name, pool, remaining in (("local_2", diag, 2), ("local_1", diag, 1), ("locked_2", locked, 2)):
        traces = ablate(result[name]["examples"], pool, remaining)
        result[name]["ablation"] = traces
        totals = {mode: [sum(t[mode][key] for t in traces) for key in ("correct", "success")]
                  for mode in ("static", "discrete", "continuous", "swapped")}
        result[name]["totals"] = totals
        print(name, len(traces), totals)
    write_json(ROOT / "analysis.json", result)
