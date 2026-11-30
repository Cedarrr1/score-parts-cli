"""LangGraph backend for the AgentD conductor.

The graph is intentionally thin: ``decide -> act -> observe`` with a bounded
loop.  It reuses the same policy protocol, the same AgentD registry and the
same stop rules as :class:`score_parts.agentd.conductor.NativeConductor`.
Checkpoints live only in memory and are a resume convenience, not a source of
truth: AgentD's journal/receipts remain authoritative.  Approval-required
tools pause the graph with ``interrupt``; the caller resumes with a token
issued by the operator.
"""
from __future__ import annotations

import uuid
from typing import Any, Callable, Sequence, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..conductor import (
    STOP_APPROVAL,
    STOP_ERROR,
    STOP_FINISHED,
    STOP_LIMIT,
    STOP_NO_PROGRESS,
    ApprovalRequest,
    ConductorConfig,
    ConductorPolicy,
    ConductorResult,
    Decision,
    _digest,
    _observation,
    _progress_key,
)
from ..contracts.approval import ApprovalRequired
from ..contracts.envelope import ContractError, Envelope
from ..runtime.session import Session
from ..tools._registry import Registry, ToolError


class ConductorState(TypedDict, total=False):
    goal: str
    tools: list[dict[str, Any]]
    observations: list[dict[str, Any]]
    decision: dict[str, Any]
    pending: dict[str, Any] | None
    approval_token: str | None
    steps: int
    last_key: str
    no_progress: int
    stop_reason: str
    summary: str
    error: str


class _GraphRuntime:
    def __init__(
        self,
        registry: Registry,
        session: Session,
        policy: ConductorPolicy,
        config: ConductorConfig,
    ) -> None:
        self.registry = registry
        self.session = session
        self.policy = policy
        self.config = config

    # -- nodes ---------------------------------------------------------
    def decide(self, state: ConductorState) -> dict[str, Any]:
        if state.get("stop_reason"):
            return {}
        step = int(state.get("steps", 0)) + 1
        if step > self.config.max_steps:
            return {"stop_reason": STOP_LIMIT, "summary": f"达到 {self.config.max_steps} 步上限，停止"}
        decision = self.policy.decide(
            goal=state.get("goal", ""),
            tools=state.get("tools", []),
            observations=state.get("observations", []),
            step=step,
        )
        if decision.finish:
            return {
                "stop_reason": STOP_FINISHED,
                "summary": decision.summary or "完成",
            }
        if not decision.tool:
            return {"stop_reason": STOP_ERROR, "error": "策略返回了空的工具名"}
        return {"decision": decision.to_dict(), "pending": None}

    def route_decide(self, state: ConductorState) -> str:
        return "finish" if state.get("stop_reason") else "act"

    def act(self, state: ConductorState) -> dict[str, Any]:
        raw = state.get("decision") or {}
        tool = str(raw.get("tool") or "")
        params = dict(raw.get("params") or {})
        if not tool:
            return {"stop_reason": STOP_ERROR, "error": "空工具名"}
        try:
            spec = self.registry.get(tool)
        except ToolError as error:
            return {
                "pending": {
                    "observation": {
                        "step": int(state.get("steps", 0)) + 1,
                        "tool": tool,
                        "ok": False,
                        "params_digest": _digest(params),
                        "result": {},
                        "error": {"message": str(error)},
                        "warnings": [],
                        "duration_ms": 0,
                    },
                    "key": _progress_key(tool, params),
                },
                "approval_token": None,
            }
        token = state.get("approval_token")
        if spec.requires_approval and not token:
            value = interrupt(
                {
                    "type": "approval_required",
                    "tool": tool,
                    "params": params,
                    "params_digest": _digest(params),
                    "reason": f"{tool} 需要操作者签发一次性审批令牌",
                }
            )
            token = value.get("approval_token") if isinstance(value, dict) else None
            if not token:
                return {"stop_reason": STOP_APPROVAL, "summary": "需要审批令牌才能继续"}
        try:
            envelope = self.registry.call(
                tool,
                params,
                session=self.session,
                actor=self.config.actor,
                approval_token=token,
            )
        except ApprovalRequired as required:
            value = interrupt(
                {
                    "type": "approval_required",
                    "tool": tool,
                    "params": params,
                    "params_digest": _digest(params),
                    "reason": str(required),
                }
            )
            token = value.get("approval_token") if isinstance(value, dict) else None
            if not token:
                return {"stop_reason": STOP_APPROVAL, "summary": "审批令牌无效或缺失"}
            envelope = self.registry.call(
                tool,
                params,
                session=self.session,
                actor=self.config.actor,
                approval_token=token,
            )
        except ContractError as error:
            return {
                "pending": {
                    "observation": {
                        "step": int(state.get("steps", 0)) + 1,
                        "tool": tool,
                        "ok": False,
                        "params_digest": _digest(params),
                        "result": {},
                        "error": {"message": str(error)},
                        "warnings": [],
                        "duration_ms": 0,
                    },
                    "key": _progress_key(tool, params),
                }
            }
        return {
            "pending": {
                "observation": _observation(int(state.get("steps", 0)) + 1, envelope, self.config),
                "key": _progress_key(tool, params),
            },
            "approval_token": None,
        }

    def observe(self, state: ConductorState) -> dict[str, Any]:
        pending = state.get("pending") or {}
        observation = pending.get("observation")
        key = str(pending.get("key") or "")
        if observation is None:
            return {"stop_reason": STOP_ERROR, "error": "缺少观测结果"}
        observations = list(state.get("observations", []))
        observations.append(observation)
        steps = len(observations)
        last_key = str(state.get("last_key") or "")
        no_progress = int(state.get("no_progress", 0))
        if key and key == last_key:
            no_progress += 1
        else:
            no_progress = 0
        result: dict[str, Any] = {
            "observations": observations,
            "steps": steps,
            "last_key": key,
            "no_progress": no_progress,
            "decision": {},
            "pending": None,
        }
        if no_progress >= self.config.max_no_progress:
            result["stop_reason"] = STOP_NO_PROGRESS
            result["summary"] = f"连续 {no_progress + 1} 步没有进展，停止"
        elif steps >= self.config.max_steps:
            result["stop_reason"] = STOP_LIMIT
            result["summary"] = f"达到 {self.config.max_steps} 步上限，停止"
        return result


