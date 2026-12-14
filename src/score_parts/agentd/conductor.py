"""L3 orchestration: bounded plan/act/observe loop above the AgentD gateway.

The conductor is deliberately small.  It never touches the filesystem, never
holds domain logic and never owns state: every action goes through the AgentD
registry, so receipts and the journal stay the single source of truth.  Two
backends are provided:

* :class:`NativeConductor` - no third-party dependency, used by default and as
  the fallback when LangGraph is not installed.
* ``adapters.langgraph_conductor.LangGraphConductor`` - same semantics on top
  of a LangGraph state graph with in-process checkpoints and ``interrupt``.

Stop rules (shared by both backends): a finished decision, a step limit, or
repeated no-progress actions.  Approval-required tools produce an interrupt
that carries the scope and params digest; the caller resumes with a token
issued by the operator.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence

from .contracts.approval import ApprovalRequired
from .contracts.envelope import Envelope
from .runtime.session import Session
from .tools._registry import Registry

ACTOR_AGENT = "agent"
STOP_FINISHED = "finished"
STOP_LIMIT = "step_limit"
STOP_NO_PROGRESS = "no_progress"
STOP_APPROVAL = "approval_required"
STOP_ERROR = "execution_error"


class PolicyError(RuntimeError):
    """A policy could not turn model output into a valid decision."""


@dataclass(frozen=True)
class Decision:
    """One policy decision: call a tool, or finish the run."""

    finish: bool = False
    tool: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""
    summary: str = ""

    @classmethod
    def finish_run(cls, summary: str = "", rationale: str = "") -> "Decision":
        return cls(finish=True, summary=summary, rationale=rationale)

    @classmethod
    def call(cls, tool: str, params: dict[str, Any] | None = None, rationale: str = "") -> "Decision":
        return cls(tool=tool, params=dict(params or {}), rationale=rationale)

    def to_dict(self) -> dict[str, Any]:
        return {
            "finish": self.finish,
            "tool": self.tool,
            "params": self.params,
            "rationale": self.rationale,
            "summary": self.summary,
        }


class ConductorPolicy(Protocol):
    """A model (or script) that chooses the next bounded step."""

    def decide(
        self,
        *,
        goal: str,
        tools: Sequence[dict[str, Any]],
        observations: Sequence[dict[str, Any]],
        step: int,
    ) -> Decision:
        ...


@dataclass(frozen=True)
class ConductorConfig:
    max_steps: int = 8
    max_no_progress: int = 2
    actor: str = ACTOR_AGENT
    result_limit: int = 4000


@dataclass(frozen=True)
class ApprovalRequest:
    tool: str
    params: dict[str, Any]
    params_digest: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "params": self.params,
            "params_digest": self.params_digest,
            "reason": self.reason,
        }


@dataclass
class ConductorResult:
    ok: bool
    summary: str
    stop_reason: str
    steps: int = 0
    observations: list[dict[str, Any]] = field(default_factory=list)
    approval_request: dict[str, Any] | None = None
    thread_id: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "summary": self.summary,
            "stop_reason": self.stop_reason,
            "steps": self.steps,
            "observations": self.observations,
            "approval_request": self.approval_request,
            "thread_id": self.thread_id,
            "error": self.error,
        }


def _digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _observation(step: int, envelope: Envelope, config: ConductorConfig) -> dict[str, Any]:
    result = envelope.result
    if config.result_limit > 0:
        text = json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > config.result_limit:
            if envelope.tool == "render_candidate" and envelope.ok:
                result = {key: result[key] for key in ("candidate_id", "page", "break_before", "impact",
                          "verified_turns", "previous_pdf_sha256") if key in result}
            else:
                result = {"truncated": True, "preview": text[: config.result_limit]}
    return {
        "step": step,
        "tool": envelope.tool,
        "ok": envelope.ok,
        "params_digest": envelope.params_digest,
        "result": result,
        "error": envelope.error,
        "warnings": list(envelope.warnings),
        "duration_ms": envelope.duration_ms,
    }


def _progress_key(tool: str, params: dict[str, Any]) -> str:
    return digest_of(tool, params)


def digest_of(tool: str, params: dict[str, Any]) -> str:
    return _digest({"tool": tool, "params": params})


class NativeConductor:
    """Dependency-free bounded loop; the default orchestrator."""

    def __init__(
        self,
        registry: Registry,
        session: Session,
        policy: ConductorPolicy,
        config: ConductorConfig | None = None,
    ) -> None:
        self.registry = registry
        self.session = session
        self.policy = policy
        self.config = config or ConductorConfig()

    def run(
        self,
        goal: str,
        *,
        approve: Callable[[ApprovalRequest], str | None] | None = None,
        on_observation: Callable[[dict[str, Any]], None] | None = None,
        stop_on_error: bool = False,
    ) -> ConductorResult:
        tools = self.registry.describe(include_schema=True)
        observations: list[dict[str, Any]] = []
        last_key = ""
        no_progress = 0
        for step in range(1, self.config.max_steps + 1):
            try:
                decision = self.policy.decide(
                    goal=goal, tools=tools, observations=observations, step=step
                )
            except PolicyError as error:
                return ConductorResult(
                    ok=False,
                    summary=f"策略无法给出有效决策：{error}",
                    stop_reason=STOP_ERROR,
                    steps=len(observations),
                    observations=observations,
                    error=str(error),
                )
            if decision.finish:
                return ConductorResult(
                    ok=True,
                    summary=decision.summary or "完成",
                    stop_reason=STOP_FINISHED,
                    steps=len(observations),
                    observations=observations,
                )
            if not decision.tool:
                return ConductorResult(
                    ok=False,
                    summary="策略返回了空的工具名",
                    stop_reason=STOP_ERROR,
                    steps=len(observations),
                    observations=observations,
                    error="empty tool",
                )
            envelope = self._call(decision, approve)
            if isinstance(envelope, ApprovalRequest):
                return ConductorResult(
                    ok=False,
                    summary="需要评审人/操作者签发审批令牌",
                    stop_reason=STOP_APPROVAL,
                    steps=len(observations),
                    observations=observations,
                    approval_request=envelope.to_dict(),
                )
            observation = _observation(step, envelope, self.config)
            observations.append(observation)
            if on_observation is not None:
                on_observation(observation)
            if stop_on_error and not envelope.ok:
                message = str((envelope.error or {}).get("message") or "工具执行失败")
                return ConductorResult(False, message, STOP_ERROR, step, observations, error=message)
            key = _progress_key(envelope.tool, decision.params)
            no_progress = no_progress + 1 if key == last_key else 0
            if not envelope.ok and key == last_key:
                no_progress += 1
            last_key = key
            if no_progress >= self.config.max_no_progress:
                return ConductorResult(
                    ok=False,
                    summary=f"连续 {no_progress} 步没有进展，停止",
                    stop_reason=STOP_NO_PROGRESS,
                    steps=len(observations),
                    observations=observations,
                )
        return ConductorResult(
            ok=False,
            summary=f"达到 {self.config.max_steps} 步上限，停止",
            stop_reason=STOP_LIMIT,
            steps=len(observations),
            observations=observations,
        )

    def _call(
        self,
        decision: Decision,
        approve: Callable[[ApprovalRequest], str | None] | None,
    ) -> Envelope | ApprovalRequest:
        def request(reason: str) -> ApprovalRequest:
            return ApprovalRequest(
                tool=decision.tool,
                params=decision.params,
                params_digest=_digest(decision.params),
                reason=reason,
            )

        def call(token: str | None = None) -> Envelope:
            return self.registry.call(
                decision.tool,
                decision.params,
                session=self.session,
                actor=self.config.actor,
                approval_token=token,
            )

        try:
            envelope = call()
        except ApprovalRequired as required:
            pending: ApprovalRequest | None = request(str(required))
        else:
            if not _is_approval_error(envelope):
                return envelope
            pending = request(_approval_reason(envelope))
        assert pending is not None
        if approve is None:
            return pending
        token = approve(pending)
        if not token:
            return pending
        try:
            envelope = call(token)
        except ApprovalRequired as again:
            return request(str(again))
        if _is_approval_error(envelope):
            return request(_approval_reason(envelope))
        return envelope


def _is_approval_error(envelope: Envelope) -> bool:
    return bool(
        not envelope.ok
        and isinstance(envelope.error, dict)
        and envelope.error.get("type") == "ApprovalRequired"
    )


def _approval_reason(envelope: Envelope) -> str:
    error = envelope.error or {}
    return str(error.get("message") or "需要审批令牌")


class ScriptedPolicy:
    """Deterministic policy for tests and offline replays."""

    def __init__(self, decisions: Sequence[Decision]) -> None:
        self._decisions = list(decisions)
        self.calls: list[dict[str, Any]] = []

    def decide(
        self,
        *,
        goal: str,
        tools: Sequence[dict[str, Any]],
        observations: Sequence[dict[str, Any]],
        step: int,
    ) -> Decision:
        self.calls.append(
            {"goal": goal, "step": step, "observations": len(observations), "tools": len(tools)}
        )
        if step - 1 < len(self._decisions):
            return self._decisions[step - 1]
        return Decision.finish_run("脚本策略已用尽，按完成处理")


def render_observation(observation: dict[str, Any]) -> str:
    """Compact human-readable line for UI/trace output."""

    state = "ok" if observation.get("ok") else "error"
    return (
        f"#{observation.get('step')} {observation.get('tool')} {state} "
        f"{observation.get('duration_ms', 0)}ms"
    )
