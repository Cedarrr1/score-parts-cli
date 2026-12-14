"""Domain-independent field provenance, dependency traversal and revision-gated execution."""
from dataclasses import dataclass, replace
from enum import Enum


class FieldStore:
    """Keep sources alongside values. Permissions must stay outside undoable fields."""
    def __init__(self, fields, origins=None):
        self.stacks = {k: [(v, (origins or {}).get(k))] for k, v in fields.items()}

    def update(self, values, origins=None):
        for key, value in values.items():
            stack = self.stacks.setdefault(key, [])
            if not stack or value != stack[-1][0] or key in (origins or {}):
                item = (value, (origins or {}).get(key))
                if not stack or stack[-1] != item:
                    stack.append(item)

    def current(self):
        return {k: stack[-1][0] for k, stack in self.stacks.items()}

    def bindings(self):
        return {k: stack[-1][1] for k, stack in self.stacks.items() if stack[-1][1]}

    def revert(self, key):
        stack = self.stacks[key]
        if len(stack) < 2:
            raise ValueError("本次会话没有可撤销的该项修改")
        stack.pop()
        return stack[-1][0]


def walk(start, lookup, successor):
    """Yield a checked single-edge path, allowing a bounded consumer to stop early."""
    seen = set()
    node = start
    while node is not None:
        if not isinstance(node, str) or node in seen:
            raise ValueError("历史依赖缺失或存在循环")
        seen.add(node)
        record = lookup(node)
        if record is None:
            raise ValueError("历史依赖缺失或存在循环")
        yield node, record
        node = successor(record)


class Phase(Enum):
    EDIT = "edit"
    PENDING = "pending"
    RUNNING = "running"
    REVIEW = "review"
    COMMITTING = "committing"
    COMMITTED = "committed"


@dataclass(frozen=True)
class Revision:
    pending: str = ""
    revision: int = 0


class Execution:
    """A session owns a single accepted operation. Mutations invalidate the ticket."""
    def __init__(self, state=Revision()):
        self.state = state
        self.phase = Phase.EDIT
        self.ticket = None
        self.committed = None
        self._proposal = None

    @property
    def revision(self):
        return self.state.revision

    def _publish(self, state):
        if self.phase in (Phase.COMMITTING, Phase.COMMITTED):
            raise ValueError("当前会话已经提交")
        self.state = state
        self._proposal = None
        self.phase = Phase.PENDING if state.pending else Phase.EDIT
        self.ticket = None

    def draft(self, text):
        text = text.strip()
        if text != self.state.pending:
            self._publish(replace(self.state, pending=text, revision=self.revision + 1))

    def begin_search(self):
        if self.phase not in (Phase.EDIT, Phase.REVIEW):
            raise ValueError("请先确认当前要求")
        self._publish(replace(self.state, revision=self.revision + 1))
        self.phase = Phase.RUNNING
        return self.revision

    def finish_search(self, revision):
        if self.phase != Phase.RUNNING or revision != self.revision:
            return False
        self.phase = Phase.EDIT
        return True

    def check_ready(self, revision):
        if self.phase not in (Phase.EDIT, Phase.REVIEW) or revision != self.revision or self.state.pending:
            raise ValueError("目标未确认或方案已过期")

    def issue(self, ticket):
        self.check_ready(ticket.revision)
        self.ticket = ticket
        self.phase = Phase.REVIEW
        return ticket

    def execute(self, ticket, verify, persist):
        if ticket is None or ticket is not self.ticket or ticket.revision != self.revision:
            raise ValueError("提交凭据已失效")
        if self.phase == Phase.COMMITTED:
            return self.committed
        if self.phase != Phase.REVIEW:
            raise ValueError("当前无法提交")
        checked = verify(ticket)
        if ticket is not self.ticket or self.phase != Phase.REVIEW:
            raise ValueError("提交凭据已失效")
        self.phase = Phase.COMMITTING
        try:
            self.committed = persist(checked)
        except Exception:
            self.phase = Phase.EDIT
            self._publish(replace(self.state, revision=self.revision + 1))
            raise
        self.phase = Phase.COMMITTED
        return self.committed
