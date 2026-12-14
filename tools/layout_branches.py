"""Offline feedback diagnostics. Never expose untried layouts to a policy."""
from collections import defaultdict, Counter
from dataclasses import replace
from itertools import combinations
from score_parts.quality import pdfium, _ink_bounds
from analyze_layout_holdout import OUT, read, write_json, load_grid, good, LayoutEnv, Action
from layout_ceiling import entries


def observed_grid(entry):
    folder = OUT / entry["id"]
    grid = load_grid(folder)
    for key, candidate in grid.items():
        path = folder / candidate.id / "c000" / "part.pdf"
        with pdfium.PdfDocument(path) as doc:
            page = doc[len(doc) - 1]
            bounds, (width, height) = _ink_bounds(page, exclude_header=True)
            page.close()
        if bounds:
            grid[key] = replace(candidate, last_page_fill=bounds[3] / height,
                                side_clearance=min(bounds[0], width - bounds[2]) / width)
    return grid


def winning_moves(grid, history, cap, remaining, local):
    current = history[-1]
    choices = LayoutEnv.neighbors(current).values() if local else grid.keys()
    result = set()
    for key in choices:
        if key in history:
            continue
        if good(grid[key], cap) or (remaining > 1 and winning_moves(
                grid, history + (key,), cap, remaining - 1, local)):
            result.add(key)
    return result


def diagnose(pool, local, remaining):
    groups = defaultdict(list)
    for entry, grid in pool:
        for start, initial in grid.items():
            probes = LayoutEnv.neighbors(start).values() if local else grid.keys()
            for probe in probes:
                after = grid[probe]
                if probe == start or not initial.hard_pass or not after.hard_pass:
                    continue
                for cap in range(1, initial.pages + 1):
                    if good(initial, cap) or good(after, cap):
                        continue
                    moves = winning_moves(grid, (start, probe), cap, remaining, local)
                    if moves:
                        groups[start, probe, initial.pages, initial.findings, cap].append(
                            (entry, initial, after, moves))
    found = {}
    counts = Counter()
    for (start, probe, pages, findings, cap), rows in groups.items():
        for left, right in combinations(rows, 2):
            a, x, y, ma = left
            b, u, v, mb = right
            if a["family"] == b["family"]:
                continue
            counts["matched"] += 1
            if ma & mb:
                continue
            counts["disjoint"] += 1
            if None in (x.last_page_fill, u.last_page_fill, y.last_page_fill, v.last_page_fill):
                continue
            def feedback(c):
                if c.pages < pages and "sparse_last_page" in c.findings:
                    return "drop_sparse"
                if (c.pages, c.findings) == (pages, findings):
                    return "flat"
                return "other"
            strict = {feedback(y), feedback(v)} == {"drop_sparse", "flat"}
            close = abs(x.last_page_fill - u.last_page_fill) <= .05
            distinct = (y.pages, y.findings) != (v.pages, v.findings) or abs(y.last_page_fill - v.last_page_fill) >= .10
            if strict:
                counts["strict"] += 1
            if close and distinct:
                counts["geometry"] += 1
            if strict or (close and distinct):
                key = tuple(sorted((a["family"], b["family"])))
                record = dict(start=start, probe=probe, cap=cap, pages=pages, findings=findings,
                              strict=strict, geometry=close and distinct,
                              branches=[dict(id=e["id"], before=c.last_page_fill, after=d.last_page_fill,
                                             pages=d.pages, findings=d.findings, moves=sorted(m))
                                        for e, c, d, m in (left, right)])
                if key not in found or strict:
                    found[key] = record
    return dict(counts=dict(counts), family_pairs=len(found), examples=list(found.values()))


if __name__ == "__main__":
    pool = [(e, observed_grid(e)) for e in entries() if e["split"] == "diagnostic"]
    output = dict(grids=len(pool), families=len({e["family"] for e, _ in pool}))
    for entry, grid in pool:
        env = LayoutEnv(grid.__getitem__)
        env.reset((70, 18), 3)
        env.step(Action("adjust", "scale_down"))
        state, *_ = env.step(Action("adjust", "narrow_margin"))
        assert state.candidates[-1] == grid[65, 15] and state.remaining == 1
    for local in (False, True):
        for remaining in (1, 2):
            name = f"{'local' if local else 'absolute'}_{remaining}"
            output[name] = diagnose(pool, local, remaining)
            print(name, output[name]["counts"], output[name]["family_pairs"])
    write_json(OUT / "feedback-branches.json", output)
