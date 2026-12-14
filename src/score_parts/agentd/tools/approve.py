"""W3 approval-gated tools: adopt a candidate and bundle a delivery archive.

These are ``approve`` tools: the gateway verifies a single-use HMAC approval
token *before* the handler runs, and consumes the token only on success.  The
handler itself never sees the token or the session secret.
"""

from __future__ import annotations

import copy
import json
import zipfile
from pathlib import Path
from typing import Any

from score_parts import batch as batch_module

from ..contracts.envelope import Artifact, Evidence, digest_file, utc_now
from ._registry import ToolResult, ToolSpec
from ._shared import BatchLookupError, load_batch_part
from .write import WriteError, _artifact, _one_score, _store

SIGNOFF_FILE = "signoff.json"


def _manifest_sha(batch_dir: Path) -> str:
    return digest_file(batch_dir / "manifest.json")


def _delivery_parts(batch_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for score in manifest.get("scores", []):
        for part in score.get("outputs", []):
            pdf = batch_dir / Path(part["file"])
            if not pdf.is_file():
                raise WriteError(f"交付 PDF 不存在: {part['file']}")
            rows.append({
                "file": part.get("file"),
                "sha256": digest_file(pdf),
                "pages": part.get("pages"),
            })
    return rows


def read_signoff(batch_dir: Path) -> dict[str, Any]:
    """Return the reviewer sign-off, rejecting stale or missing records."""

    path = batch_dir / SIGNOFF_FILE
    if not path.is_file():
        raise WriteError("尚未评审签收；请先由评审人签收再打包交付")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise WriteError(f"签收记录无法读取: {error}") from error
    if data.get("decision") != "approved":
        raise WriteError("评审结论不是“签收通过”，拒绝打包")
    if not str(data.get("reviewer") or "").strip():
        raise WriteError("签收记录缺少评审人")
    manifest = batch_module.read_manifest(batch_dir)
    if data.get("manifest_sha256") != _manifest_sha(batch_dir):
        raise WriteError("签收后批次清单已变化，请评审人重新签收")
    if data.get("parts") != _delivery_parts(batch_dir, manifest):
        raise WriteError("签收后交付 PDF 已变化，请评审人重新签收")
    return data


def _adopt(ctx, params: dict[str, Any]) -> ToolResult:  # noqa: ANN001 - handler signature
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    _score = _one_score(manifest)
    try:
        _batch, manifest, score, output = load_batch_part(batch_dir, str(params["part"]))
    except BatchLookupError as error:
        raise WriteError(str(error)) from error
    candidate = output.get("layout_candidate")
    if not candidate:
        raise WriteError("该声部没有待采用的候选；请先调用 render_candidate")
    if "expected_pdf_sha256" in params and params["expected_pdf_sha256"] != candidate.get("pdf_sha256"):
        raise WriteError("待采用的候选版已经更换，请重新对照并确认")
    previous_digest = candidate.get("previous_pdf_sha256")
    if previous_digest and digest_file(batch_dir / output["file"]) != previous_digest:
        raise WriteError("原交付 PDF 已变化，请重新生成候选")
    pdf = batch_dir / Path(candidate["file"])
    if not pdf.is_file():
        raise WriteError(f"候选 PDF 不存在: {candidate['file']}")
    if digest_file(pdf) != candidate["pdf_sha256"]:
        raise WriteError("候选 PDF 在生成后已变化，拒绝采用")
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    transaction = store.transaction("adopt_candidate", modify=[manifest_path, report_path])

    previous = copy.deepcopy(output)
    previous.pop("layout_candidate", None)
    replacement: dict[str, Any] = {
        "id": output.get("id"),
        "name": output.get("name"),
        "file": candidate["file"],
        "pages": candidate["pages"],
        "expected_measures": output.get("expected_measures"),
        "paper": candidate.get("paper") or output.get("paper"),
        "findings": candidate.get("findings", []),
        "last_page_fill": candidate.get("last_page_fill", output.get("last_page_fill")),
        "scale": candidate.get("scale"),
        "margin_mm": candidate.get("margin_mm"),
        "layout": candidate.get("layout"),
        "previous_layout": previous,
        "layout_session": f"agentd:{ctx.session.session_id}",
        "adopted_at": candidate.get("created_at"),
    }
    for key in ("template", "template_version"):
        if key in previous:
            replacement[key] = previous[key]
    if candidate.get("layout_metrics"):
        replacement["layout_metrics"] = candidate["layout_metrics"]
    outputs = score.setdefault("outputs", [])
    outputs[outputs.index(output)] = replacement
    manifest["reviewed"] = False
    batch_module.save_manifest(batch_dir, manifest)
    undo = transaction.finish()
    evidence = [
        Evidence(
            source=str(pdf),
            locator="pdf:candidate",
            claim=f"采用候选 {candidate['candidate_id']}（{candidate['pages']} 页）",
            digest=candidate["pdf_sha256"],
        ),
        Evidence(
            source=str(batch_dir / previous["file"]),
            locator="pdf:previous",
            claim="原交付版已存入 previous_layout，可用 revert 恢复",
            digest=digest_file(batch_dir / previous["file"]),
        ),
        Evidence(
            source=str(manifest_path),
            locator="manifest:reviewed",
            claim="采用后 reviewed=false，必须重新审阅才能打包",
            digest=_manifest_sha(batch_dir),
        ),
    ]
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "part": replacement["id"],
            "part_name": replacement["name"],
            "candidate_id": candidate["candidate_id"],
            "file": replacement["file"],
            "pdf_sha256": candidate["pdf_sha256"],
            "previous_pdf_sha256": digest_file(batch_dir / previous["file"]),
            "pages": replacement["pages"],
            "reviewed": False,
            "manifest_sha256": _manifest_sha(batch_dir),
        },
        artifacts=(_artifact(pdf),),
        evidence=tuple(evidence),
        undo=undo,
    )


