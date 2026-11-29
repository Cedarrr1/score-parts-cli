"""C2 contract: deterministic state snapshots and optimistic expectations.

A snapshot is the set of files a session owns (relative POSIX path -> sha256)
plus an explicit case id.  It contains no timestamps and no ordering, so two
identical file trees always produce the same digest.  Write tools must pass
``expected_state`` and the gateway refuses a stale one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .envelope import ContractError, digest_json, digest_file, require_hex


def _normalize_rel(path: str) -> str:
    text = str(path).replace("\\", "/").strip()
    if not text or text.startswith("/") or any(part in {"", ".", ".."} for part in text.split("/")):
        raise ContractError(f"状态路径必须是安全的相对路径: {path!r}")
    return text


@dataclass(frozen=True)
class StateSnapshot:
    """A reproducible view of the session-owned files."""

    case_id: str | None = None
    files: Mapping[str, str] = field(default_factory=dict)
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized: dict[str, str] = {}
        for path, digest in self.files.items():
            key = _normalize_rel(path)
            require_hex(str(digest), field_name=f"state.files[{key}]")
            normalized[key] = str(digest)
        object.__setattr__(self, "files", dict(sorted(normalized.items())))

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "files": dict(self.files),
            "extra": dict(self.extra),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StateSnapshot":
        return cls(
            case_id=data.get("case_id"),
            files=dict(data.get("files", {})),
            extra=dict(data.get("extra", {})),
        )

    @classmethod
    def empty(cls, case_id: str | None = None) -> "StateSnapshot":
        return cls(case_id=case_id)

    def digest(self) -> str:
        return digest_json(self.to_dict())

    def changed_files(self, other: "StateSnapshot") -> dict[str, str]:
        """Return path -> 'added'|'removed'|'changed' from this to other."""

        changed: dict[str, str] = {}
        for path in sorted(set(self.files) | set(other.files)):
            before = self.files.get(path)
            after = other.files.get(path)
            if before == after:
                continue
            if before is None:
                changed[path] = "added"
            elif after is None:
                changed[path] = "removed"
            else:
                changed[path] = "changed"
        return changed


def snapshot_files(root) -> dict[str, str]:
    """Hash files under ``root`` except volatile session plumbing."""

    from pathlib import Path

    base = Path(root)
    if not base.exists():
        return {}
    files: dict[str, str] = {}
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        if rel in {"session.json", "journal.jsonl", "approvals.jsonl"} or rel.startswith(
            ("receipts/", "tmp/", "backups/", "rollbacks/")
        ):
            continue
        files[rel] = digest_file(path)
    return files


def expected_state_digest(expected: StateSnapshot | str | None) -> str | None:
    if expected is None:
        return None
    if isinstance(expected, StateSnapshot):
        return expected.digest()
    require_hex(expected, field_name="expected_state")
    return expected
