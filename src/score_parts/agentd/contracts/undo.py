"""C5 contract: write tools must ship a rollback record.

W1 registers no write tools, but the record shape is frozen now so W3 cannot
quietly invent a weaker one.  A rollback record pins the files that existed
before the write (`.bak` path + original sha256) and the envelope ids that the
undo will reference.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from .envelope import ContractError, digest_json, require_hex


@dataclass(frozen=True)
class RestoreItem:
    path: str
    sha256: str
    backup: str

    def __post_init__(self) -> None:
        for name in ("path", "backup"):
            if not str(getattr(self, name)).strip():
                raise ContractError(f"restore.{name} 不能为空")
        require_hex(self.sha256, field_name="restore.sha256")

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "sha256": self.sha256, "backup": self.backup}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RestoreItem":
        return cls(path=str(data["path"]), sha256=str(data["sha256"]), backup=str(data["backup"]))


@dataclass(frozen=True)
class RollbackRecord:
    token: str
    tool: str
    session_id: str
    state_before_digest: str
    state_after_digest: str
    restores: tuple[RestoreItem, ...] = ()
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.token or not self.tool or not self.session_id:
            raise ContractError("rollback.token/tool/session_id 不能为空")
        for name in ("state_before_digest", "state_after_digest"):
            require_hex(getattr(self, name), field_name=name)
        if not self.created_at:
            object.__setattr__(self, "created_at", datetime.now(timezone.utc).isoformat(timespec="milliseconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "tool": self.tool,
            "session_id": self.session_id,
            "state_before_digest": self.state_before_digest,
            "state_after_digest": self.state_after_digest,
            "restores": [item.to_dict() for item in self.restores],
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RollbackRecord":
        return cls(
            token=str(data["token"]),
            tool=str(data["tool"]),
            session_id=str(data["session_id"]),
            state_before_digest=str(data["state_before_digest"]),
            state_after_digest=str(data["state_after_digest"]),
            restores=tuple(RestoreItem.from_dict(item) for item in data.get("restores", [])),
            created_at=str(data.get("created_at", "")),
        )

    def fingerprint(self) -> str:
        return digest_json(self.to_dict())


def new_rollback(tool: str, session_id: str, state_before_digest: str,
                 state_after_digest: str, restores: Iterable[RestoreItem] = ()) -> RollbackRecord:
    token = digest_json({
        "tool": tool,
        "session_id": session_id,
        "state_before_digest": state_before_digest,
        "state_after_digest": state_after_digest,
    })[:32]
    return RollbackRecord(
        token=f"undo-{token}",
        tool=tool,
        session_id=session_id,
        state_before_digest=state_before_digest,
        state_after_digest=state_after_digest,
        restores=tuple(restores),
    )