def _bundle(ctx, params: dict[str, Any]) -> ToolResult:  # noqa: ANN001 - handler signature
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    if ctx.actor == "agent" or params.get("require_signoff"):
        read_signoff(batch_dir)
    manifest_path = batch_dir / "manifest.json"
    report_path = batch_dir / "report.html"
    transaction = store.transaction("bundle_delivery", modify=[manifest_path, report_path])
    try:
        archive = batch_module.make_bundle(batch_dir, confirm_review=True)
    except (ValueError, RuntimeError, OSError) as error:
        raise WriteError(f"打包未通过交付检查: {error}") from error
    transaction.add_created(archive)
    undo = transaction.finish()
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
    refreshed = batch_module.read_manifest(batch_dir)
    evidence = [
        Evidence(
            source=str(archive),
            locator="zip:delivery",
            claim=f"交付包含 {len(names)} 个条目（reviewed=true）",
            digest=digest_file(archive),
        ),
        Evidence(
            source=str(manifest_path),
            locator="manifest:reviewed",
            claim="打包时 manifest 已标记 reviewed=true",
            digest=digest_file(manifest_path),
        ),
    ]
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "archive": archive.name,
            "archive_sha256": digest_file(archive),
            "bytes": archive.stat().st_size,
            "entries": names,
            "reviewed": bool(refreshed.get("reviewed")),
            "manifest_sha256": digest_file(manifest_path),
        },
        artifacts=(_artifact(archive),),
        evidence=tuple(evidence),
        undo=undo,
    )


def _record_signoff(ctx, params: dict[str, Any]) -> ToolResult:  # noqa: ANN001 - handler signature
    store = _store(ctx)
    batch_entry, batch_dir, manifest = store.get_batch(str(params["batch_id"]))
    reviewer = str(params.get("reviewer") or "").strip()
    if not reviewer:
        raise WriteError("评审人不能为空")
    decision = str(params.get("decision") or "approved")
    if decision != "approved":
        raise WriteError("只支持“签收通过”（approved）")
    note = str(params.get("note") or "")
    path = batch_dir / SIGNOFF_FILE
    payload = {
        "format": 1,
        "reviewer": reviewer,
        "decision": decision,
        "note": note,
        "decided_at": utc_now(),
        "manifest_sha256": _manifest_sha(batch_dir),
        "parts": _delivery_parts(batch_dir, manifest),
        "session_id": ctx.session.session_id if ctx.session else None,
    }
    existed = path.exists()
    transaction = store.transaction(
        "record_signoff",
        modify=[path] if existed else [],
        create=[] if existed else [path],
    )
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    undo = transaction.finish()
    evidence = [
        Evidence(
            source=str(path),
            locator="signoff:reviewer",
            claim=f"评审人 {reviewer} 于 {payload['decided_at']} 签收",
            digest=digest_file(path),
        ),
        Evidence(
            source=str(batch_dir / "manifest.json"),
            locator="manifest:sha256",
            claim="签收绑定当前批次清单与全部交付 PDF",
            digest=payload["manifest_sha256"],
        ),
    ]
    for item in payload["parts"]:
        evidence.append(Evidence(
            source=str(batch_dir / Path(item["file"])),
            locator="signoff:part",
            claim=f"{item['file']}（{item['pages']} 页）已评审",
            digest=item["sha256"],
        ))
    return ToolResult(
        result={
            "batch_id": batch_entry["batch_id"],
            "reviewer": reviewer,
            "decision": decision,
            "decided_at": payload["decided_at"],
            "manifest_sha256": payload["manifest_sha256"],
            "parts": payload["parts"],
            "signoff_sha256": digest_file(path),
        },
        artifacts=(_artifact(path),),
        evidence=tuple(evidence),
        undo=undo,
    )


_BATCH = {"batch_id": {"type": "string", "minLength": 1}}
_PART = {"part": {"type": "string", "minLength": 1}}

SPECS = [
    ToolSpec(
        name="adopt_candidate",
        version="0.2",
        kind="approve",
        description="人工签批后采用候选版本；写 previous_layout，可回滚。",
        input_schema={
            "type": "object",
            "properties": {**_BATCH, **_PART, "expected_pdf_sha256": {"type": "string"}},
            "required": ["batch_id", "part"],
            "additionalProperties": False,
        },
        handler=_adopt,
        requires_approval=True,
        available=True,
    ),
    ToolSpec(
        name="bundle_delivery",
        version="0.3",
        kind="approve",
        description="人工签批后把已审阅批次打成 delivery.zip；可要求评审人签收。",
        input_schema={
            "type": "object",
            "properties": {**_BATCH, "require_signoff": {"type": "boolean"}},
            "required": ["batch_id"],
            "additionalProperties": False,
        },
        handler=_bundle,
        requires_approval=True,
        available=True,
    ),
    ToolSpec(
        name="record_signoff",
        version="0.3",
        kind="approve",
        description="记录评审人签收（绑定当前 manifest 与全部交付 PDF）；非加密签名。",
        input_schema={
            "type": "object",
            "properties": {
                **_BATCH,
                "reviewer": {"type": "string", "minLength": 1},
                "decision": {"type": "string", "enum": ["approved"]},
                "note": {"type": "string"},
            },
            "required": ["batch_id", "reviewer"],
            "additionalProperties": False,
        },
        handler=_record_signoff,
        operator_only=True,
        requires_approval=False,
        available=True,
    ),
]
