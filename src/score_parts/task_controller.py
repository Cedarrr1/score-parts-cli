"""Revision-aware state machine for one part and one desktop session."""
from dataclasses import dataclass, replace, asdict
from copy import deepcopy
from .execution import Phase, Execution
from .task_state import TaskState, TaskEvent, reduce_task, project_turn
from .layout_task import FieldHistory, GoalSession, historical_preferences, bind
from .layout_router import check_sources, validate, mentions_history
from .layout_relations import Relation, relation_request, resolve_relation, state_order
from .task_memory import verify_dependencies, verify_file
from .layout_preferences import select
from .investigation import digest


@dataclass(frozen=True)
class Ticket:
    revision: int
    part: str
    file: str
    sha: str


class TaskController(Execution):
    def __init__(self, part, saved=None, origins=None):
        self.part = part
        super().__init__(TaskState.open(saved, origins))
        self._turns = []

    def _event(self, kind, request, goal, **kwargs):
        state = self.state
        return TaskEvent(self.revision, kind, request, goal,
                         kwargs.pop("focus", state.focus), kwargs.pop("reflow", state.reflow),
                         kwargs.pop("reference", state.reference), **kwargs)

    def _dispatch(self, event):
        next_state = reduce_task(self.state, event)
        turn = project_turn(event, next_state)
        self._publish(next_state)
        self._turns.append(turn)
        return next_state

    def manual(self, key, value):
        goal = self.state.goal.propose(dict(tool="preferences", arguments={key: value}))
        return self._dispatch(self._event("manual", "手动设置 " + key, goal))

    def scope(self, focus, reflow):
        return self._dispatch(self._event("scope", "调整页界范围", self.state.goal,
                                          focus=focus, reflow=bool(reflow and focus)))

    def recall(self, event, prefs):
        origins = tuple((k, event) for k in prefs if k != "fallback_pages")
        return self._dispatch(self._event("recall", "恢复历史偏好", historical_preferences(prefs),
                                          bindings=origins, reset_origins=True, focus=0,
                                          reflow=False, reference=None))

    def historical(self, text, index, batch, *, busy=False, restore=None):
        task = bind(text, list(index.values()))
        if not task:
            return None
        self.draft(text)
        if busy:
            raise ValueError("请等待当前试排完成")
        first = index[task.events[0]]
        for source in task.events:
            verify_file(batch, index[source])
        origins = {k: task.events[0] for k in first["preferences"] if k != "fallback_pages"}
        if task.op == "combine":
            origins = dict(pages=task.events[0], staff=task.events[1])
        elif task.op == "fallback":
            origins.pop("staff", None)
        elif task.op == "inherit":
            origins.pop("priority", None)
        verify_dependencies(batch, index, origins, asdict(task.preferences), task.events[0])
        if task.op == "restore":
            candidate = first["candidate"]
            if task.preferences.pages and candidate["pages"] > task.preferences.pages:
                raise ValueError("历史 PDF 超出原页数上限，旧授权已失效。请先恢复偏好并重新确认加页。")
            if not candidate.get("snapshot") or restore is None:
                raise ValueError("缺少可恢复的快照或输出位置")
            restore(candidate)
        self._dispatch(self._event(task.op, text, task.preferences, bindings=tuple(origins.items()),
                                   focus=task.focus, reflow=False, reset_origins=True,
                                   reference=task.events[0] if task.op == "local" else None))
        return task

    def rule(self, text, reference=None):
        self.draft(text)
        text = self.state.pending
        goal = self.state.goal
        if text.startswith(("保存为", "命名为")) and len(text) > 3:
            return self._dispatch(self._event("name", text, goal))
        if text.startswith("只撤销"):
            label = text[3:].removesuffix("修改")
            if label not in FieldHistory.labels:
                raise ValueError("请选择页数、谱表高度、翻页休止或优先目标")
            return self._dispatch(self._event("undo", text, goal, undo=label))
        if not text or mentions_history(text):
            raise ValueError("请明确排版要求或指定历史版本编号")
        sha = reference["part"]["layout_metrics"]["pdf_sha256"] if reference else None
        return self._dispatch(self._event("rule", text, goal.update(text, reference), trial_sha=sha))

    def local_proposal(self, refs, lookup):
        """Process explicit operations before offering any work to the model."""
        self._proposal = None
        text = self.state.pending
        order = state_order(text, self.state)
        if order:
            goal = self.state.goal.propose(dict(tool="preferences", arguments=order))
            self._proposal = self._event("state_order", text, goal)
            return self._proposal
        request = relation_request(text, list(refs))
        if request and request.field:
            return self._inherit(request, request.field, lookup)
        return None

    def _inherit(self, request, field, lookup):
        path, ref = resolve_relation(request, field, lookup)
        bindings = {field: path[-1]}
        goal = self._session().apply(self.state.pending, {}, bindings, {path[-1]: ref})
        self._proposal = self._event(request.kind, self.state.pending, goal,
                                     bindings=tuple(bindings.items()), relation_path=path)
        return self._proposal

    def propose(self, revision, context, action, lookup):
        """A model suggestion never mutates state. Only look up validated IDs."""
        if revision != self.revision or not self.state.pending or context["request"] != self.state.pending:
            raise ValueError("排版要求已变化")
        args = validate(context, check_sources(context, action))
        if context["route"] == "relation":
            request = Relation(context["anchor"], context["relation"], context["depth"],
                               context["fields"][0] if len(context["fields"]) == 1 else None)
            return self._inherit(request, args["field"], lookup)
        bindings = args.pop("bindings", {})
        event = args.pop("reference_event", None)
        focus = args.pop("focus", self.state.focus)
        if event:
            lookup(event)
        refs = {key: lookup(key) for key in set(bindings.values())}
        trial = self._session()
        proposed = trial.apply(self.state.pending, args, bindings, refs, historical=bool(event))
        self._proposal = self._event("model", self.state.pending, proposed, bindings=tuple(bindings.items()),
                                     reference=event or self.state.reference, focus=focus,
                                     reflow=self.state.reflow and bool(focus))
        return self._proposal

    def confirm(self, proposal):
        if proposal is None or proposal is not self._proposal:
            raise ValueError("请重新确认模型建议")
        return self._dispatch(proposal)

    def _session(self):
        return GoalSession(self.state.goal, self.state.grant, self.state.pending)

    def solve(self, pool, *, complete):
        return self._session().solve(pool, complete=complete and not self.state.focus)

    def comparison(self, candidates, pool, *, complete):
        # Only the whole search pool can establish that the primary cap failed.
        choices, _ = self.solve(pool, complete=complete)
        if not choices:
            return []
        goal = self.state.goal
        if goal.pages and choices[0]["pages"] > goal.pages:
            goal = replace(goal, pages=goal.fallback_pages)
        return [row for row in candidates if "staff_mm" in row and select([row], goal)]

    def pagination_goal(self):
        state = self.state
        goal = dict(minimum=state.goal.rest, target=max(state.goal.rest, state.goal.preferred_rest or 2),
                    stable=bool(state.focus), focus=state.focus)
        if state.reflow:
            goal["reflow_only"] = True
        return goal

    def manifest_fields(self):
        return dict(layout_preferences=asdict(self.state.goal), preference_history=deepcopy(self._turns))

    def authorize(self, revision, row, pool, *, complete, base=None):
        session = self._session()
        focus = self.state.focus
        self.check_ready(revision)
        part=row["part"]
        metrics=part.get("layout_metrics",{})
        if part.get("id")!=self.part or not metrics.get("pdf_sha256") or part.get("pages")!=row["pages"]:
            raise ValueError("声部或交付证据不一致")
        if session.goal.pages and row["pages"]>session.goal.pages:
            choices,_=session.solve(pool,complete=complete and not focus)
            if not any(r is row for r in choices):
                raise ValueError("不满足备用页数授权")
        elif not select([row],session.goal):
            raise ValueError("候选与当前硬约束不符")
        if focus:
            old=(base or {}).get("part",{}).get("layout_metrics",{}).get("pages",[])
            new=metrics.get("pages",[])
            if (not old or len(old)!=len(new) or len(new)!=row["pages"] or
                [i for i in range(1,len(old)) if old[i][0][0]!=new[i][0][0]] != [focus]):
                raise ValueError("实际变化超出已授权的页界")
        return self.issue(Ticket(revision, self.part, part["file"], metrics["pdf_sha256"]))

    def commit(self, ticket, directory, persist):
        def verify(token):
            file = (directory / token.file).resolve()
            if not file.is_relative_to(directory.resolve()) or not file.is_file() or digest(file) != token.sha:
                raise ValueError("文件已变化，请重新验收")
            return file
        return self.execute(ticket, verify, persist)
