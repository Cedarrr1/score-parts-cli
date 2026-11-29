"""Replay a session journal and require byte-stable read-only receipts.

W1 has no write tools, so session state must be identical before and after
replay.  The report is deliberately blunt: every mismatch names the envelope
field that drifted, and every artifact is re-hashed from disk.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..contracts.envelope import Envelope, digest_file
from .session import Session

if TYPE_CHECKING:  # pragma: no cover
    from ..tools._registry import Registry

_UNSTABLE = {"duration_ms", "created_at"}


def _diff(expected: dict[str, Any], actual: dict[str, Any]) -> dict[str, dict[str, Any]]:
    keys = sorted((set(expected) | set(actual)) - _UNSTABLE)
    return {
        key: {"expected": expected.get(key), "actual": actual.get(key)}
        for key in keys
        if expected.get(key) != actual.get(key)
    }


def replay_session(session: Session, registry: "Registry | None" = None) -> dict[str, Any]:
    if registry is None:
        from ..tools._registry import build_default_registry

        registry = build_default_registry()
    initial = session.initial_state()
    current_state = initial
    records = session.read_journal()
    mismatches: list[dict[str, Any]] = []
    artifact_failures: list[dict[str, Any]] = []
    receipt_failures: list[dict[str, Any]] = []
    matched = 0

    for record in records:
        expected = Envelope.from_dict(record)
        receipt_path = session.receipt_path(expected)
        if not receipt_path.is_file():
            receipt_failures.append({"seq": expected.seq, "tool": expected.tool,
                                     "reason": "receipt 文件缺失"})
        else:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if receipt != record:
                receipt_failures.append({"seq": expected.seq, "tool": expected.tool,
                                         "reason": "receipt 与 journal 不一致"})

        for artifact in expected.artifacts:
            path = Path(artifact.path)
            if not path.is_file():
                artifact_failures.append({"seq": expected.seq, "path": artifact.path,
                                          "reason": "文件缺失"})
            elif digest_file(path) != artifact.sha256:
                artifact_failures.append({"seq": expected.seq, "path": artifact.path,
                                          "reason": "sha256 不一致"})

        replayed = registry.call(
            expected.tool,
            expected.params,
            session=None,
            session_id=session.session_id,
            seq=expected.seq,
            state=current_state,
            actor="operator",
            persist=False,
        )
        if replayed.state_after_digest != replayed.state_before_digest:
            raise RuntimeError("W1 replay 不支持会改变状态的写工具；请等 W3 的状态推进实现")
        if replayed.stable_dict() == expected.stable_dict():
            matched += 1
        else:
            mismatches.append({
                "seq": expected.seq,
                "tool": expected.tool,
                "params_digest": expected.params_digest,
                "diff": _diff(expected.stable_dict(), replayed.stable_dict()),
            })

    total = len(records)
    return {
        "session_id": session.session_id,
        "session_dir": str(session.root),
        "records": total,
        "matched": matched,
        "mismatches": mismatches,
        "artifact_failures": artifact_failures,
        "receipt_failures": receipt_failures,
        "initial_state_digest": initial.digest(),
        "final_state_digest": session.current_state_digest(),
        "state_unchanged": session.current_state_digest() == initial.digest(),
        "consistent": total > 0 and matched == total
        and not mismatches and not artifact_failures and not receipt_failures,
    }
