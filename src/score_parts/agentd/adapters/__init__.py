"""Optional orchestration backends for :mod:`score_parts.agentd.conductor`."""

from __future__ import annotations

__all__ = ["LangGraphConductor"]


def __getattr__(name: str):
    if name == "LangGraphConductor":
        from .langgraph_conductor import LangGraphConductor

        return LangGraphConductor
    raise AttributeError(name)
