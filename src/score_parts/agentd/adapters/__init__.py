"""Optional orchestration backends for :mod:`score_parts.agentd.conductor`."""

from __future__ import annotations

__all__ = ["LangGraphConductor", "OpenAIPolicy"]


def __getattr__(name: str):
    if name == "LangGraphConductor":
        from .langgraph_conductor import LangGraphConductor

        return LangGraphConductor
    if name == "OpenAIPolicy":
        from .openai_policy import OpenAIPolicy

        return OpenAIPolicy
    raise AttributeError(name)
