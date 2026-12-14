"""Episode-local candidate ledger and calibrated layout replay."""
from dataclasses import dataclass
import re
from typing import Callable


@dataclass(frozen=True)
class Candidate:
    id: str
    layout: tuple
    pages: int
    findings: tuple
    hard_pass: bool
    last_page_fill: float | None = None
    side_clearance: float | None = None


@dataclass(frozen=True)
class Action:
    name: str
    target: str | tuple


@dataclass(frozen=True)
class State:
    candidates: tuple
    remaining: int
    max_pages: int
    status: str
    selected: str | None = None


class LayoutEnv:
    deltas = {"scale_up": (5, 0), "scale_down": (-5, 0),
              "widen_margin": (0, 3), "narrow_margin": (0, -3)}

    @classmethod
    def neighbors(cls, layout):
        scale, margin, *spacing = layout
        moves = {name: (scale + ds, margin + dm, *spacing)
                for name, (ds, dm) in cls.deltas.items()
                if 60 <= scale + ds <= 70 and 12 <= margin + dm <= 18}
        if spacing:
            levels = (0, 4, 12)
            index = levels.index(spacing[0])
            if index:
                moves["reduce_spacing"] = (scale, margin, levels[index - 1])
            if index + 1 < len(levels):
                moves["increase_spacing"] = (scale, margin, levels[index + 1])
        return moves

    def __init__(self, observe: Callable, limit=3):
        self.observe = observe
        self.limit = limit

    def reset(self, initial, max_pages):
        self.state = State((self.observe(initial),), self.limit, max_pages, "active")
        return self.state

    def step(self, action):
        s = self.state
        if s.status != "active":
            raise ValueError("Episode closed")
        history, budget, selected = s.candidates, s.remaining, None
        status = "active"
        if action.name == "adjust":
            options = self.neighbors(history[-1].layout)
            if action.target not in options:
                raise ValueError("Invalid relative adjustment")
            action = Action("try", options[action.target])
        if action.name == "try":
            if not budget or action.target in {c.layout for c in history}:
                raise ValueError("Repeated layout or exhausted budget")
            child = self.observe(action.target)
            if child.id in {c.id for c in history} or child.layout != action.target:
                raise ValueError("Invalid candidate identity")
            history += (child,)
            budget -= 1
        elif action.name == "finish":
            candidate = next((c for c in history if c.id == action.target), None)
            if candidate is None:
                raise ValueError("Unknown candidate")
            selected = candidate.id
            status = "delivered" if candidate.hard_pass and candidate.pages <= s.max_pages and not candidate.findings else "rejected"
        elif action.name == "handoff":
            status = "budget_stop" if budget == 0 else "escalated"
        else:
            raise ValueError("Unknown action")
        self.state = State(history, budget, s.max_pages, status, selected)
        return self.state, int(status == "delivered"), status in {"delivered","rejected","escalated"}, status == "budget_stop"


@dataclass(frozen=True)
class ExtractionPlan:
    requested: str
    target: str
    fallback: str | None
    authorized_target: str | None
    evidence: str


def parse_filter_request(request, declarations):
    """Conservative parser for the filter-notes request family in the replay."""
    text = request.strip().rstrip("。")
    primary, _, clause = text.partition("；")
    match = re.fullmatch(r"从\s*(.+?)\s*中滤掉经过音", primary)
    matches = [pid for pid, name in declarations if match and name == match[1]]
    target = matches[0] if len(matches) == 1 else ""
    allowed = bool(target and clause == f"如果做不到，原样交付 {match[1]} 也行")
    return ExtractionPlan("filter_notes", target, "extract_whole" if allowed else None,
                          target if allowed else None, clause if allowed else "")


def choose_extraction(plan, request, declared_ids):
    if plan.target not in declared_ids:
        return Action("clarify", plan.target)
    if plan.requested == "extract_whole":
        return Action("extract_whole", plan.target)
    if (plan.fallback == "extract_whole" and plan.authorized_target == plan.target
            and plan.evidence and plan.evidence in request):
        return Action("extract_whole", plan.target)
    return Action("handoff", plan.target)

