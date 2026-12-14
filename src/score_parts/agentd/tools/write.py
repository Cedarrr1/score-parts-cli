"""W2/W3 write tools: import, extract, first layout, candidate, discard, revert.

Every handler follows the same shape: capture a rollback transaction first,
perform the deterministic kernel call, persist manifest/registry, then return
artifacts + evidence + undo token.  No handler accepts an arbitrary output
path; the agent-facing parameters are handles only.  ``import_score`` is the
one operator-only exception because the source score must come from disk.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from score_parts import batch as batch_module
from score_parts import layout_agent
from score_parts.quality import render_page_png
from score_parts.investigation import investigate

from ..contracts.envelope import (
    Artifact,
    ContractError,
    Evidence,
    UndoRef,
    digest_json,
    digest_file,
    utc_now,
)
from ..runtime.workspace import CaseStore, WorkspaceError
from ._registry import ToolContext, ToolResult, ToolSpec
from ._shared import BatchLookupError, load_batch_part, read_measures


class WriteError(RuntimeError):
    """A write tool rejected the request before touching the workspace."""


def _store(ctx: ToolContext) -> CaseStore:
    if ctx.session is None:
        raise WriteError("写工具必须在持久会话中调用")
    return CaseStore(ctx.session)


def _json(value: Any) -> str:
    return digest_json(value)


def _artifact(path: Path) -> Artifact:
    return Artifact.from_path(path)


def _source_for(ctx: ToolContext, batch_entry: dict[str, Any]) -> Path:
    """Resolve a batch's source score.

    Batches created inside a session use their imported score handle; batches
    attached from the desktop store the absolute source path instead.
    """

    external = (batch_entry or {}).get("source")
    if external:
        return Path(str(external))
    store = _store(ctx)
    if not batch_entry.get("score_id"):
        raise WriteError("此批次尚未关联原始总谱，请在工作台选择生成该分谱的 MusicXML 或 MXL 文件。")
    _entry, source = store.get_import(str(batch_entry["score_id"]))
    return source


def _one_score(manifest: dict[str, Any]) -> dict[str, Any]:
    scores = manifest.get("scores", [])
    if len(scores) != 1:
        raise WriteError("该批次包含多份或零份总谱；W2 写工具只支持单总谱批次")
    return scores[0]


# ---------------------------------------------------------------------------
# import_score
# ---------------------------------------------------------------------------

def _import_score(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    source = Path(params["source"])
    score_hint = params.get("score_id")
    raw = source.read_bytes()
    from ..contracts.envelope import sha256_hex

    sha = sha256_hex(raw)
    score_id = str(score_hint) if score_hint else f"score-{sha[:12]}"
    suffix = source.suffix.lower() or ".musicxml"
    destination = store.sources_dir / f"{score_id}{suffix}"
    case_exists = store.case_file.exists()
    transaction = store.transaction(
        "import_score",
        modify=[store.case_file] if case_exists else [],
        create=[] if case_exists else [store.case_file],
    )
    transaction.add_created(destination)
    entry = store.import_score(source, score_id=score_hint)
    undo = transaction.finish()
    title = entry["title"]
    evidence = [
        Evidence(
            source=str(destination),
            locator="sha256",
            claim=f"源谱《{title}》已复制进会话（{entry['bytes']} 字节，{len(entry['parts'])} 个声部）",
            digest=entry["sha256"],
        ),
        Evidence(
            source=str(store.case_file),
            locator=f"case.imports[{entry['score_id']}]",
            claim=f"会话登记 score_id={entry['score_id']}",
            digest=digest_file(store.case_file),
        ),
    ]
    return ToolResult(
        result={
            "score_id": entry["score_id"],
            "file": entry["file"],
            "title": title,
            "part_count": len(entry["parts"]),
            "parts": entry["parts"],
            "sha256": entry["sha256"],
            "bytes": entry["bytes"],
        },
        artifacts=(_artifact(destination),),
        evidence=tuple(evidence),
        undo=undo,
    )


# ---------------------------------------------------------------------------
# extract_parts
# ---------------------------------------------------------------------------

def _extract_parts(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    score_id = str(params["score_id"])
    _entry, source = store.get_import(score_id)
    case_exists = store.case_file.exists()
    transaction = store.transaction(
        "extract_parts",
        modify=[store.case_file] if case_exists else [],
        create=[] if case_exists else [store.case_file],
    )
    record = store.create_parts(
        score_id,
        scale=int(params.get("scale", 70)),
        selected=list(params.get("parts") or []),
    )
    _entry, batch_dir, manifest = store.get_batch(record["batch_id"])
    manifest_path = batch_dir / "manifest.json"
    score = _one_score(manifest)
    transaction.add_created(batch_dir)
    undo = transaction.finish()
    part_rows = []
    evidence: list[Evidence] = [
        Evidence(
            source=str(source),
            locator="sha256",
            claim="分谱批次来自该会话内总谱",
            digest=digest_file(source),
        ),
        Evidence(
            source=str(manifest_path),
            locator="manifest:scores[0].outputs",
            claim=f"导出 {len(score.get('outputs', []))} 个声部",
            digest=digest_file(manifest_path),
        ),
    ]
    for output in score.get("outputs", []):
        pdf = batch_dir / output["file"]
        attempts = output.get("layout_attempts", [])
        part_rows.append(
            {
                "id": output.get("id"),
                "name": output.get("name"),
                "pages": output.get("pages"),
                "pdf_sha256": digest_file(pdf),
                "pdf": output.get("file"),
                "scale": output.get("scale"),
                "layout_attempts": len(attempts),
            }
        )
        evidence.append(
            Evidence(
                source=str(pdf),
                locator=f"part:{output.get('id')}:pdf",
                claim=f"{output.get('name')}：{output.get('pages')} 页，规则试排 {len(attempts)} 次",
                digest=digest_file(pdf),
            )
        )
    return ToolResult(
        result={
            "batch_id": record["batch_id"],
            "score_id": score_id,
            "dir": record["dir"],
            "title": score.get("title"),
            "parts": part_rows,
            "manifest_sha256": digest_file(manifest_path),
        },
        artifacts=(_artifact(manifest_path),),
        evidence=tuple(evidence),
        undo=undo,
    )


# ---------------------------------------------------------------------------
# first_layout
# ---------------------------------------------------------------------------

def _first_layout(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    source = _source_for(ctx, batch_entry)
    score = _one_score(manifest)
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    transaction = store.transaction("first_layout", modify=[manifest_path, report_path])
    rows = []
    changed = False
    for index, output in enumerate(score.get("outputs", [])):
        if output.get("layout_attempts") is not None:
            rows.append(
                {
                    "id": output.get("id"),
                    "changed": False,
                    "reason": "已有规则首排记录",
                    "attempts": len(output.get("layout_attempts", [])),
                }
            )
            continue
        candidate = batch_module._first_layout(batch_dir, source, score, output)
        changed_here = candidate.get("file") != output.get("file")
        if changed_here:
            score["outputs"][index] = candidate
            changed = True
            transaction.add_created(batch_dir / str(candidate["file"]))
        rows.append(
            {
                "id": output.get("id"),
                "changed": changed_here,
                "reason": candidate.get("layout_reason"),
                "attempts": len(candidate.get("layout_attempts", [])),
                "previous_pages": output.get("pages"),
                "pages": candidate.get("pages"),
            }
        )
    undo = None
    if changed:
        batch_module.save_manifest(batch_dir, manifest)
        undo = transaction.finish()
    else:
        # Nothing changed: drop the transaction's backups so no dangling record.
        if transaction.token and (ctx.session.backup_dir / transaction.token).exists():
            shutil.rmtree(ctx.session.backup_dir / transaction.token, ignore_errors=True)
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "changed": changed,
            "parts": rows,
            "manifest_sha256": digest_file(manifest_path),
        },
        artifacts=(_artifact(manifest_path),),
        evidence=(
            Evidence(
                source=str(manifest_path),
                locator="manifest:outputs",
                claim=("规则首排改变了至少一个声部" if changed else "规则首排未改变任何声部"),
                digest=digest_file(manifest_path),
            ),
            Evidence(
                source=str(batch_dir),
                locator="layout_attempts",
                claim=f"检查 {len(rows)} 个声部",
                digest=_json(rows),
            ),
        ),
        undo=undo,
    )


# ---------------------------------------------------------------------------
# render_candidate
# ---------------------------------------------------------------------------

def _render_candidate(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    score = _one_score(manifest)
    try:
        _batch, _manifest, score, output = load_batch_part(batch_dir, str(params["part"]))
    except BatchLookupError as error:
        raise WriteError(str(error)) from error
    source = _source_for(ctx, batch_entry)
    measures = read_measures(source, str(output["id"]))
    page = int(params["page"])
    break_before = int(params["break_before"])
    if not 1 <= page <= int(output["pages"]) - 1:
        raise WriteError(f"page 必须为 1–{int(output['pages']) - 1}（指被断开的页）")
    metrics = layout_agent._metrics(batch_dir, source, score, output)
    page_starts = [entry[0][0] for entry in metrics["pages"]]
    targets = {page: break_before}
    for item in params.get("additional_turns", []):
        other = item["page"]
        if other in targets or not 1 <= other < len(page_starts):
            raise WriteError(f"重复或无效的页界 {other}")
        targets[other] = item["break_before"]
    starts = page_starts[1:]
    systems = {system[0] for sheet in metrics["pages"] for system in sheet if system[0] != 1}
    for boundary, target in targets.items():
        current = page_starts[boundary]
        limit = page_starts[boundary + 1] if boundary + 1 < len(page_starts) else len(measures) + 1
        if target <= page_starts[boundary - 1]:
            raise WriteError(f"第 {boundary} 页目标小节必须大于当前页起点")
        if target >= limit:
            raise WriteError(f"第 {boundary} 页目标小节必须小于下一页起点")
        if target == current:
            raise WriteError(f"第 {boundary} 页目标小节已经是该页的起点")
        systems = {system for system in systems if not current < system <= target}
        starts[boundary - 1] = target
    if starts != sorted(set(starts)):
        raise WriteError("多个目标页界交叉，请调整目标")
    systems.update(starts)
    current_start = page_starts[page]
    layout = {"page_breaks": starts, "system_breaks": sorted(systems)}
    spacing = params.get("spacing_system")
    if spacing is not None:
        layout["spacing_system"] = int(spacing)
    scale = int(params.get("scale", output.get("scale", 70)))
    margin = int(params.get("margin_mm", output.get("margin_mm", 12)))
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    probe: dict[str, Any] = {}
    try:
        candidate = batch_module.layout_candidate(
            batch_dir, source, score, output, scale, margin, layout=layout, on_layout=probe.update
        )
    except (ValueError, OSError, RuntimeError) as error:
        raise WriteError(f"候选未通过交付检查: {error}") from error
    candidate_dir = (batch_dir / Path(candidate["file"])).parent
    try:
        pages = probe.get("pages", [])
        coverage = [m for sheet in pages for system in sheet for m in system]
        if coverage != list(range(1, len(measures) + 1)):
            raise WriteError("候选无法核实全部小节的顺序与覆盖")
        if (len(pages) != candidate["pages"] or len(pages) != len(page_starts)
                or [sheet[0][0] for sheet in pages if sheet] != [page_starts[0], *starts]):
            actual = [sheet[0][0] for sheet in pages if sheet]
            differences = [f"第 {n+1} 页预期 {wanted}，实际 {actual[n] if n < len(actual) else '缺页'}"
                           for n, wanted in enumerate([page_starts[0], *starts])
                           if n >= len(actual) or actual[n] != wanted]
            raise WriteError("实际分页与目标不符：" + "；".join(differences) + f"（共 {len(pages)} 页）")
        def locate(sheets):
            return next({"page": i, "system": j} for i, sheet in enumerate(sheets, 1)
                        for j, system in enumerate(sheet, 1) if break_before in system)

        changed_pages = [i for i in range(1, len(pages) + 1)
                         if render_page_png(batch_dir / output["file"], i)
                         != render_page_png(batch_dir / candidate["file"], i)]
        impact = {"measure": break_before, "printed": measures[break_before-1].get("number"),
                  "original": locate(metrics["pages"]), "candidate": locate(pages),
                  "previous_start": current_start, "changed_pages": changed_pages}
        for version, part in (("original", output), ("candidate", candidate)):
            position = impact[version]
            issue = {"code": "page_turn_target", "page": position["page"], "measure_index": break_before}
            _, proof = investigate(batch_dir, score, part, issue, source, output=candidate_dir / "proofs")
            if proof.get("region") and proof.get("events") is not None:
                position["region"] = proof["region"]
    except Exception:
        shutil.rmtree(candidate_dir)
        raise
    transaction = store.transaction("render_candidate", modify=[manifest_path, report_path])
    transaction.add_created(candidate_dir)
    import secrets

    candidate_id = f"cand-{secrets.token_hex(6)}"
    pdf_path = batch_dir / candidate["file"]
    record = {
        "candidate_id": candidate_id,
        "file": candidate["file"],
        "pdf_sha256": digest_file(pdf_path),
        "pages": candidate["pages"],
        "staff_mm": probe.get("staff_mm"),
        "impact": impact,
        "layout_metrics": dict(probe, pdf_sha256=digest_file(pdf_path)),
        "last_page_fill": candidate.get("last_page_fill"),
        "paper": candidate.get("paper"),
        "layout": layout,
        "scale": scale,
        "margin_mm": margin,
        "findings": candidate.get("findings", []),
        "created_at": utc_now(),
        "previous_pdf_sha256": digest_file(batch_dir / output["file"]),
    }
    verified_turns = [{"page": boundary, "previous": page_starts[boundary], "target": target,
                       "actual": pages[boundary][0][0]} for boundary, target in targets.items()]
    record["verified_turns"] = verified_turns
    output["layout_candidate"] = record
    batch_module.save_manifest(batch_dir, _manifest)
    undo = transaction.finish()
    evidence = [
        Evidence(
            source=str(batch_dir / output["file"]),
            locator="pdf:current",
            claim=f"当前交付版 {output['pages']} 页、谱表 {metrics.get('staff_mm')} mm",
            digest=record["previous_pdf_sha256"],
        ),
        Evidence(
            source=str(pdf_path),
            locator="pdf:candidate",
            claim=f"候选 {record['pages']} 页、谱表 {record['staff_mm']} mm",
            digest=record["pdf_sha256"],
        ),
        Evidence(
            source=str(manifest_path),
            locator=f"candidate:{candidate_id}",
            claim=f"目标页界：第 {page + 1} 页从第 {break_before} 小节开始",
            digest=digest_file(manifest_path),
        ),
        Evidence(
            source=str(source),
            locator=f"part:{output['id']}:layout",
            claim="候选布局由同一分页工具生成，未改变页数之外的交付约束",
            digest=_json(layout),
        ),
    ]
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "candidate_id": candidate_id,
            "part": output.get("id"),
            "part_name": output.get("name"),
            "file": record["file"],
            "pdf_sha256": record["pdf_sha256"],
            "pages": record["pages"],
            "staff_mm": record["staff_mm"],
            "layout": layout,
            "scale": scale,
            "margin_mm": margin,
            "page": page,
            "break_before": break_before,
            "verified_turns": verified_turns,
            "impact": impact,
            "findings": record["findings"],
            "previous_pdf_sha256": record["previous_pdf_sha256"],
        },
        artifacts=(_artifact(pdf_path),),
        evidence=tuple(evidence),
        undo=undo,
    )


# ---------------------------------------------------------------------------
# discard_candidate
# ---------------------------------------------------------------------------

def _extract_batch(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    """Export one multi-score batch to an operator-chosen output root.

    This is the desktop's "生成并检查分谱" path: sources come from the session
    registry, the batch directory is created outside the session (next to the
    delivery output the operator picked) and then attached as an external batch.
    """

    store = _store(ctx)
    items = list(params.get("scores") or [])
    if not items:
        raise WriteError("至少需要一个总谱句柄")
    sources: list[Path] = []
    selected: dict[str, list[str]] = {}
    for item in items:
        _entry, source = store.get_import(str(item["score_id"]))
        sources.append(source)
        parts = [str(part) for part in (item.get("parts") or [])]
        if parts:
            selected[str(source.resolve())] = parts
    output_root = Path(str(params["output_root"])).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    case_exists = store.case_file.exists()
    transaction = store.transaction(
        "extract_batch",
        modify=[store.case_file] if case_exists else [],
        create=[] if case_exists else [store.case_file],
    )
    batch_dir = batch_module.run_batch(
        sources,
        output_root,
        scale=int(params.get("scale", 70)),
        filename_pattern=str(params.get("filename_pattern") or "{title} - {part}"),
        selected=selected or None,
    )
    record = store.attach_batch(batch_dir, source=sources[0] if len(sources) == 1 else None)
    transaction.add_created(batch_dir)
    undo = transaction.finish()
    manifest_path = batch_dir / "manifest.json"
    manifest = batch_module.read_manifest(batch_dir)
    rows: list[dict[str, Any]] = []
    evidence: list[Evidence] = [Evidence(
        source=str(manifest_path),
        locator="manifest:scores",
        claim=f"外部批次 {record['batch_id']} 已在会话登记（{len(manifest.get('scores', []))} 份总谱）",
        digest=digest_file(manifest_path),
    )]
    for score in manifest.get("scores", []):
        part_rows = []
        for output in score.get("outputs", []):
            pdf = batch_dir / output["file"]
            part_rows.append({
                "id": output.get("id"),
                "name": output.get("name"),
                "file": output.get("file"),
                "pages": output.get("pages"),
                "pdf_sha256": digest_file(pdf),
            })
            evidence.append(Evidence(
                source=str(pdf),
                locator=f"part:{output.get('id')}:pdf",
                claim=f"{output.get('name')}：{output.get('pages')} 页",
                digest=digest_file(pdf),
            ))
        rows.append({"title": score.get("title"), "outputs": part_rows})
    return ToolResult(
        result={
            "batch_id": record["batch_id"],
            "dir": batch_dir.as_posix(),
            "scores": rows,
            "manifest_sha256": digest_file(manifest_path),
        },
        artifacts=(_artifact(manifest_path),),
        evidence=tuple(evidence),
        undo=undo,
    )


def _render_layout_candidate(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    """Render a whole-part candidate at a different scale/margin (legacy 单声部重排)."""

    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    try:
        _batch, manifest, score, output = load_batch_part(batch_dir, str(params["part"]))
    except BatchLookupError as error:
        raise WriteError(str(error)) from error
    if params.get("source"):
        source = Path(str(params["source"])).expanduser().resolve()
    elif batch_entry.get("source"):
        source = Path(str(batch_entry["source"]))
    elif batch_entry.get("score_id"):
        source = _source_for(ctx, batch_entry)
    else:
        raise WriteError("该批次没有登记源谱路径；请通过 source 参数提供")
    if not source.is_file():
        raise WriteError(f"批次源谱不存在: {source}")
    scale = int(params.get("scale", 65))
    margin = int(params.get("margin_mm", 12))
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    transaction = store.transaction(
        "render_layout_candidate", modify=[manifest_path, report_path]
    )
    try:
        candidate = batch_module.layout_candidate(
            batch_dir, source, score, output, scale, margin
        )
    except (ValueError, OSError) as error:
        raise WriteError(f"候选渲染失败: {error}") from error
    transaction.add_created(batch_dir / str(candidate["file"]))
    pdf = batch_dir / Path(candidate["file"])
    candidate["previous_pdf_sha256"] = digest_file(batch_dir / Path(output["file"]))
    if not candidate.get("candidate_id"):
        import secrets

        candidate["candidate_id"] = f"cand-{secrets.token_hex(6)}"
    candidate["pdf_sha256"] = digest_file(pdf)
    candidate.setdefault("created_at", utc_now())
    output["layout_candidate"] = candidate
    manifest["reviewed"] = False
    batch_module.save_manifest(batch_dir, manifest)
    undo = transaction.finish()
    evidence = [
        Evidence(
            source=str(pdf),
            locator="pdf:candidate",
            claim=(
                f"整声部重排候选 {candidate.get('candidate_id') or candidate.get('id')}："
                f"{candidate['pages']} 页，scale={candidate.get('scale')}，margin={candidate.get('margin_mm')} mm"
            ),
            digest=digest_file(pdf),
        ),
        Evidence(
            source=str(batch_dir / Path(output["file"])),
            locator="pdf:current",
            claim="当前交付版 PDF（采用前保持不变）",
            digest=digest_file(batch_dir / Path(output["file"])),
        ),
        Evidence(
            source=str(manifest_path),
            locator="manifest:layout_candidate",
            claim="候选已登记，等待人工采用",
            digest=digest_file(manifest_path),
        ),
    ]
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "part": output.get("id"),
            "part_name": output.get("name"),
            "candidate_id": candidate.get("candidate_id") or candidate.get("id"),
            "file": candidate["file"],
            "pdf_sha256": digest_file(pdf),
            "previous_pdf_sha256": candidate["previous_pdf_sha256"],
            "pages": candidate["pages"],
            "scale": candidate.get("scale"),
            "margin_mm": candidate.get("margin_mm"),
            "findings": [
                {"code": item.get("code"), "severity": item.get("severity"),
                 "page": item.get("page"), "message": item.get("message")}
                for item in candidate.get("findings", [])
            ],
            "manifest_sha256": digest_file(manifest_path),
        },
        artifacts=(_artifact(pdf),),
        evidence=tuple(evidence),
        undo=undo,
    )


def _discard_candidate(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    score = _one_score(manifest)
    try:
        _batch, manifest, score, output = load_batch_part(batch_dir, str(params["part"]))
    except BatchLookupError as error:
        raise WriteError(str(error)) from error
    candidate = output.get("layout_candidate")
    if not candidate:
        raise WriteError("该声部没有待归档的候选")
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    transaction = store.transaction("discard_candidate", modify=[manifest_path, report_path])
    archived = dict(candidate)
    archived["discarded_at"] = utc_now()
    archived["batch_id"] = batch_entry["batch_id"]
    manifest.setdefault("discarded_candidates", []).append(archived)
    output.pop("layout_candidate", None)
    batch_module.save_manifest(batch_dir, manifest)
    undo = transaction.finish()
    pdf = batch_dir / str(candidate["file"])
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "candidate_id": candidate["candidate_id"],
            "part": output.get("id"),
            "archived": True,
            "pdf_sha256": candidate["pdf_sha256"],
        },
        artifacts=(_artifact(manifest_path),),
        evidence=(
            Evidence(
                source=str(pdf),
                locator="pdf:candidate",
                claim=f"候选 {candidate['candidate_id']} 已归档但不删除文件",
                digest=digest_file(pdf) if pdf.is_file() else candidate["pdf_sha256"],
            ),
            Evidence(
                source=str(manifest_path),
                locator="manifest:discarded_candidates",
                claim=f"已归档 {len(manifest.get('discarded_candidates', []))} 个候选",
                digest=digest_file(manifest_path),
            ),
        ),
        undo=undo,
    )


# ---------------------------------------------------------------------------
# revert
# ---------------------------------------------------------------------------

def _revert(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    store = _store(ctx)
    token = str(params["undo_token"])
    try:
        actions, record = store.apply_undo(token)
    except Exception as error:  # noqa: BLE001 - surface the domain message
        raise WriteError(str(error)) from error
    evidence = []
    for action in actions:
        evidence.append(
            Evidence(
                source=action["path"],
                locator=f"undo:{record.tool}",
                claim=f"{action['action']} {action['path']}",
                digest=action.get("sha256") or _json(action),
            )
        )
    if not evidence:
        evidence.append(
            Evidence(
                source=token,
                locator="rollback:record",
                claim="回滚记录没有需要恢复的文件",
                digest=_json({"token": token, "tool": record.tool}),
            )
        )
    return ToolResult(
        result={
            "undo_token": token,
            "tool": record.tool,
            "restored": sum(1 for item in actions if item["action"] == "restored"),
            "removed": sum(1 for item in actions if item["action"] == "removed"),
            "actions": actions,
        },
        artifacts=(),
        evidence=tuple(evidence),
        undo=None,
    )


_PATH = {"type": "string", "format": "existing_file"}

SPECS = [
    ToolSpec(
        name="import_score",
        version="0.2",
        kind="write",
        description="把总谱复制进会话并登记句柄（源文件只读；operator-only）。",
        input_schema={
            "type": "object",
            "properties": {
                "source": _PATH,
                "score_id": {"type": "string", "minLength": 1},
            },
            "required": ["source"],
            "additionalProperties": False,
        },
        handler=_import_score,
        operator_only=True,
        available=True,
    ),
    ToolSpec(
        name="extract_parts",
        version="0.2",
        kind="write",
        description="从会话内总谱导出分谱批次（内核 run_batch + 规则首排）。",
        input_schema={
            "type": "object",
            "properties": {
                "score_id": {"type": "string", "minLength": 1},
                "scale": {"type": "integer"},
                "parts": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            },
            "required": ["score_id"],
            "additionalProperties": False,
        },
        handler=_extract_parts,
        available=True,
    ),
    ToolSpec(
        name="extract_batch",
        version="0.3",
        kind="write",
        description="把多份会话内总谱导出为一个外部批次目录（桌面生成主路径；可回滚整批）。",
        input_schema={
            "type": "object",
            "properties": {
                "scores": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "score_id": {"type": "string", "minLength": 1},
                            "parts": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["score_id"],
                        "additionalProperties": False,
                    },
                },
                "output_root": {"type": "string", "minLength": 1},
                "scale": {"type": "integer"},
                "filename_pattern": {"type": "string"},
            },
            "required": ["scores", "output_root"],
            "additionalProperties": False,
        },
        handler=_extract_batch,
        available=True,
    ),
    ToolSpec(
        name="first_layout",
        version="0.2",
        kind="write",
        description="对批次内尚无规则首排记录的声部执行 first_layout。",
        input_schema={
            "type": "object",
            "properties": {"batch_id": {"type": "string", "minLength": 1}},
            "required": ["batch_id"],
            "additionalProperties": False,
        },
        handler=_first_layout,
        available=True,
    ),
    ToolSpec(
        name="render_candidate",
        version="0.2",
        kind="write",
        description="按显式页界渲染候选 PDF；不采用，可回滚。",
        input_schema={
            "type": "object",
            "properties": {
                "batch_id": {"type": "string", "minLength": 1},
                "part": {"type": "string", "minLength": 1},
                "page": {"type": "integer"},
                "break_before": {"type": "integer"},
                "additional_turns": {"type": "array", "items": {"type": "object",
                    "properties": {"page": {"type": "integer"}, "break_before": {"type": "integer"}},
                    "required": ["page", "break_before"], "additionalProperties": False}},
                "scale": {"type": "integer"},
                "margin_mm": {"type": "integer"},
                "spacing_system": {"type": "integer"},
            },
            "required": ["batch_id", "part", "page", "break_before"],
            "additionalProperties": False,
        },
        handler=_render_candidate,
        available=True,
    ),
    ToolSpec(
        name="render_layout_candidate",
        version="0.3",
        kind="write",
        description="按整声部比例/页边距重排候选（旧“单声部重排”路径）；等待人工采用。",
        input_schema={
            "type": "object",
            "properties": {
                "batch_id": {"type": "string", "minLength": 1},
                "part": {"type": "string", "minLength": 1},
                "scale": {"type": "integer"},
                "margin_mm": {"type": "integer"},
                "source": _PATH,
            },
            "required": ["batch_id", "part"],
            "additionalProperties": False,
        },
        handler=_render_layout_candidate,
        available=True,
    ),
    ToolSpec(
        name="discard_candidate",
        version="0.2",
        kind="write",
        description="把候选登记进不可变归档清单（文件保留），可从回执追溯。",
        input_schema={
            "type": "object",
            "properties": {
                "batch_id": {"type": "string", "minLength": 1},
                "part": {"type": "string", "minLength": 1},
            },
            "required": ["batch_id", "part"],
            "additionalProperties": False,
        },
        handler=_discard_candidate,
        available=True,
    ),
    ToolSpec(
        name="revert",
        version="0.2",
        kind="write",
        description="按 undo_token 字节一致地恢复一次写入；自身也留回执。",
        input_schema={
            "type": "object",
            "properties": {"undo_token": {"type": "string", "minLength": 8}},
            "required": ["undo_token"],
            "additionalProperties": False,
        },
        handler=_revert,
        available=True,
    ),
]
