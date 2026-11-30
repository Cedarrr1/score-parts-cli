"""OpenAI-compatible policy adapter: turn a goal into conductor decisions.

The policy is intentionally thin: it formats AgentD tool schemas and recent
observations, asks a chat/responses model for one JSON decision, and validates
that decision before the conductor executes it.  It never touches the session,
journal, receipts or rollback records - AgentD remains the source of truth.

Default route is DeepSeek's Responses API (``deepseek-flash``) but any
OpenAI-compatible client can be injected, which keeps tests offline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..conductor import Decision, PolicyError

DEFAULT_MODEL = "deepseek-flash"
DEFAULT_BASE_URL = "https://api.deepseek.com"

SYSTEM_INSTRUCTION = """你是分谱排版助手 AgentD 的决策层。你只能通过下列工具与产品交互。
规则：
1. 每轮只做一个决策，输出严格 JSON，不要 Markdown 代码块，不要多余文字。
2. 若还需要操作，输出 {"action":"tool","tool":"工具名","params":{...},"rationale":"一句话理由"}。
3. 若目标已达成、或无法继续，输出 {"action":"finish","summary":"给用户看的结论"}。
4. params 必须符合工具的 input_schema；数值参数必须是整数；不要编造文件路径。
5. 采用/打包工具需要评审人签批：调用后调度器会暂停并请求令牌，你无需也无法伪造令牌。
6. 不要重复已经成功的同一调用；工具返回错误时先读错误再决定，最多重试两次。
"""


def _extract_text(response: Any) -> str:
    text = getattr(response, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text
    output = getattr(response, "output", None) or []
    chunks: list[str] = []
    for item in output:
        for content in getattr(item, "content", None) or []:
            value = getattr(content, "text", None)
            if isinstance(value, str):
                chunks.append(value)
    return "".join(chunks)


def _strip_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


def parse_decision(payload: str | Mapping[str, Any]) -> Decision:
    if isinstance(payload, str):
        try:
            data = json.loads(_strip_fence(payload))
        except json.JSONDecodeError as error:
            raise PolicyError(f"模型输出不是有效 JSON：{error}") from error
    else:
        data = dict(payload)
    if not isinstance(data, dict):
        raise PolicyError("模型输出必须是 JSON 对象")
    action = str(data.get("action") or "").strip().lower()
    rationale = str(data.get("rationale") or "").strip()
    if action == "finish":
        return Decision.finish_run(str(data.get("summary") or "完成"), rationale=rationale)
    if action != "tool":
        raise PolicyError(f"未知的 action: {action!r}")
    tool = str(data.get("tool") or "").strip()
    if not tool:
        raise PolicyError("action=tool 但缺少 tool")
    params = data.get("params") if "params" in data else {}
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise PolicyError("params 必须是 JSON 对象")
    return Decision.call(tool, params, rationale=rationale)


@dataclass
class OpenAIPolicy:
    """Conductor policy backed by an OpenAI-compatible Responses client."""

    client: Any
    model: str = DEFAULT_MODEL
    max_output_tokens: int = 1200
    instructions: str = SYSTEM_INSTRUCTION
    history_limit: int = 8

    @classmethod
    def from_env(
        cls,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        client: Any = None,
    ) -> "OpenAIPolicy":
        if client is None:
            key = api_key or os.environ.get("OPENAI_API_KEY")
            if not key:
                raise PolicyError(
                    "缺少 OPENAI_API_KEY；请设置环境变量或显式传入 api_key（密钥只留在进程内存）"
                )
            from openai import OpenAI

            client = OpenAI(
                api_key=key,
                base_url=base_url or os.environ.get("OPENAI_BASE_URL") or DEFAULT_BASE_URL,
            )
        return cls(
            client=client,
            model=model or os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL,
        )

    def _user_payload(
        self,
        *,
        goal: str,
        tools: Sequence[Mapping[str, Any]],
        observations: Sequence[Mapping[str, Any]],
        step: int,
    ) -> str:
        return json.dumps(
            {
                "step": step,
                "goal": goal,
                "tools": list(tools),
                "observations": list(observations)[-self.history_limit :],
            },
            ensure_ascii=False,
        )

    def decide(
        self,
        *,
        goal: str,
        tools: Sequence[Mapping[str, Any]],
        observations: Sequence[Mapping[str, Any]],
        step: int,
    ) -> Decision:
        try:
            response = self.client.responses.create(
                model=self.model,
                input=[
                    {"role": "system", "content": self.instructions},
                    {
                        "role": "user",
                        "content": self._user_payload(
                            goal=goal, tools=tools, observations=observations, step=step
                        ),
                    },
                ],
                store=False,
                max_output_tokens=self.max_output_tokens,
            )
        except Exception as error:  # noqa: BLE001 - surface as a policy error
            raise PolicyError(f"模型请求失败：{error}") from error
        text = _extract_text(response)
        if not text.strip():
            raise PolicyError("模型返回了空响应")
        return parse_decision(text)


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "OpenAIPolicy",
    "SYSTEM_INSTRUCTION",
    "parse_decision",
]
