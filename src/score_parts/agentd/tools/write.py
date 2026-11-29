"""Write tools — declared shells only in W1.

Each spec is registered as ``available=False``; the gateway records a
``ToolUnavailable`` receipt instead of executing anything.  W2/W3 fill in the
handlers, undo records, and approval requirements.  Keeping the shells
registered means the tool surface is visible to operators and tests can assert
that no unapproved write path exists yet.
"""

from __future__ import annotations

from typing import Any

from ._registry import ToolContext, ToolResult, ToolSpec, ToolUnavailable


def _not_yet(ctx: ToolContext, params: dict[str, Any]) -> ToolResult:
    raise ToolUnavailable("该写工具尚未启用（计划 W2/W3）")


def _spec(name: str, description: str, schema: dict[str, Any], *,
          requires_approval: bool = False) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="0.1",
        kind="write",
        description=description,
        input_schema=schema,
        handler=_not_yet,
        operator_only=True,
        requires_approval=requires_approval,
        available=False,
    )


_PATH = {"type": "string", "format": "existing_file"}
_DIR = {"type": "string", "format": "existing_dir"}

SPECS = [
    _spec("import_score", "把总谱规范化复制进会话（只读源文件）。",
          {"type": "object", "properties": {"source": _PATH}, "required": ["source"],
           "additionalProperties": False}),
    _spec("extract_parts", "从会话内的源谱导出分谱集合。",
          {"type": "object", "properties": {"case_id": {"type": "string"},
                                            "parts": {"type": "array", "items": {"type": "string"}}},
           "required": ["case_id"], "additionalProperties": False}),
    _spec("first_layout", "对会话内分谱执行首导与规则试排。",
          {"type": "object", "properties": {"case_id": {"type": "string"},
                                            "scale": {"type": "integer"},
                                            "margin_mm": {"type": "integer"}},
           "required": ["case_id"], "additionalProperties": False}),
    _spec("render_candidate", "按显式参数渲染候选 PDF；不采用。",
          {"type": "object", "properties": {"case_id": {"type": "string"},
                                            "part": {"type": "string"},
                                            "layout": {"type": "object"}},
           "required": ["case_id", "part"], "additionalProperties": False}),
    _spec("discard_candidate", "把候选归档为不可变记录，不静默删除。",
          {"type": "object", "properties": {"candidate_id": {"type": "string"}},
           "required": ["candidate_id"], "additionalProperties": False}),
    _spec("revert", "按 undo_token 字节一致地回滚一次写入。",
          {"type": "object", "properties": {"undo_token": {"type": "string", "minLength": 8}},
           "required": ["undo_token"], "additionalProperties": False}),
]
