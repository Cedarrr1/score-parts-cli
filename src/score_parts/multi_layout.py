"""Render and measure desktop candidates inside a session-owned workspace."""
from itertools import product
from .batch import layout_candidate
from .engine import _read_musicxml
from .investigation import digest
from .layout_agent import _page_break, _score_tempo, _boundary_music, _common_rest


def best_pages(pages, rests, *, minimum=0, target=2, focus=0, stable=False, k=3, extra=0):
    """Keep k best additive paths per (page count, consumed systems)."""
    systems = [s for page in pages for s in page]
    count, total = len(pages), len(systems)
    capacity = max(map(len, pages)) + extra
    previous = [p[0][0] for p in pages[1:]]
    if not 0 <= focus < count or k < 1:
        raise ValueError("请指定有效的翻页页码和候选数量")
    states = {0: [((0, 0, 0, 0), [])]}
    for page in range(count):
        following = {}
        for start, paths in states.items():
            before = systems[start][0]
            changed = bool(page and before != previous[page-1])
            if focus and changed and page != focus:
                continue
            rest = rests.get(before) if start else target
            if minimum and start and (rest is None or rest < minimum):
                continue
            for end in range(start + 1, min(total, start + capacity) + 1):
                left = count - page - 1
                if not left <= total - end <= left * capacity:
                    continue
                imbalance = (count * (end - start) - total) ** 2
                tail = (int(changed), imbalance) if stable else (imbalance, int(changed))
                delta = (int(rest is None), max(0, target - (rest or 0)) ** 2, *tail)
                bucket = following.setdefault(end, [])
                for cost, breaks in paths:
                    score = tuple(a+b for a,b in zip(cost, delta))
                    bucket.append((score, breaks + ([before] if start else [])))
                bucket.sort()
                del bucket[k:]
        states = following
    return [path for _, path in states.get(total, [])]


def paginate(pages, rests):
    return best_pages(pages, rests, k=1)[0]


def local_reflow(pages, focus, measures, rests, minimum=0, target=2, k=3):
    """Repartition up to two systems on either side of a locked turn."""
    if not 0 < focus < len(pages):
        raise ValueError("请指定需要调整的页界")
    left, right = pages[focus-1][-2:], pages[focus][:2]
    lines = left+right
    original = [s[0] for s in lines]+[lines[-1][-1]+1]
    weights = [0]
    for measure in measures:
        weights.append(weights[-1]+1+len(measure.findall("note")))
    mean = (weights[original[-1]-1]-weights[original[0]-1])/len(lines)
    states = {original[0]: [((0,0,0,0),[])]}
    for i, old in enumerate(original[1:],1):
        following = {}
        turn = i==len(left)
        ends = [old] if i==len(lines) else range(old-2,old+3)
        for end in ends:
            if not original[0]<end<=original[-1] or (turn and end==old):
                continue
            rest = rests.get(end) if turn else target
            if minimum and (rest is None or rest<minimum):
                continue
            bucket=[]
            for start,paths in states.items():
                if end<=start:
                    continue
                load=weights[end-1]-weights[start-1]
                delta=(int(rest is None),max(0,target-(rest or 0))**2,(load-mean)**2,abs(end-old))
                for score,path in paths:
                    bucket.append((tuple(a+b for a,b in zip(score,delta)),path+[end]))
            if bucket:
                following[end]=sorted(bucket)[:k]
        states=following
    starts=[s[0] for page in pages for s in page]
    for _,path in states.get(original[-1],[]):
        changes=dict(zip(original[1:-1],path[:-1]))
        yield dict(page_breaks=[changes.get(p[0][0],p[0][0]) for p in pages[1:]],
                   system_breaks=[changes.get(s,s) for s in starts[1:]])


