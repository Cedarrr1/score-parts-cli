"""``agentctl`` — offline, replayable command line for the delivery kernel.

No model calls, no network.  Every command that touches a tool appends one
receipt to the session journal, so any later ``agentctl replay`` must
reproduce it byte-for-byte (except duration/timestamp).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from score_parts import batch as batch_module

from .contracts import approval
from .contracts.envelope import ContractError
from .tools._registry import Registry, ToolError, build_default_registry
from .runtime.replay import replay_session
from .runtime.session import Session, SessionError


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _open(args: argparse.Namespace, *, create: bool = False) -> Session:
    return Session(args.session, create=create, case_id=getattr(args, "case", None))


def _call(
    registry: Registry,
    session: Session,
    name: str,
    params: dict[str, Any],
    *,
    actor: str = "operator",
    approval_token: str | None = None,
    expected_state: str | None = None,
) -> int:
    envelope = registry.call(
        name,
        params,
        session=session,
        actor=actor,
        approval_token=approval_token,
        expected_state=expected_state,
    )
    _dump(envelope.to_dict())
    return 0 if envelope.ok else 1



def _add_batch_args(parser: argparse.ArgumentParser, *, require_part: bool = True) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--batch", type=Path, help="批次目录（manifest.json 所在）")
    group.add_argument("--batch-id", default=None, help="会话内批次句柄（CaseStore）")
    parser.add_argument("--part", required=require_part, default=None,
                        help="声部 id / 名称 / PDF 文件名")
    parser.add_argument("--session", required=True, type=Path, help="会话目录（只读工具也会写回执）")

def _common_write(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--session", required=True, type=Path)
    parser.add_argument("--actor", default="operator", choices=("operator", "agent"))
    parser.add_argument("--expect-state", default=None,
                        help="写入前要求的状态摘要（乐观锁）；不传则不强制")


def _cmd_tools(args: argparse.Namespace) -> int:
    _dump(build_default_registry().describe())
    return 0


def _cmd_session(args: argparse.Namespace) -> int:
    session = _open(args, create=args.create)
    _dump({
        "session_id": session.session_id,
        "session_dir": str(session.root),
        "case_id": session.case_id,
        "seq": session.seq,
        "state_digest": session.current_state_digest(),
        "journal_records": len(session.read_journal()),
    })
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "inspect_score", {"file": args.file})


def _cmd_boundaries(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {"batch": args.batch, "source": args.source, "part": args.part}
    if args.page is not None:
        params["page"] = args.page
    return _call(build_default_registry(), _open(args), "analyze_boundaries", params)


def _cmd_check(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "check_layout",
                 {"batch": args.batch, "part": args.part})


def _cmd_journal(args: argparse.Namespace) -> int:
    session = _open(args, create=False)
    records = session.read_journal()
    if args.limit:
        records = records[-args.limit:]
    _dump([
        {
            "seq": record["seq"],
            "tool": record["tool"],
            "ok": record["ok"],
            "duration_ms": record["duration_ms"],
            "warnings": record["warnings"],
            "error": record["error"],
        }
        for record in records
    ])
    return 0


def _cmd_receipt(args: argparse.Namespace) -> int:
    session = _open(args, create=False)
    matches = [record for record in session.read_journal() if record["seq"] == args.seq]
    if not matches:
        print(f"没有 seq={args.seq} 的回执", file=sys.stderr)
        return 1
    _dump(matches[0])
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    session = _open(args, create=False)
    report = replay_session(session)
    _dump(report)
    return 0 if report["consistent"] else 1


def _cmd_checkup(args: argparse.Namespace) -> int:
    """Offline full checkup: inspect source, check every output, analyze boundaries."""

    registry = build_default_registry()
    session = _open(args, create=True)
    params_source = {"file": args.source}
    inspected = registry.call("inspect_score", params_source, session=session)
    envelopes = [inspected]
    if not inspected.ok:
        _dump({"ok": False, "envelopes": envelopes, "summary": {"reason": "inspect_score 失败"}})
        return 1

    batch_dir = Path(args.batch).expanduser().resolve()
    manifest = batch_module.read_manifest(batch_dir)
    outputs = [
        (score, output)
        for score in manifest.get("scores", [])
        for output in score.get("outputs", [])
    ]
    if not outputs:
        _dump({"ok": False, "envelopes": envelopes, "summary": {"reason": "批次没有分谱"}})
        return 1

    checks: list[dict[str, Any]] = []
    for _score, output in outputs:
        part_ref = str(output.get("id") or output.get("name"))
        checked = registry.call("check_layout", {"batch": str(batch_dir), "part": part_ref},
                                session=session)
        envelopes.append(checked)
        boundary = registry.call("analyze_boundaries",
                                 {"batch": str(batch_dir), "source": args.source, "part": part_ref},
                                 session=session)
        envelopes.append(boundary)
        checks.append({
            "part": part_ref,
            "check_ok": checked.ok,
            "pages": checked.result.get("pages") if checked.ok else None,
            "findings": checked.result.get("finding_counts") if checked.ok else None,
            "boundary_ok": boundary.ok,
            "boundary_summary": boundary.result.get("summary") if boundary.ok else None,
        })

    ok = all(item.ok for item in envelopes)
    totals = {"verified": 0, "none": 0, "unknown": 0}
    for item in checks:
        summary = item.get("boundary_summary") or {}
        for key in totals:
            totals[key] += int(summary.get(key, 0))
    result = {
        "ok": ok,
        "session": str(session.root),
        "records": len(envelopes),
        "parts": checks,
        "boundary_totals": totals,
        "envelopes": [
            {"seq": item.seq, "tool": item.tool, "ok": item.ok,
             "duration_ms": item.duration_ms, "warnings": list(item.warnings)}
            for item in envelopes
        ],
    }
    _dump(result)
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# W2/W3 write + approve commands
# ---------------------------------------------------------------------------

def _cmd_import(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {"source": args.source}
    if args.score_id:
        params["score_id"] = args.score_id
    return _call(build_default_registry(), _open(args), "import_score", params,
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_extract(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {"score_id": args.score_id}
    if args.scale is not None:
        params["scale"] = args.scale
    if args.part:
        params["parts"] = args.part
    return _call(build_default_registry(), _open(args), "extract_parts", params,
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_first_layout(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "first_layout", {"batch_id": args.batch_id},
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_render(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {
        "batch_id": args.batch_id,
        "part": args.part,
        "page": args.page,
        "break_before": args.break_before,
    }
    if args.scale is not None:
        params["scale"] = args.scale
    if args.margin_mm is not None:
        params["margin_mm"] = args.margin_mm
    if args.spacing_system is not None:
        params["spacing_system"] = args.spacing_system
    return _call(build_default_registry(), _open(args), "render_candidate", params,
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_discard(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "discard_candidate",
                 {"batch_id": args.batch_id, "part": args.part},
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_revert(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "revert", {"undo_token": args.undo_token},
                 actor=args.actor, expected_state=args.expect_state)


def _cmd_adopt(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "adopt_candidate",
                 {"batch_id": args.batch_id, "part": args.part},
                 actor="operator", approval_token=args.approval_token)


def _cmd_bundle(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "bundle_delivery",
                 {"batch_id": args.batch_id},
                 actor="operator", approval_token=args.approval_token)


def _cmd_approve_token(args: argparse.Namespace) -> int:
    session = _open(args, create=False)
    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as error:
        print(f"agentctl: --params 不是合法 JSON: {error}", file=sys.stderr)
        return 2
    if not isinstance(params, dict):
        print("agentctl: --params 必须是 JSON 对象", file=sys.stderr)
        return 2
    token = approval.issue_token(
        session.approval_key,
        scope=args.scope,
        params=params,
        actor=args.actor,
        ttl_seconds=args.ttl,
    )
    _dump({
        "scope": token.scope,
        "actor": token.actor,
        "params_digest": token.params_digest,
        "expires_at": token.expires_at,
        "token": token.token,
    })
    return 0



def _batch_params(args: argparse.Namespace, **extra: Any) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if getattr(args, "part", None):
        params["part"] = args.part
    if getattr(args, "batch", None):
        params["batch"] = str(args.batch)
    if getattr(args, "batch_id", None):
        params["batch_id"] = args.batch_id
    params.update({key: value for key, value in extra.items() if value is not None})
    return params


def _cmd_verify(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "verify_output", _batch_params(args))


def _cmd_diff(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "diff_candidates",
                 _batch_params(args, a=args.a, b=args.b))


def _cmd_audit(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "audit_delivery",
                 _batch_params(args, bundle=args.bundle))


def _cmd_investigate(args: argparse.Namespace) -> int:
    return _call(build_default_registry(), _open(args), "investigate",
                 _batch_params(args, finding_index=args.finding_index,
                               page=args.page, source=args.source))

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentctl",
        description="离线可回放的乐谱交付内核（W1 只读 + W2 写 + W3 审批/回滚）",
    )
    parser.add_argument("--version", action="version", version="agentd 0.2.0")
    sub = parser.add_subparsers(dest="command", required=True)

    tools = sub.add_parser("tools", help="列出工具与可用状态")
    tools.set_defaults(func=_cmd_tools)

    session = sub.add_parser("session", help="查看或创建会话")
    session.add_argument("--session", required=True, type=Path)
    session.add_argument("--case", default=None)
    session.add_argument("--create", action="store_true", help="不存在时创建")
    session.set_defaults(func=_cmd_session)

    inspect = sub.add_parser("inspect", help="只读解析总谱")
    inspect.add_argument("--session", required=True, type=Path)
    inspect.add_argument("--file", required=True)
    inspect.set_defaults(func=_cmd_inspect)

    boundaries = sub.add_parser("boundaries", help="只读分析某声部页界与共同休止")
    boundaries.add_argument("--session", required=True, type=Path)
    boundaries.add_argument("--batch", required=True)
    boundaries.add_argument("--source", required=True)
    boundaries.add_argument("--part", required=True)
    boundaries.add_argument("--page", type=int, default=None)
    boundaries.set_defaults(func=_cmd_boundaries)

    check = sub.add_parser("check", help="只读检查已生成分谱 PDF")
    check.add_argument("--session", required=True, type=Path)
    check.add_argument("--batch", required=True)
    check.add_argument("--part", required=True)
    check.set_defaults(func=_cmd_check)

    checkup = sub.add_parser("checkup", help="离线完整体检：解析总谱 + 检查所有分谱 + 页界分析")
    checkup.add_argument("--session", required=True, type=Path)
    checkup.add_argument("--batch", required=True)
    checkup.add_argument("--source", required=True)
    checkup.set_defaults(func=_cmd_checkup)

    journal = sub.add_parser("journal", help="查看回执日志摘要")
    journal.add_argument("--session", required=True, type=Path)
    journal.add_argument("--limit", type=int, default=0)
    journal.set_defaults(func=_cmd_journal)

    receipt = sub.add_parser("receipt", help="按 seq 查看单个回执")
    receipt.add_argument("--session", required=True, type=Path)
    receipt.add_argument("--seq", required=True, type=int)
    receipt.set_defaults(func=_cmd_receipt)

    replay = sub.add_parser("replay", help="回放会话并校验逐字节一致性")
    replay.add_argument("--session", required=True, type=Path)
    replay.set_defaults(func=_cmd_replay)

    import_cmd = sub.add_parser("import", help="把总谱复制进会话（写）")
    _common_write(import_cmd)
    import_cmd.add_argument("--source", required=True)
    import_cmd.add_argument("--score-id", default=None)
    import_cmd.set_defaults(func=_cmd_import)

    extract = sub.add_parser("extract", help="从会话内总谱导出分谱批次（写）")
    _common_write(extract)
    extract.add_argument("--score-id", required=True)
    extract.add_argument("--scale", type=int, default=None)
    extract.add_argument("--part", action="append", default=None)
    extract.set_defaults(func=_cmd_extract)

    first = sub.add_parser("first-layout", help="补做规则首排（写）")
    _common_write(first)
    first.add_argument("--batch-id", required=True)
    first.set_defaults(func=_cmd_first_layout)

    render = sub.add_parser("render", help="按显式页界渲染候选（写）")
    _common_write(render)
    render.add_argument("--batch-id", required=True)
    render.add_argument("--part", required=True)
    render.add_argument("--page", type=int, required=True)
    render.add_argument("--break-before", type=int, required=True)
    render.add_argument("--scale", type=int, default=None)
    render.add_argument("--margin-mm", type=int, default=None)
    render.add_argument("--spacing-system", type=int, default=None)
    render.set_defaults(func=_cmd_render)

    discard = sub.add_parser("discard", help="归档候选（写）")
    _common_write(discard)
    discard.add_argument("--batch-id", required=True)
    discard.add_argument("--part", required=True)
    discard.set_defaults(func=_cmd_discard)

    revert = sub.add_parser("revert", help="按 undo_token 回滚一次写入（写）")
    _common_write(revert)
    revert.add_argument("--undo-token", required=True)
    revert.set_defaults(func=_cmd_revert)

    approve = sub.add_parser("approve-token", help="为一次审批操作签发一次性令牌")
    approve.add_argument("--session", required=True, type=Path)
    approve.add_argument("--scope", required=True)
    approve.add_argument("--params", required=True, help="与工具调用完全一致的 JSON 参数")
    approve.add_argument("--actor", default="operator")
    approve.add_argument("--ttl", type=int, default=approval.DEFAULT_TTL_SECONDS)
    approve.set_defaults(func=_cmd_approve_token)

    adopt = sub.add_parser("adopt", help="人工签批后采用候选（approve）")
    adopt.add_argument("--session", required=True, type=Path)
    adopt.add_argument("--batch-id", required=True)
    adopt.add_argument("--part", required=True)
    adopt.add_argument("--approval-token", required=True)
    adopt.set_defaults(func=_cmd_adopt)

    bundle = sub.add_parser("bundle", help="人工签批后打包交付（approve）")
    bundle.add_argument("--session", required=True, type=Path)
    bundle.add_argument("--batch-id", required=True)
    bundle.add_argument("--approval-token", required=True)
    bundle.set_defaults(func=_cmd_bundle)

    verify = sub.add_parser("verify", help="独立验证交付 PDF（只读）")
    _add_batch_args(verify)
    verify.set_defaults(func=_cmd_verify)

    diff = sub.add_parser("diff", help="逐页对照两个候选/初版（只读）")
    _add_batch_args(diff)
    diff.add_argument("--a", required=True, help="initial | current | candidate | discarded:<id>")
    diff.add_argument("--b", required=True)
    diff.set_defaults(func=_cmd_diff)

    audit = sub.add_parser("audit", help="审计交付包三态一致（只读）")
    _add_batch_args(audit, require_part=False)
    audit.add_argument("--bundle", default=None, help="指定包内 zip；默认最新 delivery*.zip")
    audit.set_defaults(func=_cmd_audit)

    investigate_cmd = sub.add_parser("investigate", help="调查一条疑点并出具证据链（只读）")
    _add_batch_args(investigate_cmd)
    investigate_cmd.add_argument("--finding-index", required=True, type=int)
    investigate_cmd.add_argument("--page", type=int, default=None)
    investigate_cmd.add_argument("--source", type=Path, default=None, help="源谱路径（会话未导入时）")
    investigate_cmd.set_defaults(func=_cmd_investigate)


    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ContractError, ToolError, SessionError) as error:
        print(f"agentctl: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
