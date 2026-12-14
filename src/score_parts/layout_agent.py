"""Bounded layout decisions for one desktop part."""
import json
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .batch import layout_candidate
from .engine import _read_musicxml
from .investigation import _boundary_music, _common_rest, digest
from .quality import render_page_png


def request_action(endpoint, token, context, *, preferences=False, review=False):
    url = urllib.parse.urlparse(endpoint)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}):
        raise ValueError("AI 服务须使用 HTTPS")
    if not token:
        raise ValueError("请配置 AI 试用令牌")
    payload = {"context": json.dumps(context, ensure_ascii=False)}
    if preferences:
        payload["preferences"] = True
    if review:
        payload["review"] = True
    body = json.dumps(payload).encode()
    request = urllib.request.Request(endpoint.rstrip("/") + "/v1/layout-action", data=body,
                                     headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=150) as response:
        return json.load(response)


def _metrics(batch, source, score, part):
    stored = part.get("layout_metrics")
    if stored and stored["pdf_sha256"] == digest(batch / part["file"]):
        return stored
    metrics = {}
    with tempfile.TemporaryDirectory(prefix="layout-baseline-", dir=batch) as temporary:
        root = Path(temporary)
        probe = layout_candidate(root, source, score, part, part.get("scale", 70),
                                 part.get("margin_mm", 12), on_layout=metrics.update)
        for page in range(1, part["pages"] + 1):
            if (probe["pages"] != part["pages"] or
                    render_page_png(root / probe["file"], page) != render_page_png(batch / part["file"], page)):
                raise ValueError("原版 PDF 无法逐页复现，请用当前引擎重新生成该声部")
    metrics["pdf_sha256"] = digest(batch / part["file"])
    return metrics


DECISION_LIMIT = 6


def run_round(batch, source, score, original, current, page, history, decide, *, baseline=None, limit=None,
              minimum_rest_seconds=None):
    if baseline and baseline["pdf_sha256"] != digest(batch / original["file"]):
        raise ValueError("原版 PDF 已变化")
    base = baseline or _metrics(batch, source, score, original)
    metrics = _metrics(batch, source, score, current) if current != original else base
    root = _read_musicxml(source)
    measures = root.find(f"./part[@id='{original['id']}']").findall("measure")
    score_tempo = _score_tempo(root, original["id"], len(measures))
    observations = []
    attempts = {}
    selected = None
    needs_clarification = False
    message = "本轮决策次数已用完"
    calls = []
    started = time.perf_counter()
    minimum = float(minimum_rest_seconds or 0)
    page_break = (_page_break(metrics, measures, page, score_tempo=score_tempo)
                  if 1 <= page < len(metrics["pages"]) else None)
    rest_preview = (_rests(metrics, measures, page, score_tempo=score_tempo)
                    if 1 <= page < len(metrics["pages"]) else None)
    verified_rests = []
    if rest_preview:
        for row in rest_preview["options"]:
            if row.get("rest_seconds"):
                verified_rests.append({"before": row["before"],
                                       "rest_seconds": row["rest_seconds"],
                                       "reason": row.get("reason")})
    verified_rests = verified_rests[-20:]
    for _ in range(limit or DECISION_LIMIT):
        action_started = time.perf_counter()
        action = decide({"feedback": history[-8:], "page": page, "current": metrics,
                         "page_count": original["pages"], "minimum_staff_mm": base["staff_mm"],
                         "minimum_rest_seconds": minimum or None,
                         "current_page_start": page_break["page_start"] if page_break else None,
                         "current_rest_seconds": page_break["rest_seconds"] if page_break else None,
                         "page_tool_hint": (f"要移动第 {page+1} 页起点，rests/render 的 page 参数必须为 {page}；"
                                            f"不要传 page={page+1}"),
                         "verified_rests": verified_rests,
                         "observations": observations})
        action_seconds = round(time.perf_counter() - action_started, 3)
        meta = action.pop("_meta", None) if isinstance(action, dict) else None
        calls.append({"seconds": action_seconds, "meta": meta})
        tool, args = action.get("tool"), action.get("arguments")
        if not isinstance(tool, str) or not isinstance(args, dict):
            observations.append({"tool": "invalid", "result": {"error": "无效的工具请求"}})
            continue
        result = {}
        try:
            if tool in {"finish", "clarify"}:
                needs_clarification = tool == "clarify"
                if needs_clarification:
                    selected = None
                message = str(args.get("message", ""))[:1000]
                break
            if tool == "inspect":
                result = metrics
            elif tool == "rests":
                result = _rests(metrics, measures, args["page"])
            elif tool == "render":
                key = json.dumps(args, sort_keys=True)
                if key in attempts:
                    result = attempts[key]
                elif len(attempts) >= 2:
                    result = {"error": "本轮已用完两次试排"}
                else:
                    try:
                        selected_new = _render(batch, source, score, current, metrics, base, measures, args,
                                               minimum_rest_seconds=minimum)
                        selected = selected_new
                        metrics = selected["layout_metrics"]
                        current = selected
                        result = metrics
                    except (ValueError, RuntimeError, KeyError, IndexError) as error:
                        result = {"error": str(error)}
                    attempts[key] = result
            else:
                raise ValueError("未知排版操作")
        except (ValueError, KeyError, IndexError, TypeError) as error:
            result = {"error": str(error)}
        observations.append({"tool": tool, "arguments": args, "result": result})
    render_count = sum(1 for step in observations if step["tool"] == "render" and "error" not in step["result"])
    return {"candidate": selected, "message": message, "observations": observations, "baseline": base,
            "needs_clarification": needs_clarification,
            "calls": calls, "elapsed_seconds": round(time.perf_counter() - started, 3),
            "render_count": render_count}