def generate(directory, source, score, original, progress, cancelled, *, layouts=None, audit=None, refine=None):
    root = _read_musicxml(source)
    measures = root.find(f"./part[@id='{original['id']}']").findall("measure")
    rows, failures = [], []
    rests = {}
    layout = dict(original.get("layout") or {})
    if original.get("dp_layout") == layout:
        layout = dict(original["dp_base"])
    if layouts is None:
        layouts = product((60,65,70),(12,15,18),(0,4,12))
    jobs = [(s,m,d,None) for s,m,d in layouts]
    if refine:
        pages = original["layout_metrics"]["pages"]
        systems = [s[0] for page in pages for s in page]
        refine = dict(refine)
        reflow = refine.pop("reflow_only",False)
        boundaries = set(systems[1:])
        if reflow:
            first=pages[refine["focus"]][0][0]
            boundaries.update(x for x in range(first-2,first+3) if 1<x<=len(measures))
        for right in sorted(boundaries):
            info = _boundary_music(measures, right-1, right)
            if info.get("rest_seconds") is None:
                info = _common_rest(measures, right-1, right,
                                    fallback_tempo=_score_tempo(root, original["id"], right))
            rests[right] = info.get("rest_seconds")
        stage = refine.pop("stage", 2)
        paths = best_pages(pages, rests, **refine)
        jobs = [(original["scale"], original["margin_mm"], original["layout"]["spacing_system"],
                 dict(page_breaks=path, system_breaks=systems[1:])) for path in paths
                if path != [p[0][0] for p in pages[1:]]]
        focus = refine.get("focus")
        if focus and stage and not jobs:
            scale, margin = original["scale"], original["margin_mm"]
            spacing = original["layout"]["spacing_system"]
            old = [p[0][0] for p in pages[1:]]
            for path in best_pages(pages, rests, extra=1, **refine):
                if path != old:
                    plan = dict(page_breaks=path,system_breaks=systems[1:])
                    jobs.append((scale,margin,spacing,plan))
                    if stage>=2 and spacing>0 and (len(pages)==2 or stage>=3):
                        jobs.append((scale,margin,0,plan))
            if stage>=3:
                before = old[focus-1]
                j = systems.index(before)
                for move in (-1,1):
                    new = before+move
                    if systems[j-1] < new < (systems+[len(measures)+1])[j+1]:
                        plan = dict(page_breaks=[new if x==before else x for x in old],
                                    system_breaks=[new if x==before else x for x in systems[1:]])
                        jobs.append((scale,margin,spacing,plan))
        if reflow:
            plans=local_reflow(pages,focus,measures,rests,refine["minimum"],refine["target"])
            jobs=[(original["scale"],original["margin_mm"],original["layout"]["spacing_system"],p)
                  for p in plans]
        if not jobs:
            return [], ["当前谱行、锁定页界和休止要求下没有其他可核实的路径"]
    backups = {}
    for index, (scale, margin, spacing, plan) in enumerate(jobs):
        if cancelled():
            break
        metrics = {}
        record = dict(params=(scale, margin, spacing), plan=plan, accepted=False)
        options = dict(layout, spacing_system=spacing)
        if plan:
            options.update(plan)
        try:
            part = layout_candidate(directory, source, score, original, scale, margin,
                                    layout=options, on_layout=metrics.update)
            pages = metrics["pages"]
            record.update(pages=pages, staff_mm=metrics["staff_mm"], findings=part["findings"],
                          file=part["file"], fill=part.get("last_page_fill"))
            ids = [i for page in pages for system in page for i in system]
            if (not all(pages) or len(pages) != part["pages"]
                    or ids != list(range(1, len(measures) + 1)) or not metrics["staff_mm"]):
                raise ValueError("小节覆盖或谱表高度无法核验")
            systems = [s[0] for page in pages for s in page]
            starts = [page[0][0] for page in pages[1:]]
            if plan:
                if starts != plan["page_breaks"] or systems[1:] != plan["system_breaks"]:
                    raise ValueError("实际排版与规划的分页或换行不一致")
                part.update(dp_layout=options, dp_base=layout)
            elif starts and not layout.get("page_breaks"):
                for right in systems[1:]:
                    if right in rests:
                        continue
                    info = _boundary_music(measures, right-1, right)
                    if info.get("rest_seconds") is None:
                        info = _common_rest(measures, right-1, right,
                                            fallback_tempo=_score_tempo(root, original["id"], right))
                    rests[right] = info.get("rest_seconds")
                proposed, *others = best_pages(pages, rests)
                backups[scale, margin, spacing] = [
                    dict(page_breaks=b, system_breaks=systems[1:]) for b in others if b != starts]
                if proposed != starts:
                    jobs.append((scale, margin, spacing, dict(page_breaks=proposed, system_breaks=systems[1:])))
            issues = [f["code"] for f in part["findings"] if f["code"] != "page_turn_review"]
            if issues:
                raise ValueError("、".join(issues))
            turns = [_page_break(metrics, measures, i,
                                 score_tempo=_score_tempo(root, original["id"], pages[i][0][0]))
                     for i in range(1, len(pages))]
            durations = [t["rest_seconds"] for t in turns]
            if refine and refine["minimum"] and any(
                    t is None or t < refine["minimum"] for t in durations):
                raise ValueError("复验休止未达到最低要求")
            metrics.update(pdf_sha256=digest(directory / part["file"]), turns=turns)
            part["layout_metrics"] = metrics
            rows.append(dict(part=part, pages=len(pages), staff_mm=metrics["staff_mm"],
                             rest=min(durations) if durations and None not in durations else None))
            record.update(accepted=True, turns=turns)
        except ValueError as error:
            failures.append(str(error))
            record["error"] = str(error)
            key = scale, margin, spacing
            if backups.get(key) and (plan or proposed == starts):
                jobs.append((*key, backups[key].pop(0)))
        if audit is not None:
            audit.append(record)
        progress(index + 1)
    return rows, failures

