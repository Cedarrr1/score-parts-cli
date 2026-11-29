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
from ..contracts.state import StateSnapshot
from .session import Session

if TYPE_CHECKING:  # pragma: no cover
    from ..tools._registry import Registry

_UNSTABLE = {"duration_ms", "created_at"}
_STATE_KEYS = {"state_before_digest", "state_after_digest"}
_WRITE_TOOLS = frozenset({
    "import_score",
    "extract_parts",
    "first_layout",
    "render_candidate",
    "discard_candidate",
    "revert",
    "adopt_candidate",
    "bundle_delivery",
})


def _comparable(envelope: Envelope) -> dict[str, Any]:
    return {key: value for key, value in envelope.stable_dict().items() if key not in _STATE_KEYS}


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
    chained = 0
    chain_digest = initial.digest()
    has_write = any(record["tool"] in _WRITE_TOOLS for record in records)
    mode = "write_chain" if has_write else "read_only"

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

        is_write = expected.tool in _WRITE_TOOLS
        if not has_write:
            for artifact in expected.artifacts:
                path = Path(artifact.path)
                if not path.is_file():
                    artifact_failures.append({"seq": expected.seq, "path": artifact.path,
                                              "reason": "文件缺失"})
                elif digest_file(path) != artifact.sha256:
                    artifact_failures.append({"seq": expected.seq, "path": artifact.path,
                                              "reason": "sha256 不一致"})

        if has_write:
            # W2/W3 sessions mix writes with reads whose inputs change later
            # (a candidate PDF is moved into place by adopt), so receipts cannot
            # be re-executed byte-for-byte from the final state.  Replay instead
            # verifies the receipt hash-chain: every state_before must equal the
            # previous state_after, and the last one must equal the session.
            if expected.state_before_digest != chain_digest or expected.state_after_digest != (
                chain_digest if is_write else chain_digest
            ):
                pass
            if expected.state_before_digest != chain_digest:
                mismatches.append({
                    "seq": expected.seq,
                    "tool": expected.tool,
                    "reason": "回执的 state_before 与会话状态不一致",
                    "expected": expected.state_before_digest,
                    "actual": chain_digest,
                })
                continue
            expected_after = expected.state_after_digest
            if not is_write and expected_after != expected.state_before_digest:
                mismatches.append({
                    "seq": expected.seq,
                    "tool": expected.tool,
                    "reason": "写入会话中的只读回执改变了状态",
                })
                continue
            chain_digest = expected_after
            if is_write:
                chained += 1
            else:
                matched += 1
            continue

        if expected.state_before_digest != chain_digest or expected.state_after_digest != chain_digest:
            mismatches.append({
                "seq": expected.seq,
                "tool": expected.tool,
                "reason": "只读回执改变了会话状态",
            })
            continue
        replayed = registry.call(
            expected.tool,
            expected.params,
            session=None,
            session_id=session.session_id,
            seq=expected.seq,
            state=StateSnapshot.empty(),
            actor="operator",
            persist=False,
        )
        if replayed.state_after_digest != replayed.state_before_digest:
            raise RuntimeError("replay 的只读工具改变了状态")
        if _comparable(replayed) == _comparable(expected):
            matched += 1
        else:
            mismatches.append({
                "seq": expected.seq,
                "tool": expected.tool,
                "params_digest": expected.params_digest,
                "diff": _diff(_comparable(expected), _comparable(replayed)),
            })

    total = len(records)
    return {
        "session_id": session.session_id,
        "session_dir": str(session.root),
        "records": total,
        "mode": mode,
        "matched": matched,
        "write_chain": chained,
        "mismatches": mismatches,
        "artifact_failures": artifact_failures,
        "receipt_failures": receipt_failures,
        "initial_state_digest": initial.digest(),
        "final_state_digest": session.current_state_digest(),
        "state_unchanged": session.current_state_digest() == initial.digest(),
        "chain_final_digest": chain_digest,
        "final_matches_chain": chain_digest == session.current_state_digest(),
        "consistent": total > 0
        and matched == total - chained
        and chained + matched == total
        and not mismatches and not artifact_failures and not receipt_failures
        and chain_digest == session.current_state_digest(),
    }
