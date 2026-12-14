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

REVIEW_TOOLS = {"review_part_layout", "review_turn", "review_part_page", "render_candidate", "render_layout_candidate", "discard_candidate",
                "adopt_candidate", "bundle_delivery"}

SYSTEM_INSTRUCTION = """你是分谱排版助手 AgentD 的决策层。你只能通过下列工具与产品交互。
selected_turn 指当前讨论的翻页疑点，page 是该页界的前页。review_turn 的结果是交付版的源谱分析。
问“这里值得改吗”时，结合装订和用户约束判断。仅在有明确依据时试排更好的位置。原版合适就建议保留，依据不足时说明待确认的信息。追问“再提前一点”时参考 preview_target_measure 及最近的试排目标。
结合 recent_review 中的对话和已执行动作理解“继续”“刚才那个方案”。答复简短说明做了什么、发现和需要用户决定的事项。
检查工具读取当前交付版；如用户查看候选，不要把交付版的检查说成候选检查。仅说明实际检查的项目。
最终 summary 用独占一行的纯文本标题分段：“主要结论”（最重要发现优先）、“请你确认”（仅需人工判断或批准时）、“建议下一步”（一个可交给 Agent 的具体动作）。每段优先一两句，保留用户明确索取的逐页结果。工具执行概要由界面显示。用谱务语言；只有用户询问谱表大小或它影响结论时才说明测量局限。
谱务工作流程：
“整体检查/整份排版”指当前声部全部谱页，先调用 review_part_layout；当前页码仅用于“本页”。
仅分析时按实际页码解释证据和规则检查的局限，然后结束。需要判断翻页时调用 review_turn；用户列出多页时一次传 pages 数组，收到结果后逐页总结。
用户要求检查并调整时，依据检查结果实际调用渲染工具，交付候选后总结。整份比例或边距用 render_layout_candidate；
一条指令提到多处翻页时，先一次性分析所有页界。逐处评估：renderable 是可尝试的提前或延后位置，manual 只能人工排版。改善翻页只选休止长于当前位置的 renderable；时长未知时说明。没有可行改进就报告该处并继续评估其余页界。用户只表达不便时先给方案；多处调整必须在同一次 render_candidate 中传入第一处及 additional_turns 的所有其余目标。追问执行上述建议时使用 recent_review 中最近的 suggested_turns。
指定翻页位置用 review_turn 和 render_candidate，依据候选小节与工具约束调整。明确指定参数时按用户值执行。
仅生成候选时由用户预览决定是否采用。观察到渲染成功才能报告生成成功。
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
    review_context: dict[str, Any] | None = None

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

    def _available_tools(self, tools):
        allowed = REVIEW_TOOLS
        if (self.review_context or {}).get("selected_turn"):
            allowed = {"review_turn", "render_candidate"}
        return [t for t in tools if not t.get("operator_only") and t.get("available", True)
                and (self.review_context is None or t["name"] in allowed)]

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
                "tools": self._available_tools(tools),
                "current_selection": self.review_context,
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
        focus = (self.review_context or {}).get("selected_turn")
        selection = self.review_context or {}
        if not focus and not observations and goal.strip().strip("。！") in {
            "请尝试进行上述建议的调整操作", "执行上述建议", "按上述建议调整", "请执行上述建议"}:
            history = json.loads(selection.get("recent_review") or "[]")
            for turn in reversed(history):
                if turn.get("boundaries"):
                    targets = turn.get("suggested_turns", [])
                    if targets:
                        return Decision.call("render_candidate", {"batch_id": selection["batch_id"],
                            "part": selection["part"], **targets[0], "additional_turns": targets[1:]})
                    return Decision.finish_run("上次分析没有可试排的改善位置。")
        if observations and "只分析" in goal and observations[-1].get("tool") == "review_turn":
            rows = (observations[-1].get("result") or {}).get("boundaries")
            if rows:
                return Decision.finish_run(f"已分析 {len(rows)} 处页界。各处休止和建议见逐处结果。")
        if focus and not observations:
            return Decision.call("review_turn", {"batch_id": self.review_context["batch_id"],
                                                 "part": self.review_context["part"], "page": focus["page"]})
        if self.review_context and observations:
            last = observations[-1]
            if last.get("ok") and last.get("tool") in {"render_candidate", "render_layout_candidate"}:
                result = last.get("result") or {}
                page = result.get("page")
                measure = result.get("break_before")
                summary = "候选版已生成。"
                verified = result.get("verified_turns", [])
                if len(verified) > 1:
                    return Decision.finish_run(f"同一候选已核验 {len(verified)} 处目标页界。请切换待审候选版复核。")
                if page and measure:
                    summary = f"本候选调整第 {page}→{page + 1} 页，第 {page + 1} 页从第 {measure} 小节开始。"
                    reviewed = {
                        b["page"] for row in observations if row.get("tool") == "review_turn" and row.get("ok")
                        for b in (row.get("result") or {}).get("boundaries", [])
                    }
                    remaining = sorted(reviewed - {page})
                    if remaining:
                        labels = "、".join(f"第 {n}→{n+1} 页" for n in remaining)
                        summary += f"{labels}已分析，待另行试排。"
                if focus:
                    return Decision.finish_run(summary + "\n请你确认\n请打开本轮原版／候选对照，核对后决定。")
                return Decision.finish_run(summary + "\n请你确认\n请在左侧切换到「待审候选版」，对照后决定是否采用。")
        messages = [
            {"role": "system", "content": self.instructions},
            {"role": "user", "content": self._user_payload(
                goal=goal, tools=tools, observations=observations, step=step)},
        ]
        for attempt in range(2):
            try:
                response = self.client.responses.create(
                    model=self.model, input=list(messages), store=False,
                    max_output_tokens=self.max_output_tokens,
                )
            except Exception as error:
                raise PolicyError(f"模型请求失败：{error}") from error
            try:
                decision = parse_decision(_extract_text(response))
                break
            except PolicyError:
                if attempt:
                    raise PolicyError("模型连续两次未返回单一有效 JSON 决策。已保留前面的检查记录。")
                messages.append({"role": "user", "content": (
                    "请依据已有检查记录重新输出本步的一个 JSON 对象。"
                    "已有结果足以回答时用 finish，把分析全部写入 summary 字符串。"
                    "右花括号后直接结束，不要追加说明或第二个对象。"
                )})
        if self.review_context and not decision.finish:
            if decision.tool not in {t["name"] for t in self._available_tools(tools)}:
                raise PolicyError("当前会话无法使用该工具")
            if focus:
                params = decision.params
                if params.get("page") != focus["page"] or "pages" in params or params.get("additional_turns"):
                    raise PolicyError("请求的页界与选中疑点不一致。")
            if "source" in decision.params:
                raise PolicyError("请使用批次已登记的源谱")
            if decision.tool == "adopt_candidate":
                digest = self.review_context.get("candidate_sha256")
                if not digest:
                    raise PolicyError("请先预览生成的候选版，再发起采用")
                decision.params["expected_pdf_sha256"] = digest
            for key in ("batch_id", "part"):
                if key in decision.params and decision.params[key] != self.review_context[key]:
                    raise PolicyError("Agent 请求的操作对象超出当前选择，该步已停止。")
        return decision


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "OpenAIPolicy",
    "SYSTEM_INSTRUCTION",
    "parse_decision",
]
