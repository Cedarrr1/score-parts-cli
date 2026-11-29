"""Approval tools (C3): unavailable until W3, fail closed."""

from __future__ import annotations

from typing import Any

from ._registry import ToolResult, ToolSpec, ToolUnavailable


def _not_yet(_params: dict[str, Any], _ctx: Any) -> ToolResult:
    raise ToolUnavailable("审批工具尚未启用（计划 W3）")


SPECS = [
    ToolSpec(
        name="adopt_candidate",
        version="0.1",
        kind="approve",
        description="把候选提升为交付版；需要一次性人工审批令牌。",
        input_schema={
            "type": "object",
            "properties": {"candidate_id": {"type": "string", "minLength": 1}},
            "required": ["candidate_id"],
            "additionalProperties": False,
        },
        handler=_not_yet,
        requires_approval=True,
        available=False,
    ),
    ToolSpec(
        name="bundle_delivery",
        version="0.1",
        kind="approve",
        description="生成交付 ZIP + manifest + SHA256SUMS；需要一次性人工审批令牌。",
        input_schema={
            "type": "object",
            "properties": {"batch": {"type": "string", "minLength": 1}},
            "required": ["batch"],
            "additionalProperties": False,
        },
        handler=_not_yet,
        requires_approval=True,
        available=False,
    ),
]
