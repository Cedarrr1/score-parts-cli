"""L1 domain tools — read-only: inspect_score, analyze_boundaries, check_layout.

All three are deterministic and write nothing outside session scratch space.
They have no model client and no network calls.  File-system path inputs are
operator-only; an agent must be given handles by a future import tool.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from score_parts import engine, layout_agent, quality

from ..contracts.envelope import Artifact, Evidence, digest_file, digest_json
from ._registry import ToolContext, ToolResult, ToolSpec
from ._shared import load_batch_part, read_measures

INSPECT_SCHEMA = {
    "type": "object",
    "properties": {"file": {"type": "string", "format": "existing_file"}},
    "required": ["file"],
    "additionalProperties": False,
}

BOUNDARIES_SCHEMA = {
    "type": "object",
    "properties": {
        "batch": {"type": "string", "format": "existing_dir"},
        "source": {"type": "string", "format": "existing_file"},
        "part": {"type": "string", "minLength": 1},
        "page": {"type": "integer"},
    },
    "required": ["batch", "source", "part"],
    "additionalProperties": False,
}

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "batch": {"type": "string", "format": "existing_dir"},
        "part": {"type": "string", "minLength": 1},
    },
    "required": ["batch", "part"],
    "additionalProperties": False,
}


def _inspect(ctx: ToolContext, params: dict) -> ToolResult:
    path = Path(params["file"])
    digest = digest_file(path)
    info = engine.inspect_score(path)
    parts = info["parts"]
    result = {
        "file": str(path),
        "sha256": digest,
        "bytes": path.stat().st_size,
        "format": path.suffix.lower().lstrip("."),
        "title": info["title"],
        "part_count": len(parts),
        "parts": parts,
        "measure_counts": {part["id"]: part["measures"] for part in parts},
    }
    evidence = (
        Evidence(source=str(path), locator="file", claim=f"源文件 {path.name}", digest=digest),
        Evidence(
            source=str(path),
            locator="musicxml:part-list",
            claim=f"{len(parts)} 个声部：{', '.join(part['name'] for part in parts)}",
            digest=digest_json(parts),
        ),
        Evidence(
            source=str(path),
            locator="musicxml:work-title",
            claim=f"曲名 {info['title']}",
            digest=digest_json({"title": info["title"]}),
        ),
    )
    warnings = ("源谱没有声部",) if not parts else ()
    return ToolResult(result=result, evidence=evidence, warnings=warnings)


def _read_metrics(ctx: ToolContext, batch_dir: Path, source: Path, score: dict, part: dict) -> tuple[dict, str]:
    """Return layout metrics without writing inside the batch directory."""

    pdf = batch_dir / part["file"]
    stored = part.get("layout_metrics")
    if stored and stored.get("pdf_sha256") == digest_file(pdf):
        return dict(stored), "stored"

    scratch_root = ctx.session_root / "tmp" if ctx.session_root else Path(tempfile.gettempdir())
    scratch_root.mkdir(parents=True, exist_ok=True)
    probe_root = Path(tempfile.mkdtemp(prefix="agentd-metrics-", dir=scratch_root))
    metrics: dict = {}
    try:
        probe = layout_agent.layout_candidate(
            probe_root,
            source,
            score,
            part,
            part.get("scale", 70),
            part.get("margin_mm", 12),
            on_layout=metrics.update,
        )
        if probe["pages"] != part["pages"]:
            raise ValueError(f"重算页数 {probe['pages']} 与批次记录 {part['pages']} 不一致")
        probe_pdf = probe_root / probe["file"]
        for page in range(1, part["pages"] + 1):
            if quality.render_page_png(probe_pdf, page) != quality.render_page_png(pdf, page):
                raise ValueError(f"原版 PDF 第 {page} 页无法逐页复现，请用当前引擎重新生成该声部")
    finally:
        shutil.rmtree(probe_root, ignore_errors=True)
    metrics["pdf_sha256"] = digest_file(pdf)
    return metrics, "recomputed"


def _boundary_entry(metrics: dict, measures: list, page: int, score_tempo: str | None) -> dict:
    starts = metrics["pages"]
    page_start = starts[page][0][0]
    rests = layout_agent._rests(metrics, measures, page, score_tempo=score_tempo)
    current = next((row for row in rests["options"] if row["before"] == page_start), None)
    current_rest = current["rest_seconds"] if current else None
    current_reason = current["reason"] if current else None
    if current_rest is None:
        confidence = "unknown"
    elif current_rest > 0:
        confidence = "verified"
    else:
        confidence = "none"
    candidates = [
        {
            "before": row["before"],
            "rest_seconds": row["rest_seconds"],
            "delta_measures": row["before"] - page_start,
            "reason": row["reason"],
        }
        for row in rests["options"]
        if row["rest_seconds"] is not None and row["rest_seconds"] > 0
    ]
    return {
        "page": page,
        "page_start": page_start,
        "current_rest_seconds": current_rest,
        "current_rest_reason": current_reason,
        "confidence": confidence,
        "candidates": candidates,
    }


def _boundaries(ctx: ToolContext, params: dict) -> ToolResult:
    batch_dir, manifest, score, part = load_batch_part(params["batch"], params["part"])
    source = Path(params["source"])
    expected = score.get("source_sha256")
    if expected and digest_file(source) != expected:
        raise ValueError("源谱摘要与批次记录不一致；请使用该批次导入的原始总谱")
    pdf = batch_dir / part["file"]
    pdf_digest = digest_file(pdf)
    measures = read_measures(source, part["id"])
    if not measures:
        raise ValueError(f"源谱中找不到声部 {part['id']} 的小节")
    root = engine._read_musicxml(source)  # noqa: SLF001 - same package domain helper
    # Use a shared tempo only when it is stable across both boundary measures.
    def tempo(left):
        before = layout_agent._score_tempo(root, part["id"], left - 1)
        after = layout_agent._score_tempo(root, part["id"], left + 1)
        return before if before == after else None
    metrics, metrics_source = _read_metrics(ctx, batch_dir, source, score, part)
    pages = len(metrics["pages"])
    page = params.get("page")
    if page is not None and not (1 <= page < pages):
        raise ValueError(f"page 必须是整数 1–{pages - 1}（page=1 表示第 1 页与第 2 页之间的页界）")
    selected = [page] if page is not None else list(range(1, pages))
    if "pages" in params:
        selected = list(dict.fromkeys(params["pages"]))
        if not selected or any(not 1 <= n < pages for n in selected):
            raise ValueError(f"请选择 1 至 {pages - 1} 页的翻页位置")
    boundaries = [_boundary_entry(metrics, measures, item, tempo) for item in selected]

    evidence: list[Evidence] = [
        Evidence(source=str(pdf), locator="file", claim="被分析的版式 PDF", digest=pdf_digest),
        Evidence(
            source=str(source),
            locator="musicxml:part",
            claim=f"声部 {part['id']} 共 {len(measures)} 小节",
            digest=digest_json({"part": part["id"], "measures": len(measures)}),
        ),
    ]
    for item in boundaries:
        evidence.append(
            Evidence(
                source=str(source),
                locator=f"page:{item['page']};boundary:{item['page_start']}",
                claim=(f"第 {item['page']} 页界：第 {item['page_start']} 小节前共同休止 "
                       f"{item['current_rest_seconds']} 秒（{item['confidence']}）"),
                digest=digest_json({**item, "pdf_sha256": pdf_digest}),
            )
        )

    counts = {"verified": 0, "none": 0, "unknown": 0}
    for item in boundaries:
        counts[item["confidence"]] += 1
    result = {
        "batch": str(batch_dir),
        "source": str(source),
        "source_sha256": expected or digest_file(source),
        "part": {
            "id": part["id"],
            "name": part["name"],
            "file": part["file"],
            "pages": part["pages"],
            "staff_mm": metrics.get("staff_mm"),
        },
        "pdf_sha256": pdf_digest,
        "metrics_source": metrics_source,
        "page_count": pages,
        "boundaries": boundaries,
        "summary": {"boundaries": len(boundaries), **counts},
    }
    warnings = [
        f"第 {item['page']} 页界没有已核实的共同休止" for item in boundaries
        if item["confidence"] != "verified"
    ]
    if "pages" in params:
        # Keep each requested boundary visible within the conductor observation budget.
        rows = []
        for boundary in boundaries:
            page = boundary["page"]
            start = boundary["page_start"]
            limit = metrics["pages"][page + 1][0][0] if page + 1 < pages else len(measures) + 1
            options = sorted(boundary["candidates"], key=lambda c: -c["rest_seconds"])
            best = {}
            for option in options:
                before = option["before"]
                if before == start:
                    continue
                kind = "renderable" if metrics["pages"][page - 1][0][0] < before < limit else "manual"
                if kind not in best:
                    best[kind] = {"before": before, "rest_seconds": option["rest_seconds"],
                                  "direction": "earlier" if before < start else "later"}
            rows.append({"page": page, "page_start": start, "current_rest_seconds": boundary["current_rest_seconds"],
                         **({"current_rest_reason": boundary["current_rest_reason"]} if len(boundaries) == 1 else {}),
                         "confidence": boundary["confidence"], **best})
        result = {"boundaries": rows}
    return ToolResult(
        result=result,
        artifacts=(Artifact.from_path(pdf, role="subject"),),
        evidence=tuple(evidence),
        warnings=tuple(warnings),
    )


def _check(ctx: ToolContext, params: dict) -> ToolResult:
    batch_dir, manifest, score, part = load_batch_part(params["batch"], params["part"])
    pdf = batch_dir / part["file"]
    pdf_digest = digest_file(pdf)
    qc = quality.check_pdf(pdf, score["title"], part["name"], part["expected_measures"])
    findings = list(qc.get("findings", []))
    counts = {"error": 0, "warning": 0, "review": 0, "notice": 0}
    for item in findings:
        counts[item.get("severity", "notice")] = counts.get(item.get("severity", "notice"), 0) + 1

    staff_mm = None
    stored = part.get("layout_metrics")
    if stored and stored.get("pdf_sha256") == pdf_digest:
        staff_mm = stored.get("staff_mm")

    evidence: list[Evidence] = [
        Evidence(source=str(pdf), locator="file", claim="被检查的版式 PDF", digest=pdf_digest),
        Evidence(
            source=str(pdf),
            locator="pdf:pages",
            claim=f"PDF 共 {qc.get('pages')} 页，批次记录 {part['pages']} 页",
            digest=digest_json({"pages": qc.get("pages"), "expected": part["pages"]}),
        ),
    ]
    for item in findings:
        evidence.append(
            Evidence(
                source=str(pdf),
                locator=f"page:{item.get('page')};{item.get('code')}",
                claim=item.get("message", ""),
                digest=digest_json(item),
            )
        )

    result = {
        "batch": str(batch_dir),
        "part": {"id": part["id"], "name": part["name"], "file": part["file"]},
        "pdf": str(pdf),
        "pdf_sha256": pdf_digest,
        "pages": qc.get("pages"),
        "expected_pages": part["pages"],
        "pages_match": qc.get("pages") == part["pages"],
        "paper": qc.get("paper"),
        "last_page_fill": qc.get("last_page_fill"),
        "staff_mm": staff_mm,
        "finding_counts": {key: value for key, value in counts.items() if value},
        "findings": findings,
    }
    warnings: list[str] = []
    if not result["pages_match"]:
        warnings.append("PDF 页数与批次记录不一致")
    if counts.get("error"):
        warnings.append(f"存在 {counts['error']} 条 error 级问题")
    if staff_mm is None:
        warnings.append("当前 PDF 缺少可核验的谱表高度测量值，本次未评价谱表大小")
    return ToolResult(
        result=result,
        artifacts=(Artifact.from_path(pdf, role="subject"),),
        evidence=tuple(evidence),
        warnings=tuple(warnings),
    )


def _review_part(ctx: ToolContext, params: dict) -> ToolResult:
    from ..runtime.workspace import CaseStore

    if ctx.session is None:
        raise ValueError("请先打开批次")
    _, directory, _ = CaseStore(ctx.session).get_batch(params["batch_id"])
    checked = _check(ctx, {"batch": str(directory), "part": params["part"]})
    data = checked.result
    if "page" not in params:
        grouped = {}
        for finding in data["findings"]:
            group = grouped.setdefault(finding["code"], {"message": finding["message"], "pages": []})
            if finding.get("page") is not None:
                group["pages"].append(finding["page"])
        return ToolResult(result={"scope": "whole_part", "staff_mm": data["staff_mm"], "pages_checked": data["pages"],
                                  "findings": grouped, "counts": data["finding_counts"],
                                  "last_page_fill": data["last_page_fill"], "paper": data["paper"],
                                  "pdf_sha256": data["pdf_sha256"]}, artifacts=checked.artifacts,
                          evidence=checked.evidence, warnings=checked.warnings)
    page = params["page"]
    if not 1 <= page <= data["pages"]:
        raise ValueError("页码超出当前分谱范围")
    findings = [f for f in data["findings"] if f.get("page") == page]
    return ToolResult(result={"staff_mm": data["staff_mm"], "page": page, "pages": data["pages"], "part": data["part"]["name"],
                              "findings": findings, "pdf_sha256": data["pdf_sha256"]},
                      artifacts=checked.artifacts, evidence=checked.evidence, warnings=checked.warnings)


def _review_boundary(ctx, params):
    from ..runtime.workspace import CaseStore
    from .write import _source_for

    if ctx.session is None:
        raise ValueError("请先打开批次")
    entry, directory, _ = CaseStore(ctx.session).get_batch(params["batch_id"])
    if ("page" in params) == ("pages" in params):
        raise ValueError("请指定单页 page 或多页 pages")
    selected = params.get("pages", [params.get("page")])
    return _boundaries(ctx, {"batch": str(directory), "source": str(_source_for(ctx, entry)),
                             "part": params["part"], "pages": selected})



SPECS = [
    ToolSpec(name="review_part_layout", version="1.0", kind="read",
             description="检查当前声部全部谱页。返回总页数、按问题分组的页码、末页填充率。",
             input_schema={"type": "object", "properties": {"batch_id": {"type": "string"},
                 "part": {"type": "string"}}, "required": ["batch_id", "part"], "additionalProperties": False},
             handler=_review_part),
    ToolSpec(name="review_turn", version="1.0", kind="read",
             description="从源谱分析指定页末的翻页、小节和候选休止位置，为调整分页提供依据。",
             input_schema={"type": "object", "properties": {"batch_id": {"type": "string"},
                 "part": {"type": "string"}, "page": {"type": "integer", "minimum": 1},
                 "pages": {"type": "array", "items": {"type": "integer", "minimum": 1}}},
                 "required": ["batch_id", "part"], "additionalProperties": False},
             handler=_review_boundary),
    ToolSpec(name="review_part_page", version="1.0", kind="read",
             description="检查已挂载批次分谱的指定页，返回自动检查发现及 PDF 摘要。",
             input_schema={"type": "object", "properties": {
                 "batch_id": {"type": "string"}, "part": {"type": "string"},
                 "page": {"type": "integer", "minimum": 1}},
                 "required": ["batch_id", "part", "page"], "additionalProperties": False},
             handler=_review_part),
    ToolSpec(
        name="inspect_score",
        version="1.0",
        kind="read",
        description="只读解析 MusicXML/MXL：曲名、声部、小节数、源文件摘要；不渲染。",
        input_schema=INSPECT_SCHEMA,
        handler=_inspect,
        operator_only=True,
    ),
    ToolSpec(
        name="analyze_boundaries",
        version="1.0",
        kind="read",
        description="只读分析一批次某声部的页界：当前页起点、共同休止秒数、候选页界与置信度。",
        input_schema=BOUNDARIES_SCHEMA,
        handler=_boundaries,
        operator_only=True,
    ),
    ToolSpec(
        name="check_layout",
        version="1.0",
        kind="read",
        description="只读检查已生成分谱 PDF：A4、页数、边距、末页稀疏、翻页提示；notice 级不下结论。",
        input_schema=CHECK_SCHEMA,
        handler=_check,
        operator_only=True,
    ),
]
