"""Accepted layout edits and their deterministic, session-scoped projection."""
from dataclasses import asdict, dataclass, replace

from .layout_preferences import Preferences
from .layout_task import FieldHistory, PageGrant, historical_preferences


@dataclass(frozen=True)
class TaskState:
    goal: Preferences
    stacks: tuple
    grant: PageGrant | None = None
    focus: int = 0
    reflow: bool = False
    reference: str | None = None
    pending: str = ""
    revision: int = 0

    @classmethod
    def open(cls, saved=None, origins=None):
        # A stored grant is evidence of a past decision, never a new permission.
        goal = historical_preferences(saved or {})
        return cls(goal, freeze(FieldHistory(goal, origins)))

    @property
    def origins(self):
        return {key: stack[-1][1] for key, stack in self.stacks if stack[-1][1]}


def freeze(history):
    return tuple((key, tuple(stack)) for key, stack in history.stacks.items())


@dataclass(frozen=True)
class TaskEvent:
    revision: int
    kind: str
    request: str
    goal: Preferences
    focus: int
    reflow: bool
    reference: str | None
    bindings: tuple = ()
    undo: str = ""
    trial_sha: str | None = None
    reset_origins: bool = False
    relation_path: tuple = ()


def reduce_task(state, event):
    """Only normalized edits reach this function. No file, model or widget access."""
    if event.revision != state.revision:
        raise ValueError("目标已变化，请重新确认")
    if type(event.focus) is not int or not 0 <= event.focus <= 9999:
        raise ValueError("页界无效")
    history = FieldHistory(state.goal)
    history.stacks = {k: list(stack) for k, stack in state.stacks}
    bindings = dict(event.bindings)
    if set(bindings) - history.stacks.keys():
        raise ValueError("不能继承该历史字段或授权")
    goal = event.goal
    if event.undo:
        goal = history.undo(event.undo, state.goal)
    else:
        if event.reset_origins:
            bindings = {key: bindings.get(key) for key in history.stacks}
        history.record(goal, bindings)
    # Apply the same type, range and precision checks to every input path.
    Preferences().propose(dict(tool="preferences", arguments=vars(goal)))
    grant = state.grant
    if not goal.fallback_pages:
        grant = None
    elif not grant or (grant.cap, grant.limit) != (goal.pages, goal.fallback_pages):
        if event.kind == "rule":
            allowed = state.goal.update(event.request)
            if allowed != goal:
                raise ValueError("未明确授权备用页数")
        elif event.kind not in ("manual", "fallback"):
            raise ValueError("未明确授权备用页数")
        grant = PageGrant(goal.pages, goal.fallback_pages, event.request)
    return TaskState(goal, freeze(history), grant, event.focus, event.reflow,
                     event.reference, state.pending if event.kind in ("manual", "scope", "recall") else "",
                     state.revision + 1)


def project_turn(event, state):
    """Keep the manifest's original turn format as the single persisted history."""
    bindings = dict(event.bindings)
    if event.undo:
        bindings = state.origins
    return dict(kind=event.kind, revision=state.revision, request=event.request,
                preferences=asdict(state.goal), grant=asdict(state.grant) if state.grant else None,
                bindings=bindings, sources=list(dict.fromkeys(bindings.values())),
                restored_event=event.reference, reference=event.trial_sha,
                undo_field=FieldHistory.labels.get(event.undo),
                focus=state.focus, reflow=state.reflow, relation_path=list(event.relation_path))

