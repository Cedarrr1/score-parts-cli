"""Desktop multi-objective layout session."""
from dataclasses import asdict
from PySide6.QtCore import QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QMessageBox,
                               QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox, QVBoxLayout)
from .multi_layout import generate
from .layout_preferences import explain_conflict
from .layout_task import FieldHistory
from .task_controller import Phase, TaskController


class Search(QThread):
    progress = Signal(int)

    def __init__(self, *args, refine=None):
        super().__init__()
        self.args = args
        self.refine = refine
        self.error = None

    def run(self):
        try:
            self.result = generate(*self.args, self.progress.emit, self.isInterruptionRequested,
                                   refine=self.refine)
        except Exception as error:
            self.error = str(error)


class LayoutDialog(QDialog):
    def __init__(self, parent, directory, source, score, original):
        super().__init__(parent)
        self.directory = directory
        self.setWindowTitle("多目标排版 · " + original["name"])
        self.setMinimumWidth(560)
        self.rows = []
        self.choices = []
        self.source = source
        self.score = score
        self.original = original
        from .task_memory import references
        head = next(references(score, original["id"]), None)
        origins = head["origins"] if head and head["candidate"]["file"] == original.get("file") else {}
        self.controller = TaskController(original["id"], original.get("layout_preferences"), origins)
        self.local_pool = None
        self.comparison = []
        self.review_key = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        from .task_memory import versions
        self.versions = QComboBox()
        self.versions.addItem("选择已保存的偏好")
        for event, label, prefs in versions(score, original["id"]):
            self.versions.addItem(f"#{event}  {label}", (event, prefs))
        if self.versions.count() > 1:
            form.addRow("恢复历史偏好", self.versions)
            self.versions.activated.connect(self.recall)
        self.priority = QComboBox()
        self.priority.addItems(["均衡", "省纸", "大谱表", "翻页"])
        form.addRow("优先目标", self.priority)
        self.secondary = QComboBox()
        self.secondary.addItems(["无", "省纸", "大谱表", "翻页"])
        form.addRow("其次", self.secondary)
        self.fields = {}
        for key, label in (("pages", "最多页数"), ("preferred_pages", "期望页数"),
                           ("fallback_pages", "原上限无解时允许页数"),
                           ("staff", "最低谱表高度（mm）"), ("preferred_staff", "期望谱表高度（mm）"),
                           ("rest", "最短翻页休止（秒）"), ("preferred_rest", "期望翻页休止（秒）")):
            control = QSpinBox() if "pages" in key else QDoubleSpinBox()
            control.setRange(0, 9999)
            control.setSpecialValueText("不限")
            self.fields[key] = control
            form.addRow(label, control)
        layout.addLayout(form)
        self.feedback = QLineEdit()
        self.feedback.setPlaceholderText("例如：最多四页，谱表至少5mm")
        line = QHBoxLayout()
        line.addWidget(self.feedback)
        apply = QPushButton("更新偏好")
        line.addWidget(apply)
        self.ai = QPushButton("AI 解析")
        self.ai.setAutoDefault(False)
        self.ai.setToolTip("发送当前偏好和要求，涉及历史时附带本声部近期版本和反馈")
        self.ai.clicked.connect(self.parse_ai)
        line.addWidget(self.ai)
        layout.addLayout(line)
        self.status = QLabel("正在试排")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.listing = QListWidget()
        layout.addWidget(self.listing)
        tools = QHBoxLayout()
        self.focus = QSpinBox()
        self.focus.setRange(0,9999)
        self.focus.setSpecialValueText("全部页界")
        self.focus.setPrefix("仅第 ")
        self.focus.setSuffix(" 页后")
        self.mode = QComboBox()
        self.mode.addItems(["固定谱行","局部换行"])
        self.mode.setToolTip("局部换行仅调整指定页界前后各两行的小节分配")
        self.refine = QPushButton("比较分页")
        self.review = QPushButton("AI 初评")
        self.review.setToolTip("向配置的模型发送偏好、页界和验收指标")
        back = QPushButton("全部方案")
        for button in (self.refine,self.review,back):
            button.setAutoDefault(False)
        for widget in (self.focus,self.mode,self.refine,self.review,back):
            tools.addWidget(widget)
        layout.addLayout(tools)
        self.refine.clicked.connect(self.compare_pages)
        self.review.clicked.connect(self.review_pages)
        back.clicked.connect(self.refresh)
        self.focus.valueChanged.connect(self.change_scope)
        self.mode.currentIndexChanged.connect(self.change_scope)
        self.mode.setEnabled(False)
        actions = QHBoxLayout()
        self.preview = QPushButton("预览 PDF")
        self.adopt = QPushButton("采用选中方案")
        cancel = QPushButton("取消")
        for button in (self.preview, self.adopt, cancel, apply):
            button.setAutoDefault(False)
            if button != apply:
                actions.addWidget(button)
        layout.addLayout(actions)
        self.search = Search(directory, source, score, original)
        self.search.progress.connect(lambda n: self.status.setText(
            f"基础试排 {n}/27" if n <= 27 else f"动态规划分页复验 {n-27}"))
        self.search.finished.connect(self.ready)
        self.listing.currentRowChanged.connect(self.enable)
        self.feedback.textChanged.connect(self.edit_draft)
        self.preview.clicked.connect(self.open_pdf)
        self.adopt.clicked.connect(self.confirm_selection)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.update_preferences)
        self.feedback.returnPressed.connect(self.update_preferences)
        self.render_state()
        self.candidate_parents = {}
        self.feedback.setToolTip("当前约束来源 / 查看#12来源 / 恢复#12的父版 / 只撤销页数修改 / 只撤销谱表高度修改 / 只撤销翻页休止修改 / 只撤销优先目标修改")
        for key, control in self.fields.items():
            control.valueChanged.connect(lambda value, k=key: self.manual(k, value))
        self.priority.currentTextChanged.connect(lambda v: self.manual("priority", v))
        self.secondary.currentTextChanged.connect(lambda v: self.manual("secondary", v))
        self.enable()
        self.search.start()

    @property
    def reference(self):
        return self.controller.state.reference

    @property
    def grant(self):
        return self.controller.state.grant

    def edit_draft(self, text):
        self.controller.draft(text)
        if text.strip():
            self.enable()
        else:
            self.refresh()

    def manual(self, key, value):
        try:
            self.controller.manual(key, value)
        except ValueError as exc:
            self.render_state()
            self.status.setText(str(exc))
            return
        self.render_state()
        self.refresh()

    def confirm_selection(self):
        try:
            self.selected()
            row=self.choices[self.listing.currentRow()]
            self.ticket = self.controller.authorize(self.controller.revision, row, self.rows,
                                                    complete=self.complete, base=getattr(self, "base", None))
        except (ValueError,OSError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()

    def change_scope(self):
        self.controller.scope(self.focus.value(), self.mode.currentIndex())
        self.render_state()
        self.local_pool=None
        self.refresh()

    def compare_pages(self):
        if self.search.isRunning() or self.controller.state.pending:
            return
        base = None
        if self.listing.currentRow() >= 0:
            base = self.choices[self.listing.currentRow()]
        if self.reference:
            from .task_memory import checked_reference
            try:
                ref = checked_reference(self.directory.parent, self.score, self.original["id"], self.reference)
            except (ValueError, OSError) as error:
                self.status.setText(str(error))
                return
            part = ref["candidate"]
            if not part.get("systems") or "spacing_system" not in (part.get("layout") or {}):
                self.status.setText("历史版本缺少谱行映射或间距，请重新试排")
                return
            historical = dict(self.original, scale=part["scale"], margin_mm=part["margin"],
                              layout=part["layout"], layout_metrics=dict(pages=part["systems"]))
            base = dict(part=historical, pages=part["pages"], baseline_staff=part.get("staff"))
        if not base:
            self.status.setText("请先选择参考方案或指定历史版本")
            return
        if base["pages"] <= self.controller.state.focus:
            self.status.setText("所选版本没有该页界")
            return
        self.base = base
        self.listing.clear()
        self.choices = []
        self.comparison = []
        self.goal = self.controller.pagination_goal()
        self.snapshot = self.controller.begin_search()
        self.local_pool = [] if self.controller.state.focus else None
        self.search = Search(self.directory, self.source, self.score, base["part"], refine=self.goal)
        self.search.finished.connect(self.show_paths)
        self.status.setText("正在复验分页方案…")
        self.search.start()
        self.enable()

    def show_paths(self):
        if not self.controller.finish_search(self.snapshot):
            self.refresh()
            return
        self.enable()
        if self.search.error:
            self.status.setText(self.search.error)
            return
        rows, failures = self.search.result
        if self.controller.state.focus:
            floor = self.base.get("baseline_staff", self.base.get("staff_mm"))
            if not floor:
                self.status.setText("参考谱表高度未知，请先重新试排")
                return
            rows = [r for r in rows if r["staff_mm"] >= floor-.03]
            if self.controller.state.reflow and rows:
                failures = ["局部换行后请核对谱行密度与翻页位置",*failures]
        def identity(row):
            part = row["part"]
            return part["scale"], part["margin_mm"], part["layout"]

        for i, row in enumerate(rows):
            existing = next((r for r in self.rows if identity(r) == identity(row)), None)
            if existing:
                rows[i] = existing
            elif not self.controller.state.focus:
                self.rows.append(row)
        if self.controller.state.focus:
            self.local_pool = rows
        for row in rows:
            self.candidate_parents[row["part"]["file"]]=self.reference or self.candidate_parents.get(
                self.base["part"]["file"])
        self.refresh()
        pool = rows if self.controller.state.focus else [self.base] + rows
        evidence = rows if self.controller.state.focus else self.rows
        self.comparison = self.controller.comparison(pool, evidence, complete=self.complete)
        if not self.comparison:
            self.listing.clear()
            self.choices = []
            self.enable()
            self.status.setText("没有符合门槛的分页方案。" + next(iter(failures), ""))
            return
        self.listing.clear()
        self.choices = self.comparison
        for i, row in enumerate(self.choices, 1):
            turns = row["part"]["layout_metrics"]["turns"]
            details = "、".join(f"小节{t['page_start']} ({t['rest_seconds']}秒)" if t["rest_seconds"] is not None
                               else f"小节{t['page_start']} (未知)" for t in turns)
            self.listing.addItem(f"{i} · {row['staff_mm']:.2f} mm · {details}")
        self.listing.setCurrentRow(0)
        self.status.setText(f"新增 {len(rows)} 份 · " + next(iter(failures), "可预览后选择"))
        self.enable()

    def review_pages(self):
        from .desktop import LayoutWorker
        from .layout_agent import request_action
        window = self.parent()
        if not window.ai_endpoint or not window.ai_token:
            window._ai_settings()
            if not window.ai_endpoint or not window.ai_token:
                return
        context = dict(goal=self.goal, preferences=self.preferences().context(), candidates=[])
        for i, row in enumerate(self.comparison, 1):
            metrics = row["part"]["layout_metrics"]
            context["candidates"].append(dict(id=i, staff_mm=row["staff_mm"], turns=metrics["turns"],
                                              systems=list(map(len, metrics["pages"]))))
        self.review_key = self.comparison
        self.review_revision = self.controller.revision
        self.review.setEnabled(False)
        endpoint, token = window.ai_endpoint, window.ai_token
        worker = LayoutWorker(lambda: request_action(endpoint, token, context, review=True))
        worker.setParent(window)
        worker.completed.connect(self.show_review)
        worker.failed.connect(self.status.setText)
        worker.finished.connect(self.review_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def review_finished(self):
        self.review_key = None
        self.enable()

    def show_review(self, result):
        if self.review_key is not self.comparison or self.review_revision != self.controller.revision:
            return
        args = result.get("arguments")
        index = args.get("id") if isinstance(args, dict) else None
        if result.get("tool") != "recommend" or type(index) is not int or not 1 <= index <= len(self.comparison):
            self.status.setText("初评未返回有效方案，请人工预览")
            return
        self.status.setText(f"AI 指标初评推荐 {index} · {str(args.get('message',''))[:240]}")

    def recall(self, index):
        if not index:
            return
        event, prefs = self.versions.itemData(index)
        try:
            self.controller.recall(event, prefs)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.local_pool = None
        self.render_state()
        self.versions.setCurrentIndex(0)
        self.refresh()

    def history_task(self):
        from .task_memory import references
        import shutil
        import uuid
        text = self.controller.state.pending
        try:
            from .task_memory import lineage
            import re
            index={r["event"]:r for r in references(self.score,self.original["id"])}
            query=re.fullmatch(r"查看\s*#(\d+)\s*来源",text)
            if query or text=="当前约束来源":
                if query:
                    event=query[1]
                    path=lineage(index,event)
                    details=["排版来源 "+" → ".join("#"+v for v in path)]
                    bindings=index[event]["origins"]
                else:
                    details=["当前加页权限 "+(f"{self.grant.cap} 页 → {self.grant.limit} 页"
                                           if self.grant else "未授权")]
                    bindings=self.controller.state.origins
                labels={v:k for k,v in FieldHistory.labels.items()}
                for key,source in bindings.items():
                    chain=lineage(index,source,key)
                    details.append(labels.get(key,key)+" ← "+" ← ".join("#"+v for v in chain))
                if not bindings:
                    details.append("没有可追溯的历史字段")
                self.feedback.clear()
                QMessageBox.information(self,"来源记录","\n".join(details))
                return True
            restored = {}

            def copy_snapshot(candidate):
                from copy import deepcopy
                restored.update(deepcopy(candidate["snapshot"]))
                restored["file"] = uuid.uuid4().hex + ".pdf"
                shutil.copyfile(self.directory.parent / candidate["file"], self.directory / restored["file"])
                restored.setdefault("layout_metrics", {})["pdf_sha256"] = candidate["sha"]

            task = self.controller.historical(text, index, self.directory.parent if self.directory else None,
                                              busy=self.search.isRunning(), restore=copy_snapshot)
            if not task:
                from .task_memory import verify_file
                proposal = self.controller.local_proposal(
                    list(index.values()), lambda key: verify_file(self.directory.parent, index[key])
                    if key in index else None)
                if not proposal:
                    return False
                self.review_proposal(proposal, self.decision_context())
                return True
            self.local_pool = None
            self.render_state()
            self.refresh()
            if task.op=="local":
                self.compare_pages()
            elif task.op=="restore":
                part = index[task.events[0]]["candidate"]
                self.candidate_parents[restored["file"]] = task.events[0]
                self.listing.clear()
                rests=[t.get("rest_seconds") for t in restored["layout_metrics"].get("turns",[])]
                self.choices = [dict(part=restored,pages=part["pages"],staff_mm=part.get("staff") or 0,
                                     rest=min(rests) if rests and None not in rests else None)]
                self.listing.addItem("恢复 #"+task.events[0])
                self.listing.setCurrentRow(0)
                self.enable()
        except (ValueError,OSError) as error:
            self.status.setText(str(error))
        return True

    def parse_ai(self):
        from .layout_router import local_request, model_context, decide
        if self.controller.state.pending.startswith("只撤销") or local_request(self.controller.state.pending):
            self.update_preferences()
            return
        if self.history_task():
            return
        from .desktop import LayoutWorker
        from .layout_agent import request_action

        window = self.parent()
        text = self.controller.state.pending
        if not text:
            self.status.setText("请先输入本轮排版要求")
            return
        from .task_memory import references
        try:
            context = model_context(text,references(self.score,self.original["id"]))
        except ValueError as error:
            self.status.setText(str(error))
            return
        if not window.ai_endpoint or not window.ai_token:
            window._ai_settings()
            if not window.ai_endpoint or not window.ai_token:
                return
        self.pending = self.decision_context()
        self.route_context = context
        endpoint, token = window.ai_endpoint, window.ai_token
        self.ai.setEnabled(False)
        self.ai.setText("解析中…")
        worker = LayoutWorker(lambda: decide(context, lambda ctx: request_action(
            endpoint, token, ctx, preferences=True)))
        worker.setParent(window)
        worker.completed.connect(self.confirm_ai)
        worker.failed.connect(self.status.setText)
        worker.finished.connect(self.ai_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def ai_finished(self):
        self.ai.setEnabled(True)
        self.ai.setText("AI 解析")

    def decision_context(self):
        return self.controller.revision, self.listing.currentRow()

    def confirm_ai(self, action):
        if not self.isVisible() or self.pending != self.decision_context():
            return
        from .task_memory import checked_reference
        try:
            proposal = self.controller.propose(
                self.pending[0], self.route_context, action,
                lambda key: checked_reference(self.directory.parent, self.score, self.original["id"], key))
        except (ValueError, AttributeError, OSError, TypeError) as error:
            self.status.setText(str(error))
            return
        self.review_proposal(proposal, self.pending)

    def review_proposal(self, proposal, snapshot):
        proposed = proposal.goal
        focus, event, bindings = proposal.focus, proposal.reference, dict(proposal.bindings)
        summary = (f"优先目标 {proposed.priority}\n页数上限 {proposed.pages or '不限'}"
                   f"\n期望页数 {proposed.preferred_pages or '不限'}"
                   f"\n最低谱表高度（mm） {proposed.staff or '不限'}"
                   f"\n最短翻页休止（秒） {proposed.rest or '不限'}")
        summary += (f"\n其次 {proposed.secondary}\n原上限无解时允许页数 {proposed.fallback_pages or '未授权'}"
                    f"\n期望谱表高度（mm） {proposed.preferred_staff or '不限'}"
                    f"\n期望休止（秒） {proposed.preferred_rest or '不限'}")
        summary += f"\n分页参考 {('#'+event) if event else '当前选择'} · 可调整页界 {focus or '全部'}"
        if bindings:
            summary += "\n" + "、".join(f"{k} ← #{v}" for k,v in bindings.items())
        if proposal.relation_path:
            label = "父版路径" if proposal.kind == "parent" else "字段来源"
            summary += "\n" + label + " " + " → ".join("#" + v for v in proposal.relation_path)
        if QMessageBox.question(self, "确认排版偏好", summary) == QMessageBox.Yes:
            if snapshot != self.decision_context():
                self.status.setText("参考方案已变化，请重新确认")
                return
            changed = event != self.reference or focus != self.controller.state.focus
            try:
                self.controller.confirm(proposal)
            except ValueError as error:
                self.status.setText(str(error))
                return
            if changed:
                self.local_pool = None
            self.render_state()
            self.refresh()
            if changed and (event or focus) and self.refine.isEnabled():
                self.compare_pages()

    def enable(self, *_):
        enabled = self.listing.currentRow() >= 0 and self.controller.phase in (Phase.EDIT, Phase.REVIEW)
        self.adopt.setEnabled(enabled and (not self.controller.state.focus or self.local_pool is not None))
        self.preview.setEnabled(enabled)
        self.review.setEnabled(enabled and len(self.comparison)>1 and self.review_key is None)
        self.refine.setEnabled(bool(enabled or self.reference) and not self.search.isRunning()
                               and not self.controller.state.pending)

    def preferences(self):
        return self.controller.state.goal

    def render_state(self):
        from PySide6.QtCore import QSignalBlocker
        state = self.controller.state
        controls = [self.priority, self.secondary, self.focus, self.mode, self.feedback, *self.fields.values()]
        blockers = [QSignalBlocker(widget) for widget in controls]
        try:
            self.priority.setCurrentText(state.goal.priority)
            self.secondary.setCurrentText(state.goal.secondary)
            self.focus.setValue(state.focus)
            self.mode.setCurrentIndex(int(state.reflow))
            self.mode.setEnabled(bool(state.focus))
            self.refine.setText(f"比较 #{state.reference} 分页" if state.reference else "比较分页")
            self.feedback.setText(state.pending)
            for key, field in self.fields.items():
                field.setValue(getattr(state.goal, key))
        finally:
            for blocker in blockers:
                blocker.unblock()
        self.enable()

    def update_preferences(self):
        if self.history_task():
            return
        text = self.controller.state.pending
        if not text:
            return
        try:
            index = self.listing.currentRow()
            reference = self.choices[index] if index >= 0 else None
            self.controller.rule(text, reference)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.render_state()
        self.refresh()
        if text.startswith(("保存为", "命名为")):
            self.status.setText("采用后记录版本名")

    def ready(self):
        if self.search.error:
            self.status.setText(self.search.error)
            return
        self.rows, self.failures = self.search.result
        self.refresh()

    @property
    def complete(self):
        return all(f in ("sparse_last_page", "tight_margin", "edge_ink") for f in self.failures)

    def refresh(self, *_):
        self.comparison = []
        if not hasattr(self, "failures"):
            return
        self.listing.clear()
        scoped = self.controller.state.focus and self.local_pool is not None
        pool = self.local_pool if scoped else self.rows
        self.choices, reason = self.controller.solve(pool, complete=self.complete)
        for row in self.choices:
            rest = "无需翻页" if row["pages"] == 1 else (
                "休止未知" if row["rest"] is None else f"最短休止 {row['rest']:g} 秒")
            self.listing.addItem(f"{row['pages']} 页    谱表 {row['staff_mm']:.2f} mm    {rest}")
        if self.choices:
            self.listing.setCurrentRow(0)
            self.status.setText(reason or f"通过检查 {len(self.rows)}/{len(self.rows)+len(self.failures)} · 推荐 {len(self.choices)} 个方案")
        elif self.rows:
            self.status.setText(reason or explain_conflict(self.rows, self.preferences()))
        else:
            self.status.setText("未找到通过检查的候选。" + next(iter(self.failures), ""))
        self.enable()

    def selected(self, *, preview=False):
        if not (self.preview if preview else self.adopt).isEnabled():
            raise ValueError("请先确认偏好并选中候选")
        from .task_memory import verify_dependencies,references
        part=self.choices[self.listing.currentRow()]["part"]
        index={r["event"]:r for r in references(self.score,self.original["id"])}
        verify_dependencies(self.directory.parent,index,self.controller.state.origins,asdict(self.preferences()),
                            self.candidate_parents.get(part["file"]))
        return part

    def open_pdf(self):
        try:
            part=self.selected(preview=True)
        except (OSError,ValueError) as exc:
            self.status.setText(str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory / part["file"])))

