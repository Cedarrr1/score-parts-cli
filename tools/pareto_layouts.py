"""Exact per-work frontiers. Higher utility is better on each axis."""
from collections import Counter
from measure_layouts import DEST, ROOT, entries, read, write_json


def vector(r, turns):
    base = (-r["pages"], r["staff_mm"])
    if not turns:
        return base
    return base + (float("inf") if r["pages"] == 1 else r["rest"],)


def frontier(rows, turns=False):
    points = {}
    for r in rows:
        if turns and r["pages"] > 1 and r["rest"] is None:
            continue
        key = vector(r, turns)
        points.setdefault(key, []).append(r)
    best = []
    for key, group in points.items():
        if any(other != key and all(a >= b for a,b in zip(other,key)) for other in points):
            continue
        best.append(max(group, key=lambda r: (r["fill"], r["side"])))
    for point in points:
        assert any(all(a >= b for a,b in zip(vector(r,turns),point)) for r in best)
    return sorted(best, key=lambda r:r["pages"])


if __name__ == "__main__":
    counts = Counter()
    works = {}
    for e in entries():
        if e["split"] != "natural":
            continue
        rows = read(DEST / (e["id"] + ".json"))
        assert len({tuple(r["layout"]) for r in rows}) == 27
        for r in rows:
            counts["total"] += 1
            counts["staff"] += r["staff_mm"] is not None
            counts["mapped"] += r["mapped"]
            counts["multipage"] += r["pages"] > 1
            counts["known"] += r["rest"] is not None
            counts["positive"] += (r["rest"] or 0) > 0
        valid = [r for r in rows if r["hard"] and not r["findings"] and r["staff_mm"]]
        base = frontier(valid)
        verified = frontier(valid, True)
        counts["valid"] += len(valid)
        counts["covered"] += bool(base)
        counts["tradeoff"] += len(base)>1
        counts["front"] += len(base)
        counts["turn_covered"] += bool(verified)
        counts["turn_choice"] += len(verified)>1
        works[e["family"]] = dict(id=e["id"], base=base, verified=verified,
            compact=base[0]["layout"] if base else None, large=base[-1]["layout"] if base else None,
            turn=max(verified,key=lambda r:vector(r,True)[::-1])["layout"] if verified else None)
        if len(base)>1:
            print(e["family"],[(r["pages"],r["staff_mm"]) for r in base])
    print(counts)
    write_json(ROOT / "pareto.json",dict(counts=counts,works=works))
