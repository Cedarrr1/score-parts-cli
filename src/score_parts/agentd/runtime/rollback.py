"""C5 runtime: capture backups before a write and apply undo byte-for-byte.

A write tool opens a :class:`WriteTransaction` with the files it will modify and
the paths it will create.  The transaction copies each pre-existing file into
``<session>/backups/<undo-token>/`` before the handler runs; ``finish()`` then
pins the before/after state digests and writes a rollback record to
``<session>/rollbacks/<undo-token>.json``.  ``apply_undo`` restores every
backup (verifying sha256) and removes created paths, then renames the record to
``*.applied.json`` so a token can only be applied once.

Backups and rollback records are excluded from state snapshots: they are audit
plumbing, not case content.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..contracts.envelope import ContractError, UndoRef, digest_file
from ..contracts.undo import RestoreItem, RollbackRecord

NEW_MARKER = "@new"
STATE_UNKNOWN = "0" * 64


class RollbackError(ContractError):
    """A rollback record is missing, corrupt, or no longer applies."""


def _relative(session, path: Path) -> str:
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(session.root).as_posix()
    except ValueError as error:
        raise RollbackError(f"路径不在会话内，拒绝写入回滚记录: {path}") from error


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


@dataclass
class WriteTransaction:
    session: Any
    tool: str
    modify: list[Path]
    create: list[Path]
    token: str = ""
    restores: list[RestoreItem] | None = None
    state_before_digest: str = ""

    def __post_init__(self) -> None:
        self.token = f"undo-{secrets.token_hex(8)}"
        self.restores = []
        self.state_before_digest = self.session.current_state_digest()
        backup_root = self.session.backup_dir / self.token
        for path in self.modify:
            item = self._capture(path, backup_root)
            if item is not None:
                self.restores.append(item)
        for path in self.create:
            relative = _relative(self.session, path)
            target = self.session.root / relative
            if target.exists() and target.is_file():
                # A "create" path that already exists is really a modify.
                item = self._capture(target, backup_root)
                if item is not None:
                    self.restores.append(item)
                continue
            self.restores.append(RestoreItem(path=relative, sha256=STATE_UNKNOWN, backup=NEW_MARKER))

    def _capture(self, path: Path, backup_root: Path) -> RestoreItem | None:
        target = Path(path).resolve()
        if not target.exists():
            return None
        if not target.is_file():
            raise RollbackError(f"只能备份普通文件: {target}")
        try:
            relative = target.relative_to(self.session.root).as_posix()
            record_path = relative
        except ValueError:
            # A batch attached from the desktop lives outside the session; its
            # manifest/report still need byte-for-byte rollback, so the backup
            # goes under the session while the restore item keeps the absolute
            # path that ``apply_undo`` already understands.
            external = len([item for item in self.restores or [] if Path(item.path).is_absolute()])
            relative = f"external/{external:03d}/{target.name}"
            record_path = str(target)
        backup = backup_root / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(target, backup)
        original = digest_file(target)
        if digest_file(backup) != original:
            raise RollbackError(f"备份校验失败: {relative}")
        return RestoreItem(
            path=record_path,
            sha256=original,
            backup=backup.relative_to(self.session.root).as_posix(),
        )

    def add_created(self, path: Path) -> None:
        """Register a path created after construction (e.g. a temp dir name)."""

        assert self.restores is not None
        target = Path(path).resolve()
        try:
            relative = target.relative_to(self.session.root).as_posix()
        except ValueError:
            # External batch directories (the desktop's chosen output root) are
            # created outside the session; record the absolute path instead.
            absolute = str(target)
            if not any(item.path == absolute for item in self.restores):
                self.restores.append(
                    RestoreItem(path=absolute, sha256=STATE_UNKNOWN, backup=NEW_MARKER)
                )
            return
        if target.exists() and target.is_file():
            item = self._capture(target, self.session.backup_dir / self.token)
            if item is not None:
                self.restores.append(item)
            return
        if not any(item.path == relative for item in self.restores):
            self.restores.append(
                RestoreItem(path=relative, sha256=STATE_UNKNOWN, backup=NEW_MARKER)
            )

    def finish(self) -> UndoRef:
        assert self.restores is not None
        state_after = self.session.current_state_digest()
        record = RollbackRecord(
            token=self.token,
            tool=self.tool,
            session_id=self.session.session_id,
            state_before_digest=self.state_before_digest,
            state_after_digest=state_after,
            restores=tuple(self.restores),
        )
        self.session.rollback_dir.mkdir(parents=True, exist_ok=True)
        path = self.session.rollback_dir / f"{self.token}.json"
        path.write_text(
            json.dumps(record.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return UndoRef(token=self.token, restores=tuple(self.restores))


def list_undo_tokens(session) -> list[str]:
    directory = session.rollback_dir
    if not directory.exists():
        return []
    return sorted(path.stem for path in directory.glob("undo-*.json"))


def _record_path(session, token: str) -> Path:
    if not token or not str(token).startswith("undo-"):
        raise RollbackError(f"无效的 undo_token: {token!r}")
    return session.rollback_dir / f"{token}.json"


def apply_undo(session, token: str) -> tuple[list[dict[str, str]], RollbackRecord]:
    """Restore exactly the files captured by ``token``; verify every sha256."""

    path = _record_path(session, token)
    if not path.is_file():
        applied = session.rollback_dir / f"{token}.applied.json"
        if applied.is_file():
            raise RollbackError(f"回滚已应用过: {token}")
        raise RollbackError(f"找不到回滚记录: {token}")
    try:
        record = RollbackRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as error:
        raise RollbackError(f"回滚记录损坏: {error}") from error
    if record.session_id != session.session_id:
        raise RollbackError("回滚记录属于另一个会话")
    actions: list[dict[str, str]] = []
    for item in record.restores:
        if Path(item.path).is_absolute():
            target = Path(item.path)
        else:
            target = session.root / item.path
        if item.backup == NEW_MARKER:
            _remove(target)
            actions.append({"path": item.path, "action": "removed", "sha256": ""})
            continue
        backup = session.root / item.backup
        if not backup.is_file():
            raise RollbackError(f"备份文件丢失: {item.backup}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup, target)
        restored = digest_file(target)
        if restored != item.sha256:
            raise RollbackError(
                f"回滚后摘要不一致: {item.path} 期望 {item.sha256[:12]}… 实际 {restored[:12]}…"
            )
        actions.append({"path": item.path, "action": "restored", "sha256": restored})
    applied = session.rollback_dir / f"{token}.applied.json"
    payload = {
        "token": token,
        "tool": record.tool,
        "applied_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "restores": actions,
    }
    applied.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(path, applied)
    return actions, record


def verify_restores(session, record: RollbackRecord) -> list[dict[str, str]]:
    """Check that the recorded backups still match their original digests."""

    checks: list[dict[str, str]] = []
    for item in record.restores:
        if item.backup == NEW_MARKER:
            continue
        backup = session.root / item.backup
        actual = digest_file(backup) if backup.is_file() else ""
        checks.append({"path": item.path, "expected": item.sha256, "actual": actual})
        if actual != item.sha256:
            raise RollbackError(f"备份摘要不一致: {item.path}")
    return checks
