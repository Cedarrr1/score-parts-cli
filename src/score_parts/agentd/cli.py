"""``agentctl`` — offline, replayable command line for the W1 kernel.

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

from .contracts.envelope import ContractError
from .tools._registry import Registry, ToolError, build_default_registry
from .runtime.replay import replay_session
from .runtime.session import Session, SessionError


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _open(args: argparse.Namespace, *, create: bool = False) -> Session:
    return Session(args.session, create=create, case_id=getattr(args, "case", None))


def _call(registry: Registry, session: Session, name: str, params: dict[str, Any]) -> int:
    envelope = registry.call(name, params, session=session)
    _dump(envelope.to_dict())
    return 0 if envelope.ok else 1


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentctl",
        description="离线可回放的乐谱交付内核（W1：只读工具 + 回执 + 回放）",
    )
    parser.add_argument("--version", action="version", version="agentd 0.1.0")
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