def _score_tempo(root, part_id, before_index):
    """Tempo shared by another part of the same score, aligned by measure order."""
    best = None
    best_index = -1
    for part in root.findall("part"):
        if part.get("id") == part_id:
            continue
        for index, measure in enumerate(part.findall("measure")[:before_index]):
            for node in measure.findall(".//sound"):
                if node.get("tempo") and index >= best_index:
                    best, best_index = node.get("tempo"), index
    return best


def _page_break(metrics, measures, page, *, score_tempo=None):
    """Return the start measure and verified rest (seconds) at the current page boundary."""
    if type(page) is not int or not 1 <= page < len(metrics["pages"]):
        raise ValueError(f"页界查询的 page 必须为整数 1–{len(metrics['pages'])-1}")
    start = metrics["pages"][page-1][-1][-1] + 1
    rows = _rests(metrics, measures, page, score_tempo=score_tempo)["options"]
    row = next((item for item in rows if item["before"] == start), None)
    return {"page_start": start, "rest_seconds": row["rest_seconds"] if row else None,
            "rest_reason": row["reason"] if row else None}


def boundary_summary(batch, source, score, part, page):
    """Summarise the current page boundary for the desktop dialog."""
    metrics = _metrics(batch, source, score, part)
    root = _read_musicxml(source)
    measures = root.find(f"./part[@id='{part['id']}']").findall("measure")
    if not 1 <= page < len(metrics["pages"]):
        return {"pages": len(metrics["pages"]), "page": page, "page_start": None, "rest_seconds": None}
    boundary = metrics["pages"][page-1][-1][-1]
    tempo = _score_tempo(root, part["id"], boundary + 1)
    return {"pages": len(metrics["pages"]), **_page_break(metrics, measures, page, score_tempo=tempo)}


def _rests(metrics, measures, page, *, score_tempo=None):
    if type(page) is not int or not 1 <= page < len(metrics["pages"]):
        raise ValueError(f"rests 的 page 必须为整数 1–{len(metrics['pages'])-1}；"
                         f"page=1 指第 1 页与第 2 页之间的页界")
    boundary = metrics["pages"][page-1][-1][-1]
    rows = []
    for left in range(max(1, boundary-8), min(len(measures), boundary+9)):
        info = _boundary_music(measures, left, left+1)
        if info.get("rest_seconds") is None:
            fallback = _common_rest(measures, left, left+1, fallback_tempo=score_tempo(left) if callable(score_tempo) else score_tempo)
            if fallback.get("rest_seconds") is not None or fallback.get("basis", {}).get("staffs"):
                info = fallback
        rows.append({"before": left+1, "after_printed": measures[left-1].get("number"),
                     "before_printed": measures[left].get("number"),
                     "rest_seconds": info["rest_seconds"], "reason": info["timing_reason"]})
    return {"page": page, "current_before": boundary+1, "options": rows}