class LangGraphConductor:
    """Bounded conductor backed by a LangGraph state graph."""

    def __init__(
        self,
        registry: Registry,
        session: Session,
        policy: ConductorPolicy,
        config: ConductorConfig | None = None,
        *,
        checkpointer: MemorySaver | None = None,
    ) -> None:
        self.registry = registry
        self.session = session
        self.policy = policy
        self.config = config or ConductorConfig()
        self._runtime = _GraphRuntime(registry, session, policy, self.config)
        self.checkpointer = checkpointer or MemorySaver()
        graph = StateGraph(ConductorState)
        graph.add_node("decide", self._runtime.decide)
        graph.add_node("act", self._runtime.act)
        graph.add_node("observe", self._runtime.observe)
        graph.add_edge(START, "decide")
        graph.add_conditional_edges(
            "decide", self._runtime.route_decide, {"act": "act", "finish": END}
        )
        graph.add_edge("act", "observe")
        graph.add_edge("observe", "decide")
        self.graph = graph.compile(checkpointer=self.checkpointer)
        self.thread_id = ""

    @staticmethod
    def _config(thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 100}

    def run(self, goal: str, *, thread_id: str | None = None) -> ConductorResult:
        self.thread_id = thread_id or f"conductor-{uuid.uuid4().hex[:12]}"
        state: ConductorState = {
            "goal": goal,
            "tools": self.registry.describe(include_schema=True),
            "observations": [],
            "decision": {},
            "pending": None,
            "approval_token": None,
            "steps": 0,
            "last_key": "",
            "no_progress": 0,
        }
        return self._result(self.graph.invoke(state, self._config(self.thread_id)))

    def resume(self, approval_token: str, *, thread_id: str | None = None) -> ConductorResult:
        thread = thread_id or self.thread_id
        if not thread:
            raise ValueError("没有可恢复的线程")
        return self._result(
            self.graph.invoke(
                Command(resume={"approval_token": approval_token}),
                self._config(thread),
            )
        )

    def _result(self, state: ConductorState) -> ConductorResult:
        interrupts = state.get("__interrupt__") if isinstance(state, dict) else None
        if interrupts:
            value = interrupts[0].value if hasattr(interrupts[0], "value") else interrupts[0]
            payload = value.get("value", value) if isinstance(value, dict) else value
            request = None
            if isinstance(payload, dict):
                request = {
                    "tool": payload.get("tool"),
                    "params": payload.get("params"),
                    "params_digest": payload.get("params_digest"),
                    "reason": payload.get("reason"),
                }
            return ConductorResult(
                ok=False,
                summary="需要评审人/操作者签发审批令牌",
                stop_reason=STOP_APPROVAL,
                steps=int(state.get("steps", 0)),
                observations=list(state.get("observations", [])),
                approval_request=request,
                thread_id=self.thread_id,
            )
        return ConductorResult(
            ok=not state.get("stop_reason") or state.get("stop_reason") == STOP_FINISHED,
            summary=str(state.get("summary") or ""),
            stop_reason=str(state.get("stop_reason") or STOP_FINISHED),
            steps=int(state.get("steps", 0)),
            observations=list(state.get("observations", [])),
            thread_id=self.thread_id,
        )
