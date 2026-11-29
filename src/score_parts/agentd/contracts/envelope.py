"""C1 contract: one immutable receipt (envelope) per tool call.

Every call returns the same shape.  A receipt is the only thing later code
may trust: if it is not in the envelope, it did not happen.

Design notes
------------
* ``params_digest`` binds the tool name, tool version and normalized params.
  It is the identity of "what was asked".
* ``result_digest`` binds the canonical result.  Replay compares it instead
  of trusting logs.
* ``state_before_digest`` / ``state_after_digest`` make state drift visible.
* ``artifacts`` are files with sha256 + byte size.  ``evidence`` items need a
  source, a locator, a claim and a digest: no unsourced statement is allowed.
* ``duration_ms`` and ``created_at`` are volatile and excluded from
  ``stable_dict()``; everything else must reproduce byte-for-byte.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ENVELOPE_VERSION = "1.0"
_HEX = re.compile(r"^[0-9a-f]{64}$")


class ContractError(ValueError):
    """A contract was violated (bad envelope, bad params, bad artifact)."""


def canonical_json(value: Any) -> str:
    """Stable JSON used for all digests and for replay comparison."""

    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:  # pragma: no cover - defensive
        raise ContractError(f"值不可规范化: {error}") from error


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_json(value: Any) -> str:
    return sha256_hex(canonical_json(value).encode("utf-8"))


def digest_file(path: str | Path, *, chunk_size: int = 1 << 20) -> str:
    path = Path(path)
    if not path.is_file():
        raise ContractError(f"文件不存在: {path}")
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def require_hex(value: str, *, field_name: str) -> str:
    if not isinstance(value, str) or not _HEX.match(value):
        raise ContractError(f"{field_name} 必须是 64 位小写 sha256")
    return value


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class Artifact:
    """A file produced (or consumed) by a tool, pinned by hash and size."""

    path: str
    sha256: str
    bytes: int
    role: str = "output"

    def __post_init__(self) -> None:
        if not self.path:
            raise ContractError("artifact.path 不能为空")
        require_hex(self.sha256, field_name="artifact.sha256")
        if type(self.bytes) is not int or self.bytes < 0:
            raise ContractError("artifact.bytes 必须是非负整数")

    @classmethod
    def from_path(cls, path: str | Path, *, role: str = "output") -> "Artifact":
        resolved = Path(path).resolve()
        if not resolved.is_file():
            raise ContractError(f"artifact 不是文件: {resolved}")
        return cls(
            path=str(resolved),
            sha256=digest_file(resolved),
            bytes=resolved.stat().st_size,
            role=role,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Artifact":
        return cls(
            path=str(data["path"]),
            sha256=str(data["sha256"]),
            bytes=int(data["bytes"]),
            role=str(data.get("role", "output")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "role": self.role,
        }


@dataclass(frozen=True)
class Evidence:
    """A sourced fact: source + locator + claim + digest."""

    source: str
    locator: str
    claim: str
    digest: str

    def __post_init__(self) -> None:
        for name in ("source", "locator", "claim"):
            if not str(getattr(self, name)).strip():
                raise ContractError(f"evidence.{name} 不能为空")
        require_hex(self.digest, field_name="evidence.digest")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Evidence":
        return cls(
            source=str(data["source"]),
            locator=str(data["locator"]),
            claim=str(data["claim"]),
            digest=str(data["digest"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "locator": self.locator,
            "claim": self.claim,
            "digest": self.digest,
        }


@dataclass(frozen=True)
class UndoRef:
    """C5: a write tool must publish how to undo itself."""

    token: str
    restores: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if not self.token:
            raise ContractError("undo.token 不能为空")

    def to_dict(self) -> dict[str, Any]:
        restores = []
        for item in self.restores:
            if isinstance(item, dict):
                restores.append(dict(item))
            elif hasattr(item, "to_dict"):
                restores.append(item.to_dict())
            else:  # pragma: no cover - defensive
                restores.append(dict(item))
        return {"token": self.token, "restores": restores}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UndoRef":
        return cls(token=str(data["token"]), restores=tuple(dict(item) for item in data.get("restores", [])))


@dataclass(frozen=True)
class Envelope:
    """The one receipt shape returned by every tool call."""

    tool: str
    tool_version: str
    session_id: str
    seq: int
    ok: bool
    params: dict[str, Any]
    params_digest: str
    result: dict[str, Any]
    result_digest: str
    artifacts: tuple[Artifact, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    warnings: tuple[str, ...] = ()
    error: dict[str, str] | None = None
    undo: UndoRef | None = None
    state_before_digest: str = ""
    state_after_digest: str = ""
    duration_ms: int = 0
    created_at: str = field(default_factory=utc_now)
    envelope_version: str = ENVELOPE_VERSION

    def __post_init__(self) -> None:
        if not self.tool:
            raise ContractError("tool 不能为空")
        if not self.tool_version:
            raise ContractError("tool_version 不能为空")
        if type(self.seq) is not int or self.seq < 1:
            raise ContractError("seq 必须是正整数")
        if type(self.ok) is not bool:
            raise ContractError("ok 必须是布尔值")
        for name in ("params_digest", "result_digest", "state_before_digest", "state_after_digest"):
            require_hex(getattr(self, name), field_name=name)
        if type(self.duration_ms) is not int or self.duration_ms < 0:
            raise ContractError("duration_ms 必须是非负整数")
        if self.ok and self.error is not None:
            raise ContractError("ok=True 时 error 必须为 None")
        if not self.ok and not self.error:
            raise ContractError("ok=False 时必须提供 error")
        if self.undo is not None and not self.undo.token:
            raise ContractError("undo 必须带 token")
        if self.envelope_version != ENVELOPE_VERSION:
            raise ContractError(f"不支持的 envelope 版本: {self.envelope_version}")

    # -- serialization -------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope_version": self.envelope_version,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "session_id": self.session_id,
            "seq": self.seq,
            "ok": self.ok,
            "params": self.params,
            "params_digest": self.params_digest,
            "result": self.result,
            "result_digest": self.result_digest,
            "artifacts": [item.to_dict() for item in self.artifacts],
            "evidence": [item.to_dict() for item in self.evidence],
            "warnings": list(self.warnings),
            "error": dict(self.error) if self.error else None,
            "undo": self.undo.to_dict() if self.undo else None,
            "state_before_digest": self.state_before_digest,
            "state_after_digest": self.state_after_digest,
            "duration_ms": self.duration_ms,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Envelope":
        error = data.get("error")
        undo = data.get("undo")
        return cls(
            envelope_version=str(data.get("envelope_version", ENVELOPE_VERSION)),
            tool=str(data["tool"]),
            tool_version=str(data["tool_version"]),
            session_id=str(data["session_id"]),
            seq=int(data["seq"]),
            ok=bool(data["ok"]),
            params=dict(data["params"]),
            params_digest=str(data["params_digest"]),
            result=dict(data["result"]),
            result_digest=str(data["result_digest"]),
            artifacts=tuple(Artifact.from_dict(item) for item in data.get("artifacts", [])),
            evidence=tuple(Evidence.from_dict(item) for item in data.get("evidence", [])),
            warnings=tuple(str(item) for item in data.get("warnings", [])),
            error=dict(error) if error else None,
            undo=UndoRef.from_dict(undo) if undo else None,
            state_before_digest=str(data["state_before_digest"]),
            state_after_digest=str(data["state_after_digest"]),
            duration_ms=int(data["duration_ms"]),
            created_at=str(data["created_at"]),
        )

    # -- digests -------------------------------------------------------
    def stable_dict(self) -> dict[str, Any]:
        """Everything that must reproduce on replay."""

        data = self.to_dict()
        data.pop("duration_ms", None)
        data.pop("created_at", None)
        return data

    def stable_digest(self) -> str:
        return digest_json(self.stable_dict())

    def validate(self) -> "Envelope":
        """Re-validate through from_dict; raises ContractError on bad data."""

        return Envelope.from_dict(self.to_dict())


def params_fingerprint(tool: str, tool_version: str, params: dict[str, Any]) -> str:
    return digest_json({"tool": tool, "tool_version": tool_version, "params": params})


def make_envelope(
    *,
    tool: str,
    tool_version: str,
    session_id: str,
    seq: int,
    params: dict[str, Any],
    result: dict[str, Any],
    state_before_digest: str,
    state_after_digest: str,
    duration_ms: int,
    artifacts: Iterable[Artifact] = (),
    evidence: Iterable[Evidence] = (),
    warnings: Iterable[str] = (),
    ok: bool = True,
    error: dict[str, str] | None = None,
    undo: UndoRef | None = None,
) -> Envelope:
    return Envelope(
        tool=tool,
        tool_version=tool_version,
        session_id=session_id,
        seq=seq,
        ok=ok,
        params=params,
        params_digest=params_fingerprint(tool, tool_version, params),
        result=result,
        result_digest=digest_json(result),
        artifacts=tuple(artifacts),
        evidence=tuple(evidence),
        warnings=tuple(warnings),
        error=error,
        undo=undo,
        state_before_digest=state_before_digest,
        state_after_digest=state_after_digest,
        duration_ms=duration_ms,
        envelope_version=ENVELOPE_VERSION,
    )
