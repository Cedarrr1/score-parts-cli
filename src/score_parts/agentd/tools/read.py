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
    tempo = layout_agent._score_tempo(root, part["id"], len(measures))
    metrics, metrics_source = _read_metrics(ctx, batch_dir, source, score, part)
    pages = len(metrics["pages"])
    page = params.get("page")
    if page is not None and not (1 <= page < pages):
        raise ValueError(f"page 必须是整数 1–{pages - 1}（page=1 表示第 1 页与第 2 页之间的页界）")
    selected = [page] if page is not None else list(range(1, pages))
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
        warnings.append("staff_mm 未固化；如需谱表高度，请运行 analyze_boundaries")
    return ToolResult(
        result=result,
        artifacts=(Artifact.from_path(pdf, role="subject"),),
        evidence=tuple(evidence),
        warnings=tuple(warnings),
    )


SPECS = [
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
