"""L2 capability gateway: registry, validation, receipts, permissions.

Only this gateway may turn a tool handler into an envelope.  Handlers stay
pure-ish functions that return a :class:`ToolResult`; the gateway measures
duration, hashes artifacts, verifies evidence and state, and persists the
receipt through the session journal.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Literal

from ..contracts import approval
from ..contracts.envelope import (
    Artifact,
    ContractError,
    Envelope,
    Evidence,
    UndoRef,
    digest_json,
    make_envelope,
    params_fingerprint,
)
from ..contracts.state import StateSnapshot
from ..runtime.session import Session, SessionError

ToolKind = Literal["read", "write", "approve"]
ACTOR_OPERATOR = "operator"
ACTOR_AGENT = "agent"


class ToolError(RuntimeError):
    """A tool handler rejected the request."""


class ToolUnavailable(ToolError):
    """The tool is declared but not enabled yet (planned for a later wave)."""


@dataclass(frozen=True)
class ToolResult:
    result: dict[str, Any]
    artifacts: tuple[Artifact, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    warnings: tuple[str, ...] = ()
    undo: UndoRef | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    kind: ToolKind
    description: str
    input_schema: dict[str, Any]
    handler: Callable[["ToolContext", dict[str, Any]], ToolResult]
    operator_only: bool = False
    requires_approval: bool = False
    available: bool = True


@dataclass(frozen=True)
class ToolContext:
    session: Session | None
    session_id: str
    seq: int
    state: StateSnapshot
    actor: str = ACTOR_OPERATOR
    approval_token: str | None = None
    session_root: Path | None = None


# ---------------------------------------------------------------------------
# JSON-schema subset validation (fail closed, no external dependency)
# ---------------------------------------------------------------------------

def _validate_value(value: Any, schema: dict[str, Any], *, path: str) -> Any:
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise ContractError(f"{path} 必须是对象")
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if schema.get("additionalProperties", False) is False:
            unknown = sorted(set(value) - set(properties))
            if unknown:
                raise ContractError(f"{path} 含未知参数: {', '.join(unknown)}")
        for key in required:
            if key not in value:
                raise ContractError(f"{path}.{key} 是必填参数")
        return {
            key: _validate_value(item, properties[key], path=f"{path}.{key}")
            if key in properties else item
            for key, item in value.items()
        }
    if expected == "array":
        if not isinstance(value, list):
            raise ContractError(f"{path} 必须是数组")
        item_schema = schema.get("items", {})
        return [_validate_value(item, item_schema, path=f"{path}[{index}]")
                for index, item in enumerate(value)]
    if expected == "string":
        if not isinstance(value, str):
            raise ContractError(f"{path} 必须是字符串")
        if "enum" in schema and value not in schema["enum"]:
            raise ContractError(f"{path} 必须是 {schema['enum']} 之一")
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            raise ContractError(f"{path} 太短")
        fmt = schema.get("format")
        if fmt == "existing_file":
            resolved = Path(value).expanduser().resolve()
            if not resolved.is_file():
                raise ContractError(f"{path} 不是存在的文件: {value}")
            return str(resolved)
        if fmt == "existing_dir":
            resolved = Path(value).expanduser().resolve()
            if not resolved.is_dir():
                raise ContractError(f"{path} 不是存在的目录: {value}")
            return str(resolved)
        return value
    if expected == "integer":
        if type(value) is not int:
            raise ContractError(f"{path} 必须是整数")
        return value
    if expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ContractError(f"{path} 必须是数字")
        return value
    if expected == "boolean":
        if type(value) is not bool:
            raise ContractError(f"{path} 必须是布尔值")
        return value
    if expected == "null":
        if value is not None:
            raise ContractError(f"{path} 必须是 null")
        return None
    raise ContractError(f"不支持的参数类型: {expected!r} ({path})")


def _coerce_jsonable(value: Any) -> Any:
    """把 Path/元组等转为可序列化值，保证失败回执也能落盘。"""

    if isinstance(value, dict):
        return {str(key): _coerce_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_coerce_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def validate_params(schema: dict[str, Any], params: dict[str, Any] | None) -> dict[str, Any]:
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ContractError("params 必须是对象")
    return _validate_value(params, schema, path="params")


# ---------------------------------------------------------------------------
# Registry / gateway
# ---------------------------------------------------------------------------

@dataclass
class Registry:
    _tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ContractError(f"工具重复注册: {spec.name}")
        if spec.kind not in ("read", "write", "approve"):
            raise ContractError(f"未知工具类别: {spec.kind}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise ToolError(f"未知工具: {name}")
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self, *, include_schema: bool = False) -> list[dict[str, Any]]:
        rows = []
        for name in self.names():
            spec = self._tools[name]
            row = {
                "name": spec.name,
                "version": spec.version,
                "kind": spec.kind,
                "available": spec.available,
                "description": spec.description,
                "operator_only": spec.operator_only,
                "requires_approval": spec.requires_approval,
            }
            if include_schema:
                row["input_schema"] = spec.input_schema
            rows.append(row)
        return rows

    # -- calling -------------------------------------------------------
    def call(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        *,
        session: Session | None = None,
        session_id: str | None = None,
        seq: int | None = None,
        state: StateSnapshot | None = None,
        actor: str = ACTOR_OPERATOR,
        approval_token: str | None = None,
        persist: bool = True,
        expected_state: StateSnapshot | str | None = None,
    ) -> Envelope:
        started = time.perf_counter_ns()
        raw_params: dict[str, Any] = _coerce_jsonable(params or {}) if isinstance(params, dict) else {}
        spec: ToolSpec | None
        try:
            spec = self.get(name)
        except ToolError:
            spec = None

        if session is not None:
            session_id = session.session_id
            seq = session.next_seq()
            state = session.state()
        else:
            if not session_id:
                raise ContractError("无会话调用必须显式提供 session_id")
            seq = int(seq or 1)
            state = state or StateSnapshot.empty()

        context = ToolContext(
            session=session,
            session_id=str(session_id),
            seq=int(seq or 1),
            state=state,
            actor=actor,
            approval_token=approval_token,
            session_root=session.root if session else None,
        )

        def elapsed_ms() -> int:
            return max(0, (time.perf_counter_ns() - started) // 1_000_000)

        def fail(exc: BaseException, *, error_type: str | None = None) -> Envelope:
            envelope = make_envelope(
                tool=name,
                tool_version=spec.version if spec else "unknown",
                session_id=context.session_id,
                seq=context.seq,
                params=raw_params,
                result={},
                state_before_digest=context.state.digest(),
                state_after_digest=context.state.digest(),
                duration_ms=elapsed_ms(),
                ok=False,
                error={"type": error_type or type(exc).__name__, "message": str(exc)},
            )
            if session is not None and persist:
                session.append(envelope)
            return envelope

        if spec is None:
            return fail(ToolError(f"未知工具: {name}"), error_type="UnknownTool")
        if not spec.available:
            return fail(ToolUnavailable(f"{name} 尚未启用（计划 W2/W3）"), error_type="ToolUnavailable")
        if spec.operator_only and context.actor != ACTOR_OPERATOR:
            return fail(
                ContractError("该工具接受文件系统路径，只允许 operator 调用；agent 必须使用句柄"),
                error_type="PermissionDenied",
            )
        try:
            normalized = validate_params(spec.input_schema, raw_params)
        except ContractError as error:
            return fail(error, error_type="ContractError")

        approval_secret = ""
        if spec.requires_approval:
            if session is None:
                return fail(
                    ContractError("审批工具必须在持久会话中调用（需要会话签名密钥）"),
                    error_type="ApprovalRequired",
                )
            try:
                approval_secret = session.approval_key
                approval.verify_token(
                    context.approval_token,
                    secret=approval_secret,
                    scope=spec.name,
                    params=normalized,
                    used_file=session.approvals_path,
                    consume=False,
                )
            except ContractError as error:
                return fail(error, error_type="ApprovalRequired")

        if spec.kind == "write" and expected_state is not None:
            try:
                if session is not None:
                    session.assert_expected_state(expected_state)
                else:
                    wanted = expected_state.digest() if isinstance(expected_state, StateSnapshot) else str(expected_state)
                    if wanted != context.state.digest():
                        raise SessionError("状态已变化，拒绝写入")
            except ContractError as error:
                return fail(error, error_type="StateConflict")

        try:
            result = spec.handler(context, normalized)
            if not isinstance(result, ToolResult):
                raise ContractError("工具必须返回 ToolResult")
            _validate_result(result)
        except Exception as error:  # noqa: BLE001 - every failure becomes a receipt
            return fail(error)

        artifacts: list[Artifact] = []
        for artifact in result.artifacts:
            try:
                current = Artifact.from_path(artifact.path, role=artifact.role)
            except ContractError as error:
                return fail(error)
            if current.sha256 != artifact.sha256:
                return fail(ContractError(f"artifact 在返回前发生变化: {artifact.path}"))
            artifacts.append(current)

        state_after = session.state() if session is not None else context.state
        if spec.kind == "read" and state_after.digest() != context.state.digest():
            return fail(ContractError("只读工具不得改变会话状态"))
        if spec.requires_approval and session is not None and context.approval_token:
            try:
                approval.mark_used(context.approval_token, used_file=session.approvals_path)
            except ContractError as error:
                return fail(error, error_type="ApprovalRequired")
        envelope = make_envelope(
            tool=spec.name,
            tool_version=spec.version,
            session_id=context.session_id,
            seq=context.seq,
            params=normalized,
            result=result.result,
            artifacts=artifacts,
            evidence=result.evidence,
            warnings=result.warnings,
            undo=result.undo,
            state_before_digest=context.state.digest(),
            state_after_digest=state_after.digest(),
            duration_ms=elapsed_ms(),
        )
        if session is not None and persist:
            session.append(envelope)
        return envelope


def _validate_result(result: ToolResult) -> None:
    if not isinstance(result.result, dict):
        raise ContractError("工具 result 必须是对象")
    digest_json(result.result)  # must be JSON-serializable
    if not result.evidence:
        raise ContractError("工具结果缺少证据（evidence 不能为空）")
    for item in result.evidence:
        if not isinstance(item, Evidence):
            raise ContractError("evidence 必须是 Evidence 对象")
    for warning in result.warnings:
        if not isinstance(warning, str):
            raise ContractError("warnings 必须是字符串")
    if result.undo is not None and not isinstance(result.undo, UndoRef):
        raise ContractError("undo 必须是 UndoRef")
    for artifact in result.artifacts:
        if not isinstance(artifact, Artifact):
            raise ContractError("artifacts 必须是 Artifact 对象")


def build_default_registry() -> Registry:
    from ..tools import approve, audit, read, write

    registry = Registry()
    for spec in read.SPECS:
        registry.register(spec)
    for spec in audit.SPECS:
        registry.register(spec)
    for spec in write.SPECS:
        registry.register(spec)
    for spec in approve.SPECS:
        registry.register(spec)
    return registry
