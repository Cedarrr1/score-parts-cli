"""Session storage: the filesystem is the only source of truth.

Layout::

    <session>/session.json      metadata + current state digest + initial state
    <session>/journal.jsonl     append-only envelopes, one per line
    <session>/receipts/0001-inspect_score.json
    <session>/tmp/              scratch space, never part of state

The journal is the replay source.  Every appended envelope is also written as
an individual receipt file so a human can inspect one call without parsing
the journal.
"""

from __future__ import annotations

import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..contracts.envelope import ContractError, Envelope
from ..contracts.state import StateSnapshot, snapshot_files

SESSION_FILE = "session.json"
JOURNAL_FILE = "journal.jsonl"
RECEIPT_DIR = "receipts"
TMP_DIR = "tmp"
BACKUP_DIR = "backups"
ROLLBACK_DIR = "rollbacks"
APPROVALS_FILE = "approvals.jsonl"
SESSION_FORMAT = 1


class SessionError(ContractError):
    """Session storage is missing, corrupt or stale."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Session:
    def __init__(self, root: str | Path, *, create: bool = False, case_id: str | None = None):
        self.root = Path(root).expanduser().resolve()
        self.meta_path = self.root / SESSION_FILE
        self.journal_path = self.root / JOURNAL_FILE
        self.receipt_dir = self.root / RECEIPT_DIR
        self.tmp_dir = self.root / TMP_DIR
        self.backup_dir = self.root / BACKUP_DIR
        self.rollback_dir = self.root / ROLLBACK_DIR
        self.approvals_path = self.root / APPROVALS_FILE
        if create and not self.meta_path.exists():
            self._create(case_id=case_id)
        if not self.meta_path.exists():
            raise SessionError(f"会话不存在: {self.meta_path}")
        self.data = self._load()

    # -- creation / loading -------------------------------------------
    def _create(self, *, case_id: str | None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        session_id = uuid.uuid4().hex
        initial = StateSnapshot.empty(case_id=case_id)
        data = {
            "format": SESSION_FORMAT,
            "session_id": session_id,
            "created_at": _now(),
            "updated_at": _now(),
            "case_id": case_id,
            "seq": 0,
            "initial_state": initial.to_dict(),
            "state_digest": initial.digest(),
            "agentd_version": "0.1.0",
            "approval_key": secrets.token_hex(32),
        }
        self._write_meta(data)
        self.journal_path.touch(exist_ok=True)
        self.receipt_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.rollback_dir.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise SessionError(f"session.json 无法读取: {error}") from error
        if data.get("format") != SESSION_FORMAT:
            raise SessionError(f"不支持的会话格式: {data.get('format')}")
        for key in ("session_id", "seq", "initial_state", "state_digest", "case_id"):
            if key not in data:
                raise SessionError(f"session.json 缺少字段: {key}")
        return data

    def _write_meta(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.meta_path.with_name(self.meta_path.name + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.meta_path)

    # -- identity ------------------------------------------------------
    @property
    def session_id(self) -> str:
        return str(self.data["session_id"])

    @property
    def approval_key(self) -> str:
        """Per-session HMAC secret; created lazily for older W1 sessions."""

        key = self.data.get("approval_key")
        if not key:
            key = secrets.token_hex(32)
            self.data["approval_key"] = key
            self._write_meta(self.data)
        return str(key)

    @property
    def case_id(self) -> str | None:
        return self.data.get("case_id")

    @property
    def seq(self) -> int:
        return int(self.data["seq"])

    def next_seq(self) -> int:
        return self.seq + 1

    # -- state ---------------------------------------------------------
    def state(self) -> StateSnapshot:
        return StateSnapshot(
            case_id=self.case_id,
            files=snapshot_files(self.root),
            extra=self.data.get("extra", {}),
        )

    def initial_state(self) -> StateSnapshot:
        return StateSnapshot.from_dict(self.data["initial_state"])

    def current_state_digest(self) -> str:
        return self.state().digest()

    def assert_expected_state(self, expected: StateSnapshot | str | None) -> None:
        if expected is None:
            return
        wanted = expected.digest() if isinstance(expected, StateSnapshot) else str(expected)
        actual = self.current_state_digest()
        if actual != wanted:
            raise SessionError(
                f"状态已变化：期望 {wanted[:16]}…，实际 {actual[:16]}…；请重新读取状态后再写"
            )

    # -- journal -------------------------------------------------------
    def append(self, envelope: Envelope) -> None:
        if not isinstance(envelope, Envelope):
            raise SessionError("只能追加 Envelope 回执")
        if envelope.session_id != self.session_id:
            raise SessionError("envelope.session_id 与会话不一致")
        if envelope.seq != self.next_seq():
            raise SessionError(
                f"envelope.seq={envelope.seq} 与会话下一序号 {self.next_seq()} 不一致"
            )
        self.receipt_dir.mkdir(parents=True, exist_ok=True)
        payload = envelope.to_dict()
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        receipt = self.receipt_dir / f"{envelope.seq:04d}-{envelope.tool}.json"
        receipt.write_text(text + "\n", encoding="utf-8")
        with self.journal_path.open("a", encoding="utf-8") as stream:
            stream.write(text + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.data["seq"] = envelope.seq
        self.data["state_digest"] = envelope.state_after_digest
        self.data["updated_at"] = _now()
        self._write_meta(self.data)

    def read_journal(self) -> list[dict[str, Any]]:
        if not self.journal_path.exists():
            return []
        records: list[dict[str, Any]] = []
        for number, line in enumerate(self.journal_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise SessionError(f"journal 第 {number} 行不是 JSON: {error}") from error
        return records

    def receipt_path(self, envelope: Envelope) -> Path:
        return self.receipt_dir / f"{envelope.seq:04d}-{envelope.tool}.json"

    # -- read-only replay helpers -------------------------------------
    def copy_initial_state(self) -> StateSnapshot:
        return self.initial_state()