def _render(batch, source, score, current, metrics, base, measures, args, *, minimum_rest_seconds=None):
    bounds = {"scale": (25, 100), "margin_mm": (6, 30), "spacing_system": (0, 20),
              "page": (1, current["pages"]-1), "break_before": (2, len(measures)),
              "system_before": (2, len(measures))}
    hints = {
        "scale": "scale 必须为整数 25–100（70 为标准，不能用 0–1 的比例）",
        "margin_mm": "margin_mm 必须为整数 6–30（毫米）",
        "spacing_system": "spacing_system 必须为整数 0–20",
        "page": (f"page 指被断开的谱页，必须为整数 1–{current['pages']-1}；"
                 f"要移动第 N 页起点，请用 page=N-1"),
        "break_before": f"break_before 必须为整数源谱小节序号 2–{len(measures)}",
        "system_before": f"system_before 必须为整数源谱小节序号 2–{len(measures)}",
    }
    for key, value in args.items():
        if key not in bounds:
            raise ValueError("未知参数 · " + key + "；可用：scale、margin_mm、spacing_system、page、break_before、system_before")
        if type(value) is not int or not bounds[key][0] <= value <= bounds[key][1]:
            raise ValueError(hints[key])
    layout = dict(current.get("layout") or {})
    starts = [p[0][0] for p in metrics["pages"][1:]]
    systems = {s[0] for p in metrics["pages"] for s in p if s[0] != 1}
    if "break_before" in args:
        try:
            score_tempo = _score_tempo(_read_musicxml(source), current["id"], len(measures))
        except (OSError, ValueError):
            score_tempo = None
        rests = _rests(metrics, measures, args["page"], score_tempo=score_tempo)
        target = args["break_before"]
        if not any(r["before"] == target and (r["rest_seconds"] or 0) > 0 for r in rests["options"]):
            verified = [r for r in rests["options"] if (r["rest_seconds"] or 0) > 0]
            hint = ("；已核实休止点：" +
                    "、".join(f"before={r['before']}（{r['rest_seconds']} s）" for r in verified)
                    if verified else "；该页界前后没有已核实的休止")
            raise ValueError("该页界缺少已核实的共同休止" + hint)
        target_rest = next(r["rest_seconds"] for r in rests["options"] if r["before"] == target)
        minimum = float(minimum_rest_seconds or 0)
        if minimum > 0 and (target_rest or 0) < minimum:
            eligible = [r for r in rests["options"] if (r["rest_seconds"] or 0) >= minimum]
            hint = ("；满足门槛的页界：" +
                    "、".join(f"before={r['before']}（{r['rest_seconds']} s）" for r in eligible)
                    if eligible else "；该页界前后没有满足门槛的休止")
            raise ValueError(f"新页界休止 {target_rest or 0} s 低于门槛 {minimum:g} s" + hint +
                             f"；或保留原版")
        systems.discard(starts[args["page"]-1])
        starts[args["page"]-1] = target
        if starts != sorted(set(starts)):
            raise ValueError("分页顺序无效")
        systems.add(target)
    if "system_before" in args:
        systems.add(args["system_before"])
    if {"system_before", "break_before"} & args.keys():
        layout.update(page_breaks=starts, system_breaks=sorted(systems))
    if "spacing_system" in args:
        layout["spacing_system"] = args["spacing_system"]
    measure_map = {}
    candidate = layout_candidate(batch, source, score, current, args.get("scale", current.get("scale", 70)),
                                 args.get("margin_mm", current.get("margin_mm", 12)),
                                 layout=layout, on_layout=measure_map.update)
    try:
        pages = measure_map["pages"]
        if any(not p for p in pages) or [m for p in pages for s in p for m in s] != list(range(1, len(measures)+1)):
            raise ValueError("试排无法证明全部小节覆盖")
        if len(pages) != len(base["pages"]) or len(pages) != candidate["pages"]:
            raise ValueError("试排改变了要求保留的页数")
        if "break_before" in args and [p[0][0] for p in pages[1:]] != starts:
            raise ValueError("实际分页与指定位置不一致")
        if "system_before" in args and not any(s[0] == args["system_before"] for p in pages for s in p):
            raise ValueError("实际换行与指定位置不一致")
        height = measure_map["staff_mm"]
        if height is None or base["staff_mm"] is None or height < base["staff_mm"] - .03:
            raise ValueError("试排缩小了实际谱表高度或无法测量")
        blocking = {"edge_ink", "measure_visibility", "measure_mapping"}
        inherited_findings = current.get("findings")
        if inherited_findings is None:
            inherited_findings = base.get("findings") or []
        inherited = sum(1 for f in inherited_findings if f.get("code") in blocking)
        current_issues = sum(1 for f in candidate["findings"] if f.get("code") in blocking)
        if current_issues > inherited:
            raise ValueError(f"试排新增了 {current_issues - inherited} 条可见性、映射或裁切疑点"
                             f"（原版已有 {inherited} 条同类人工核对项）")
    except ValueError:
        shutil.rmtree((batch / candidate["file"]).parent)
        raise
    measure_map["pdf_sha256"] = digest(batch / candidate["file"])
    candidate["layout_metrics"] = measure_map
    return candidate
