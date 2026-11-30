"""W4 只读工具：verify_output / diff_candidates / audit_delivery / investigate。

四个工具都只读：不写 manifest、不改交付版；`investigate` 的临时报告写在会话
`tmp/` 下，状态快照明确排除该目录。所有结论都带 C4 证据对象。
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

from score_parts import batch as batch_module
from ..contracts.envelope import Artifact, Evidence, digest_file, sha256_hex
from ._shared import load_batch_part, read_measures
from ._registry import ToolContext, ToolResult, ToolSpec

BLOCKING = {"invalid_pdf", "paper_size", "blank_page", "edge_ink", "missing_title", "missing_part_name"}
A4_MM = (210.0, 297.0)


# --------------------------------------------------------------------------- #
# 通用


def _artifact(path: Path, role: str = "output") -> Artifact:
    return Artifact.from_path(path, role=role)


def _pdf_meta(path: Path) -> dict:
    """独立读取 PDF：页数、页面尺寸（mm）、是否加密。不依赖引擎/渲染器。"""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    try:
        pages = []
        for index in range(len(pdf)):
            page = pdf[index]
            width_pt, height_pt = page.get_size()
            pages.append(
                {
                    "index": index + 1,
                    "size_mm": [round(width_pt * 25.4 / 72.0, 2), round(height_pt * 25.4 / 72.0, 2)],
                }
            )
            page.close()
        return {
            "pages": len(pdf),
            "page_sizes_mm": pages,
            "encrypted": bool(getattr(pdf, "is_encrypted", False)),
        }
    finally:
        pdf.close()


def _page_ink(path: Path, index: int) -> float | None:
    """渲染第 index 页（1 起）并返回非白像素比例；无法渲染返回 None。"""
    try:
        import pypdfium2 as pdfium
        from PIL import ImageStat

        pdf = pdfium.PdfDocument(str(path))
        try:
            if not 1 <= index <= len(pdf):
                return None
            page = pdf[index - 1]
            image = page.render(scale=1.4).to_pil().convert("L")
            mean = ImageStat.Stat(image).mean[0] / 255.0
            page.close()
            return round(1.0 - mean, 6)
        finally:
            pdf.close()
    except Exception:
        return None


def _layout(entry: dict) -> dict:
    layout = entry.get("layout")
    if isinstance(layout, dict):
        return {
            "page_breaks": list(layout.get("page_breaks") or []),
            "system_breaks": list(layout.get("system_breaks") or []),
        }
    return {"page_breaks": [], "system_breaks": []}


def _candidate(batch_dir: Path, manifest: dict, output: dict, ref: str) -> dict:
    """解析 initial / current / candidate / discarded:<id> / 文件相对路径。"""
    if ref in ("initial", "original", "delivered"):
        previous = output.get("previous_layout")
        if isinstance(previous, dict) and previous.get("file"):
            return dict(previous, label="initial")
        return dict(output, label="initial")
    if ref == "current":
        return dict(output, label="current")
    if ref == "candidate":
        item = output.get("layout_candidate")
        if not isinstance(item, dict):
            raise ValueError("当前声部没有待采用候选；先 render_candidate")
        return dict(item, label="candidate")
    if ref.startswith("discarded:"):
        candidate_id = ref.split(":", 1)[1]
        for item in manifest.get("discarded_candidates") or []:
            if item.get("candidate_id") == candidate_id:
                return dict(item, label=ref)
        raise ValueError(f"找不到已丢弃候选：{candidate_id}")
    raise ValueError("a/b 只能是 initial | current | candidate | discarded:<id>")


def _resolve(batch_dir: Path, item: dict) -> Path:
    raw = item.get("file")
    if not raw:
        raise ValueError("候选缺少 PDF 记录")
    path = (batch_dir / raw).resolve()
    if not path.is_file():
        raise ValueError(f"候选 PDF 不存在：{raw}")
    if not path.is_relative_to(batch_dir.resolve()):
        raise ValueError("候选 PDF 不在批次目录内")
    return path


def _staff_mm(output: dict, pdf_sha: str) -> float | None:
    metrics = output.get("layout_metrics")
    if isinstance(metrics, dict) and metrics.get("pdf_sha256") == pdf_sha:
        value = metrics.get("staff_mm")
        return round(float(value), 6) if value is not None else None
    return None


# --------------------------------------------------------------------------- #
# verify_output


def _verify_output(ctx: ToolContext, params: dict) -> ToolResult:
    batch_dir, manifest, score, output = _batch(ctx, params)
    pdf = batch_dir / output["file"]
    if not pdf.is_file():
        raise ValueError(f"交付 PDF 不存在：{output['file']}")
    sha = digest_file(pdf)
    meta = _pdf_meta(pdf)
    issues: list[dict] = []
    evidence = [
        Evidence(source="file", locator=pdf.as_posix(), claim="PDF 文件存在且摘要一致", digest=sha),
        Evidence(source="pypdfium2", locator="pages", claim=f"PDF 可打开，共 {meta['pages']} 页", digest=sha256_hex(str(meta["pages"]).encode())),
    ]
    if meta["encrypted"]:
        issues.append({"code": "encrypted_pdf", "severity": "error", "message": "PDF 已加密，不能作为交付件"})
    if meta["pages"] < 1:
        issues.append({"code": "empty_pdf", "severity": "error", "message": "PDF 没有页面"})
    if meta["pages"] != output.get("pages"):
        issues.append(
            {
                "code": "page_count_mismatch",
                "severity": "error",
                "message": f"PDF 实读 {meta['pages']} 页，manifest 记录 {output.get('pages')} 页",
            }
        )
    paper = output.get("paper")
    if paper not in (None, "A4"):
        issues.append({"code": "paper_mismatch", "severity": "error", "message": f"manifest paper={paper}，当前只接受 A4"})
    size_bad = [
        page
        for page in meta["page_sizes_mm"]
        if abs(page["size_mm"][0] - A4_MM[0]) > 1.0 or abs(page["size_mm"][1] - A4_MM[1]) > 1.0
    ]
    if size_bad:
        issues.append(
            {
                "code": "paper_size",
                "severity": "error",
                "message": f"{len(size_bad)} 页尺寸偏离 A4 超过 1 mm",
                "evidence": ",".join(str(p["index"]) for p in size_bad),
            }
        )
    blank = []
    for page in range(1, meta["pages"] + 1):
        ink = _page_ink(pdf, page)
        if ink is not None and ink < 0.001:
            blank.append(page)
    if blank:
        issues.append({"code": "blank_page", "severity": "error", "message": f"空白页：{blank}"})
    expected = output.get("expected_measures")
    if not isinstance(expected, int) or expected <= 0:
        issues.append({"code": "expected_measures", "severity": "warning", "message": "manifest 缺少 expected_measures"})
    findings = output.get("findings") or []
    blocking = [f for f in findings if f.get("code") in BLOCKING and f.get("severity") != "review"]
    if blocking:
        issues.append({"code": "blocking_findings", "severity": "error", "message": f"含 {len(blocking)} 条阻断性质检结论"})
    warnings = [i for i in issues if i["severity"] != "error"]
    errors = [i for i in issues if i["severity"] == "error"]
    for index, page in enumerate(meta["page_sizes_mm"], 1):
        evidence.append(
            Evidence(
                source="pypdfium2",
                locator=f"page:{index}",
                claim=f"第 {index} 页尺寸 {page['size_mm'][0]}×{page['size_mm'][1]} mm",
                digest=sha256_hex("|".join(str(v) for v in page["size_mm"]).encode()),
            )
        )
    result = {
        "batch_id": batch_dir.name,
        "part": {"id": output.get("id"), "name": output.get("name"), "file": output.get("file")},
        "ok": not errors,
        "pdf_sha256": sha,
        "bytes": pdf.stat().st_size,
        "pages": meta["pages"],
        "manifest_pages": output.get("pages"),
        "paper": paper,
        "page_sizes_mm": meta["page_sizes_mm"],
        "page_ink_ratio": {str(i): _page_ink(pdf, i) for i in range(1, meta["pages"] + 1)},
        "staff_mm": _staff_mm(output, sha),
        "findings": {"total": len(findings), "blocking": len(blocking)},
        "issues": issues,
        "warnings": [w["message"] for w in warnings],
    }
    if errors:
        result["error"] = {"type": "VerificationFailed", "message": "; ".join(i["message"] for i in errors)}
    return ToolResult(result=result, artifacts=[_artifact(pdf, "subject")], evidence=evidence)


# --------------------------------------------------------------------------- #
# diff_candidates


def _diff_candidates(ctx: ToolContext, params: dict) -> ToolResult:
    batch_dir, manifest, score, output = _batch(ctx, params)
    a = _candidate(batch_dir, manifest, output, str(params["a"]))
    b = _candidate(batch_dir, manifest, output, str(params["b"]))
    path_a, path_b = _resolve(batch_dir, a), _resolve(batch_dir, b)
    sha_a, sha_b = digest_file(path_a), digest_file(path_b)
    meta_a, meta_b = _pdf_meta(path_a), _pdf_meta(path_b)
    identity = sha_a == sha_b
    page_diffs = []
    pages = min(meta_a["pages"], meta_b["pages"])
    for page in range(1, pages + 1):
        ink_a, ink_b = _page_ink(path_a, page), _page_ink(path_b, page)
        if ink_a != ink_b:
            page_diffs.append(
                {
                    "page": page,
                    "ink_a": ink_a,
                    "ink_b": ink_b,
                    "delta_ink": None if ink_a is None or ink_b is None else round(ink_b - ink_a, 6),
                }
            )
    layout_a, layout_b = _layout(a), _layout(b)
    staff_a, staff_b = _staff_mm(a, sha_a), _staff_mm(b, sha_b)
    staff_delta = None
    if staff_a is not None and staff_b is not None:
        staff_delta = round(staff_b - staff_a, 6)
    epsilon = {"staff_mm": 0.01, "last_page_fill": 0.001, "ink_ratio": 0.002}
    metric_deltas = {
        "pages": (meta_b["pages"] - meta_a["pages"]),
        "bytes": path_b.stat().st_size - path_a.stat().st_size,
        "staff_mm": staff_delta,
        "last_page_fill": _fill_delta(a, b),
        "page_breaks": _list_delta(layout_a["page_breaks"], layout_b["page_breaks"]),
        "system_breaks": _list_delta(layout_a["system_breaks"], layout_b["system_breaks"]),
        "findings": _finding_delta(a, b),
    }
    within_epsilon = (
        metric_deltas["pages"] == 0
        and (staff_delta is None or abs(staff_delta) <= epsilon["staff_mm"])
        and (
            metric_deltas["last_page_fill"] is None
            or abs(metric_deltas["last_page_fill"]) <= epsilon["last_page_fill"]
        )
        and not metric_deltas["page_breaks"]["added"]
        and not metric_deltas["page_breaks"]["removed"]
        and not metric_deltas["system_breaks"]["added"]
        and not metric_deltas["system_breaks"]["removed"]
        and not page_diffs
    )
    result = {
        "batch_id": batch_dir.name,
        "part": {"id": output.get("id"), "name": output.get("name")},
        "a": {"ref": a["label"], "file": a.get("file"), "sha256": sha_a, "pages": meta_a["pages"]},
        "b": {"ref": b["label"], "file": b.get("file"), "sha256": sha_b, "pages": meta_b["pages"]},
        "identical": identity,
        "page_diffs": page_diffs,
        "metric_deltas": metric_deltas,
        "epsilon": epsilon,
        "within_epsilon": within_epsilon,
        "verdict": "identical" if identity else ("within_epsilon" if within_epsilon else "differs"),
    }
    evidence = [
        Evidence(source="file", locator=a["file"], claim=f"{a['label']} 候选摘要", digest=sha_a),
        Evidence(source="file", locator=b["file"], claim=f"{b['label']} 候选摘要", digest=sha_b),
        Evidence(
            source="pypdfium2",
            locator="page-diff",
            claim=f"逐页像素检查：{len(page_diffs)} 页渲染不一致",
            digest=sha256_hex(json.dumps(page_diffs, sort_keys=True).encode()),
        ),
    ]
    artifacts = [_artifact(path_a, "input"), _artifact(path_b, "input")]
    return ToolResult(result=result, artifacts=artifacts, evidence=evidence)


def _fill_delta(a: dict, b: dict) -> float | None:
    fa, fb = a.get("last_page_fill"), b.get("last_page_fill")
    if fa is None or fb is None:
        return None
    return round(float(fb) - float(fa), 6)


def _list_delta(left: list, right: list) -> dict:
    left_set, right_set = set(left or []), set(right or [])
    return {
        "added": sorted(right_set - left_set),
        "removed": sorted(left_set - right_set),
    }


def _finding_delta(a: dict, b: dict) -> dict:
    codes_a = sorted(f.get("code", "?") for f in a.get("findings") or [])
    codes_b = sorted(f.get("code", "?") for f in b.get("findings") or [])
    return {"a": len(codes_a), "b": len(codes_b), "delta": len(codes_b) - len(codes_a)}


# --------------------------------------------------------------------------- #
# audit_delivery


def _audit_delivery(ctx: ToolContext, params: dict) -> ToolResult:
    if params.get("part"):
        batch_dir, manifest, score, output = _batch(ctx, params)
    else:
        batch_dir = _batch_dir(ctx, params)
        manifest = batch_module.read_manifest(batch_dir)
        output = None
    bundles = sorted(batch_dir.glob("delivery*.zip"), key=lambda p: (p.stat().st_mtime, p.name))
    if not bundles:
        raise ValueError("批次内没有 delivery*.zip；先 bundle_delivery")
    if params.get("bundle"):
        candidate = (batch_dir / str(params["bundle"])).resolve()
        if not candidate.is_file() or not candidate.is_relative_to(batch_dir.resolve()):
            raise ValueError("bundle 必须是批次目录内的 zip")
        archive = candidate
    else:
        archive = bundles[-1]
    issues: list[dict] = []
    checks: dict[str, dict] = {}
    evidence = [Evidence(source="file", locator=archive.name, claim="交付包存在", digest=digest_file(archive))]
    try:
        zip_file = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"交付包不是合法 zip：{exc}") from exc
    with zip_file:
        bad = zip_file.testzip()
        checks["zip_integrity"] = {"ok": bad is None, "bad_member": bad}
        names = zip_file.namelist()
        checks["members"] = {"count": len(names), "names": names}
        if bad:
            issues.append({"code": "zip_corrupt", "severity": "error", "message": f"zip 成员损坏：{bad}"})
        manifest_name = "manifest.json"
        if manifest_name not in names:
            issues.append({"code": "missing_manifest", "severity": "error", "message": "交付包缺少 manifest.json"})
            packed = {}
        else:
            try:
                packed = json.loads(zip_file.read(manifest_name).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                issues.append({"code": "bad_manifest", "severity": "error", "message": f"manifest.json 无法解析：{exc}"})
                packed = {}
        checks["manifest"] = {"present": bool(packed), "reviewed": packed.get("reviewed")}
        if packed:
            if packed.get("reviewed") is not True:
                issues.append({"code": "not_reviewed", "severity": "error", "message": "交付包 manifest.reviewed 不为 true"})
            packed_outputs = []
            for score_entry in packed.get("scores") or []:
                for item in score_entry.get("outputs") or []:
                    packed_outputs.append((score_entry.get("title"), item))
            checks["outputs"] = {"count": len(packed_outputs)}
            if not packed_outputs:
                issues.append({"code": "no_outputs", "severity": "error", "message": "交付包 manifest 没有 outputs"})
            for title, item in packed_outputs:
                rel = item.get("file")
                if not rel:
                    issues.append({"code": "output_without_file", "severity": "error", "message": f"{title} 缺少 file 字段"})
                    continue
                if rel not in names:
                    issues.append({"code": "missing_pdf", "severity": "error", "message": f"manifest 记录的 PDF 不在包内：{rel}"})
                    continue
                member_sha = sha256_hex(zip_file.read(rel))
                source_pdf = batch_dir / rel
                disk_sha = digest_file(source_pdf) if source_pdf.is_file() else None
                consistent = disk_sha is None or disk_sha == member_sha
                checks.setdefault("pdf_sha", {})[rel] = {"member": member_sha, "disk": disk_sha, "consistent": consistent}
                if not consistent:
                    issues.append({"code": "pdf_sha_mismatch", "severity": "error", "message": f"包内 PDF 与批次文件不一致：{rel}"})
                try:
                    with zip_file.open(rel) as handle:
                        head = handle.read(8)
                    checks.setdefault("pdf_open", {})[rel] = {"header_hex": head.hex()}
                    if not head.startswith(b"%PDF-"):
                        issues.append({"code": "invalid_pdf", "severity": "error", "message": f"PDF 头非法：{rel}"})
                except KeyError:  # pragma: no cover - 上面已检查
                    continue
            if "report.html" not in names:
                issues.append({"code": "missing_report", "severity": "warning", "message": "交付包缺少 report.html"})
        if "SHA256SUMS.txt" in names:
            try:
                text = zip_file.read("SHA256SUMS.txt").decode("utf-8")
                pairs = [line.split(None, 1) for line in text.splitlines() if line.strip()]
                wrong = []
                for sha, name in pairs:
                    name = name.strip()
                    if name not in names:
                        wrong.append(f"{name} 缺失")
                        continue
                    if sha256_hex(zip_file.read(name)) != sha:
                        wrong.append(f"{name} 摘要不符")
                checks["sha256sums"] = {"present": True, "entries": len(pairs), "wrong": wrong}
                if wrong:
                    issues.append({"code": "sha256sums_mismatch", "severity": "error", "message": "; ".join(wrong[:5])})
            except UnicodeDecodeError:
                issues.append({"code": "bad_sha256sums", "severity": "error", "message": "SHA256SUMS.txt 不是 UTF-8"})
        else:
            checks["sha256sums"] = {"present": False, "entries": 0}
            issues.append({"code": "missing_sha256sums", "severity": "warning", "message": "交付包内没有 SHA256SUMS.txt（三态一致仅 manifest + PDF 两态）"})
    errors = [i for i in issues if i["severity"] == "error"]
    if output is not None:
        if output.get("file") not in checks.get("pdf_sha", {}):
            issues.append({"code": "not_in_bundle", "severity": "warning", "message": f"当前声部 {output.get('file')} 不在该交付包的 manifest 中"})
    else:
        packed_files = set(checks.get("pdf_sha", {}))
        for score_entry in manifest.get("scores") or []:
            for item in score_entry.get("outputs") or []:
                rel = item.get("file")
                if rel and rel not in packed_files:
                    issues.append({"code": "not_in_bundle", "severity": "warning", "message": f"当前批次声部 {rel} 不在该交付包的 manifest 中"})
    result = {
        "batch_id": batch_dir.name,
        "bundle": {"file": archive.name, "sha256": digest_file(archive), "bytes": archive.stat().st_size},
        "ok": not errors,
        "checks": checks,
        "issues": issues,
        "warnings": [i["message"] for i in issues if i["severity"] != "error"],
    }
    evidence.append(
        Evidence(
            source="zipfile",
            locator="members",
            claim=f"zip 成员 {len(checks.get('members', {}).get('names', []))} 个",
            digest=sha256_hex("|".join(sorted(checks.get("members", {}).get("names", []))).encode()),
        )
    )
    return ToolResult(result=result, artifacts=[_artifact(archive, "delivery")], evidence=evidence)


# --------------------------------------------------------------------------- #
# investigate


def _investigate(ctx: ToolContext, params: dict) -> ToolResult:
    batch_dir, manifest, score, output = _batch(ctx, params)
    findings = output.get("findings") or []
    index = int(params["finding_index"])
    if not 0 <= index < len(findings):
        raise ValueError(f"finding_index 越界：0..{len(findings) - 1}")
    issue = dict(findings[index])
    page = int(params.get("page") or issue.get("page") or 0)
    if page < 1:
        raise ValueError("这条疑点没有页码；请传 page")
    issue["page"] = page
    source = params.get("source")
    if source:
        source_path = Path(str(source)).expanduser().resolve()
        if not source_path.is_file():
            raise ValueError(f"源谱不存在：{source_path}")
        expected_sha = manifest.get("scores", [{}])[0].get("source_sha256")
        if expected_sha and digest_file(source_path) != expected_sha:
            raise ValueError("源谱摘要与批次记录不一致；拒绝用错误源谱调查")
    else:
        from ..runtime.workspace import CaseStore

        store = CaseStore(ctx.session)
        imported = None
        sha = manifest.get("scores", [{}])[0].get("source_sha256")
        for entry in store.load().get("imports", {}).values():
            if entry.get("sha256") == sha:
                imported = entry
                break
        if imported is None:
            raise ValueError("会话中没有与批次源谱一致的导入记录；先 import_score 或显式传 source")
        source_path = (ctx.session.root / imported["file"]).resolve()

    from ...investigation import investigate as run_investigate

    report_dir = ctx.session.root / "tmp" / "investigations"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path, report = run_investigate(
        batch_dir, score, output, issue, source_path, output=report_dir
    )
    pages = []
    for offset in (-1, 0, 1):
        target = page + offset
        if target < 1:
            continue
        from ...quality import render_page_png

        try:
            png = render_page_png(batch_dir / output["file"], target, width=900)
        except Exception:  # pragma: no cover - 页面越界等
            continue
        path = report_dir / f"adjacent-p{target}.png"
        path.write_bytes(png)
        pages.append(path)
    artifacts = [_artifact(report_path, "report")]
    for name in ("final.png", "proof.png", "render.svg"):
        candidate = report_path.parent / name
        if candidate.is_file():
            artifacts.append(_artifact(candidate, "evidence"))
    artifacts.extend(_artifact(path, "adjacent-page") for path in pages)
    result = {
        "batch_id": batch_dir.name,
        "part": {"id": output.get("id"), "name": output.get("name")},
        "finding": {
            "index": index,
            "code": issue.get("code"),
            "severity": issue.get("severity"),
            "page": page,
            "message": issue.get("message"),
            "evidence": issue.get("evidence"),
        },
        "verdict": report.get("verdict", "待谱务判断"),
        "reason": report.get("reason"),
        "steps": list(report.get("steps") or []),
        "measure": report.get("measure") or "待定位",
        "report": report_path.relative_to(ctx.session.root).as_posix(),
        "adjacent_pages": [p.relative_to(ctx.session.root).as_posix() for p in pages],
        "source": source_path.as_posix(),
    }
    evidence = [
        Evidence(source="investigation", locator=result["report"], claim=f"调查报告：{result['verdict']}", digest=digest_file(report_path)),
        Evidence(source="file", locator=source_path.as_posix(), claim="调查使用的源谱", digest=digest_file(source_path)),
        Evidence(source="file", locator=output["file"], claim="被调查的分谱 PDF", digest=digest_file(batch_dir / output["file"])),
    ]
    return ToolResult(result=result, artifacts=artifacts, evidence=evidence)


# --------------------------------------------------------------------------- #
# 参数与注册


VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "batch_id": {"type": "string"},
        "batch": {"type": "string", "format": "existing_dir"},
        "part": {"type": "string"},
    },
    "required": ["part"],
    "additionalProperties": False,
}

DIFF_SCHEMA = {
    "type": "object",
    "properties": {
        "batch_id": {"type": "string"},
        "batch": {"type": "string", "format": "existing_dir"},
        "part": {"type": "string"},
        "a": {"type": "string"},
        "b": {"type": "string"},
    },
    "required": ["part", "a", "b"],
    "additionalProperties": False,
}

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "batch_id": {"type": "string"},
        "batch": {"type": "string", "format": "existing_dir"},
        "part": {"type": "string"},
        "bundle": {"type": "string"},
    },
    "required": [],
    "additionalProperties": False,
}

INVESTIGATE_SCHEMA = {
    "type": "object",
    "properties": {
        "batch_id": {"type": "string"},
        "batch": {"type": "string", "format": "existing_dir"},
        "part": {"type": "string"},
        "finding_index": {"type": "integer", "minimum": 0},
        "page": {"type": "integer", "minimum": 1},
        "source": {"type": "string", "format": "existing_file"},
    },
    "required": ["part", "finding_index"],
    "additionalProperties": False,
}

SPECS = (
    ToolSpec(
        name="verify_output",
        version="0.2",
        kind="read",
        description="独立验证交付 PDF：可打开、页数/纸张/空白页与 manifest 一致；不依赖渲染器。",
        input_schema=VERIFY_SCHEMA,
        handler=_verify_output,
        operator_only=True,
    ),
    ToolSpec(
        name="diff_candidates",
        version="0.2",
        kind="read",
        description="逐页对照两个候选/初版：文件摘要、页级像素差异、layout 与指标差异（ε 口径）。",
        input_schema=DIFF_SCHEMA,
        handler=_diff_candidates,
        operator_only=True,
    ),
    ToolSpec(
        name="audit_delivery",
        version="0.2",
        kind="read",
        description="审计交付包：manifest / SHA256SUMS / reviewed 三态一致，PDF 与包内成员一致。",
        input_schema=AUDIT_SCHEMA,
        handler=_audit_delivery,
        operator_only=True,
    ),
    ToolSpec(
        name="investigate",
        version="0.2",
        kind="read",
        description="调查一条疑点：绑定源谱、重放并出具报告、相邻页图与证据链；写在会话 tmp。",
        input_schema=INVESTIGATE_SCHEMA,
        handler=_investigate,
        operator_only=True,
    ),
)


def _batch_dir(ctx: ToolContext, params: dict) -> Path:
    """解析 batch/batch_id，返回批次目录。"""

    if params.get("batch_id"):
        from ..runtime.workspace import CaseStore

        store = CaseStore(ctx.session)
        _, batch_dir, _ = store.get_batch(str(params["batch_id"]))
        return batch_dir
    if params.get("batch"):
        batch_dir = Path(str(params["batch"])).expanduser().resolve()
        if not batch_dir.is_dir():
            raise ValueError(f"批次目录不存在：{batch_dir}")
        return batch_dir
    raise ValueError("必须提供 batch（批次目录）或 batch_id（会话句柄）")


def _batch(ctx: ToolContext, params: dict):
    """解析 batch/batch_id + part，返回 (batch_dir, manifest, score, output)。"""
    if params.get("batch_id"):
        from ..runtime.workspace import CaseStore

        store = CaseStore(ctx.session)
        _, batch_dir, _ = store.get_batch(str(params["batch_id"]))
    elif params.get("batch"):
        batch_dir = Path(str(params["batch"])).expanduser().resolve()
        if not batch_dir.is_dir():
            raise ValueError(f"批次目录不存在：{batch_dir}")
    else:
        raise ValueError("必须提供 batch（批次目录）或 batch_id（会话句柄）")
    return load_batch_part(batch_dir, params["part"])
