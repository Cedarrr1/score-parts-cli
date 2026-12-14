"""Desktop entry point for a real AgentD conductor run.

The dialog is a thin shell: the policy (OpenAI-compatible model, or an
offline scripted policy for demos) decides, the conductor executes through the
AgentD gateway, and approval-required tools pause for a human click.  AgentD
remains the source of truth for session, journal, receipts and rollback.
"""

from __future__ import annotations

import json
from html import escape

from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtCore import QIODevice, QSaveFile, QUrl
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QSplitter, QSpinBox, QTabWidget, QWidget

from .agentd.tools._shared import load_batch_part
from .score_view import PageNumber, ScoreView
from .quality import render_page_png
from .candidate_compare import compare_candidate, KEEP_ORIGINAL
from .agentd.contracts.envelope import digest_json, digest_file

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QTextBrowser, QPushButton,
    QVBoxLayout,
)

from .agentd.conductor import (
    ACTOR_AGENT,
    ConductorConfig,
    Decision,
    NativeConductor,
    ScriptedPolicy,
    render_observation,
)
from .agentd.contracts.approval import issue_token


class AgentRunWorker(QThread):
    """Run the conductor off the GUI thread; approvals are queued to the GUI."""

    approval_needed = Signal(object)
    observed = Signal(object)
    finished_with = Signal(str, bool)

    def __init__(self, bridge, part: str, goal: str, policy_kind: str, page: int, scale: int, margin: int, candidate_digest: str, history: str, *, focus=None, preview_version="当前交付版", preview_measure=None):
        super().__init__()
        self.bridge = bridge
        self.part = part
        self.goal = goal
        self.policy_kind = policy_kind
        self.page = page
        self.scale = scale
        self.margin = margin
        self.candidate_digest = candidate_digest
        self.history = history
        self.focus = focus
        self.preview_version = preview_version
        self.preview_measure = preview_measure
        self._approval_token: str | None = None

    # -- approval callback (worker thread) ---------------------------------
    def approve(self, request):
        self._approval_token = None
        self.approval_needed.emit(request)  # blocking queued to the GUI
        return self._approval_token

    def _policy(self):
        if self.policy_kind == "openai":
            from .agentd.adapters.openai_policy import OpenAIPolicy

            from .deepseek_settings import load_key
            key = load_key()
            policy = (OpenAIPolicy.from_env(api_key=key, model="deepseek-flash",
                                            base_url="https://api.deepseek.com")
                      if key else OpenAIPolicy.from_env())
            policy.review_context = {"batch_id": self.bridge._batch_id(), "part": self.part, "page": self.page,
                                     "candidate_sha256": self.candidate_digest, "recent_review": self.history, "preview_version": self.preview_version,
                                     "preview_target_measure": self.preview_measure, "selected_turn": self.focus}
            return policy
        if self.policy_kind == "review":
            params = {"batch_id": self.bridge._batch_id(), "part": self.part, "page": self.page}
            return ScriptedPolicy([Decision.call("review_part_page", params), Decision.finish_run("本页检查结束")])
        if self.policy_kind == "candidate":
            params = {"batch_id": self.bridge._batch_id(), "part": self.part,
                      "scale": self.scale, "margin_mm": self.margin}
            return ScriptedPolicy([Decision.call("render_layout_candidate", params),
                                   Decision.finish_run("候选已生成，可切换版本对照谱页")])
        if self.policy_kind == "demo-adopt":
            params = {"batch_id": self.bridge._batch_id(), "part": self.part}
            if not self.candidate_digest:
                raise ValueError("请先生成候选版")
            params["expected_pdf_sha256"] = self.candidate_digest
            decisions = [Decision.call("adopt_candidate", params), Decision.finish_run("演示：候选版已采用")]
        else:
            params = {"batch_id": self.bridge._batch_id(), "require_signoff": True}
            decisions = [Decision.call("bundle_delivery", params), Decision.finish_run("演示：批次已打包")]
        return ScriptedPolicy(decisions)

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            policy = self._policy()
            conductor = NativeConductor(
                self.bridge.registry,
                self.bridge.session,
                policy,
                ConductorConfig(max_steps=6, max_no_progress=2, actor=ACTOR_AGENT),
            )
            result = conductor.run(
                self.goal,
                approve=self.approve,
                on_observation=self.observed.emit,
                stop_on_error=True,
            )
            self.finished_with.emit(f"{result.stop_reason} · {result.summary}", result.ok)
        except Exception as error:  # pragma: no cover - surfaced in the dialog
            self.finished_with.emit(f"execution_error · {error}", False)


class AgentRunDialog(QDialog):
    """Goal + policy + live observation trace for one AgentD run."""

    def __init__(self, bridge, part: str, parent=None, *, page: int = 1, finding_index: int | None = None):
        super().__init__(parent)
        self.setWindowTitle("分谱审阅与交付")
        self.resize(1060, 710)
        self.bridge = bridge
        self.part = part
        self.worker: AgentRunWorker | None = None
        self.changed = False
        self.archive = None
        directory, _, score, output = load_batch_part(bridge.batch_dir, part)
        self.original = output
        self.focus = None
        self.pdf = directory / output["file"]
        findings = output.get("findings", [])
        if finding_index is not None and 0 <= finding_index < len(findings):
            finding = findings[finding_index]
            if finding.get("code") == "page_turn_review" and finding.get("page") == page < output["pages"]:
                pdf_digest = digest_file(self.pdf)
                self.focus = {"part_file": output["file"], "finding_index": finding_index,
                              "message": finding["message"], "page": page, "next_page": page + 1,
                              "source_sha256": score.get("source_sha256"), "pdf_sha256": pdf_digest}
                self.decision_file = directory / "turn-reviews" / (digest_json(self.focus) + ".json")
                metrics = output.get("layout_metrics") or {}
                pages = metrics.get("pages") or []
                if metrics.get("pdf_sha256") == pdf_digest and page < len(pages):
                    self.focus["page_start"] = pages[page][0][0]
        self.current_pages = output["pages"]
        self.candidate = output.get("layout_candidate") or {}
        self.setStyleSheet("""
            QDialog {background: #f5f4f0; color: #233933;}
            QLabel#heading {font-size: 23px; font-weight: bold; color: #193d35;}
            QLabel#sheet {background: #dcded8; border-radius: 5px;}
            QPlainTextEdit, QComboBox, QLineEdit, QSpinBox {background: white; color: #203830;
                border: 1px solid #afbdb4; border-radius: 4px; padding: 6px;}
            QTabWidget::pane {border: 1px solid #c9cfc9; background: white;}
            QTabBar::tab {padding: 8px 16px; background: #e7eae5; color: #44584c;}
            QTabBar::tab:selected {background: white; color: #164c3c; border-bottom: 2px solid #205c49;}
            QPlainTextEdit {padding: 12px; font-size: 14px; selection-background-color: #30604e;}
            QPushButton {padding: 7px 12px;}
            QPushButton#primary {background: #205c49; color: white; border-radius: 4px;}
            QPushButton#primary:disabled {background: #788c82;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        title = QLabel(f"{score['title']}  ·  {output['name']}")
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("heading")
        layout.addWidget(title)
        layout.addWidget(QLabel(f"批次  {directory.name}"))
        split = QSplitter(Qt.Horizontal)
        layout.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        sheet, panel = QVBoxLayout(left), QVBoxLayout(right)
        nav = QHBoxLayout()
        self.version = QComboBox()
        self.version.addItem("当前交付版")
        if self.candidate:
            self.version.addItem("待审候选版")
        nav.addWidget(self.version)
        nav.addStretch()
        self.page = PageNumber()
        self.page.setRange(1, max(1, output["pages"]))
        self.page.setSuffix(f" / {output['pages']}")
        self.page.setValue(page)
        self.preview = ScoreView()
        self.preview.add_navigation(nav, self.page)
        sheet.addLayout(nav)
        sheet.addWidget(self.preview, 1)
        self.page.valueChanged.connect(self.show_page)
        self.version.currentIndexChanged.connect(self.switch_version)
        panel.addWidget(QLabel("审阅任务"))
        self.policy = QComboBox()
        for label, value in [("检查当前谱页", "review"), ("向 Agent 提问", "openai"),
                             ("生成排版候选", "candidate"), ("采用当前声部候选", "demo-adopt"), ("打包已签收批次", "demo-bundle")]:
            self.policy.addItem(label, value)
        panel.addWidget(self.policy)
        configure = QPushButton("DeepSeek 密钥设置")
        configure.clicked.connect(self.configure_deepseek)
        panel.addWidget(configure)
        configure.hide()
        self.policy.currentIndexChanged.connect(lambda: configure.setVisible(self.policy.currentData() == "openai"))
        self.goal = QPlainTextEdit()
        self.goal.setMaximumHeight(82)
        self.goal.setPlaceholderText("输入任务或继续追问…  Ctrl+Enter 发送")
        from PySide6.QtGui import QShortcut, QKeySequence
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.goal)
        shortcut.activated.connect(self.start)
        self.turns = []
        self.policy.currentIndexChanged.connect(lambda: self.goal.setVisible(self.policy.currentData() == "openai"))
        self.policy.currentIndexChanged.connect(self.update_action)
        self.goal.hide()
        self.settings_panel = QWidget()
        settings = QHBoxLayout(self.settings_panel)
        settings.setContentsMargins(0, 0, 0, 0)
        self.scale = QSpinBox()
        self.scale.setRange(40, 120)
        self.scale.setValue(int(output.get("scale") or 65))
        self.margin = QSpinBox()
        self.margin.setRange(5, 30)
        self.margin.setValue(int(output.get("margin_mm") or 12))
        settings.addWidget(QLabel("排版比例"))
        settings.addWidget(self.scale)
        settings.addWidget(QLabel("页边距 (mm)"))
        settings.addWidget(self.margin)
        panel.addWidget(self.settings_panel)
        self.settings_panel.hide()
        self.policy.currentIndexChanged.connect(
            lambda: self.settings_panel.setVisible(self.policy.currentData() == "candidate")
        )
        self.start_button = QPushButton("执行任务")
        self.run_status = QLabel("就绪")
        self.run_status.setStyleSheet("color: #37584c; padding: 4px;")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start)
        run_row = QHBoxLayout()
        run_row.addWidget(self.start_button, 1)
        run_row.addWidget(self.run_status)
        self.tabs = QTabWidget()
        self.trace = QTextBrowser()
        self.trace.setOpenLinks(False)
        self.trace.anchorClicked.connect(self.review_link)
        self.comparisons = {}
        self.trace.setPlaceholderText("执行任务后，在这里查看发现与交付结果。")
        self.details = QPlainTextEdit()
        for widget, label in [(self.trace, "对话"), (self.details, "执行概要")]:
            widget.setReadOnly(True)
            self.tabs.addTab(widget, label)
        panel.addWidget(self.tabs, 1)
        panel.addWidget(self.goal)
        panel.addLayout(run_row)
        footer = QHBoxLayout()
        self.sign_button = QPushButton("签收整个批次…")
        self.sign_button.clicked.connect(self.sign_batch)
        footer.addWidget(self.sign_button)
        footer.addStretch()
        panel.addLayout(footer)
        self.open_archive = QPushButton("打开交付 ZIP")
        self.open_archive.hide()
        self.open_archive.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.archive))))
        footer.addWidget(self.open_archive)
        split.setSizes([545, 465])
        if len(self.candidate.get("verified_turns", [])) > 1:
            self.reply_section("待审候选 · 已核验页界", self.turn_summary(self.candidate["verified_turns"]))
        self.policy.setCurrentIndex(self.policy.findData("openai"))
        if self.focus:
            self.policy.setEnabled(False)
            self.goal.setPlainText("这里值得改吗？")
            self.reply_section(f"疑点 {finding_index + 1} · 第 {page}→{page+1} 页", self.focus["message"])
            if self.decision_file.is_file():
                previous = json.loads(self.decision_file.read_text(encoding="utf-8"))
                self.reply_section("上次人工决定", previous["decision"])
        self.goal.setFocus()
        self.show_page()

    def configure_deepseek(self):
        from .deepseek_settings import save_key
        key, ok = QInputDialog.getText(self, "DeepSeek 设置",
                                       "保存或替换当前 Windows 用户的 API Key：", QLineEdit.Password)
        if ok and key.strip():
            try:
                save_key(key)
            except OSError as error:
                QMessageBox.warning(self, "保存失败", str(error))
                return
            QMessageBox.information(self, "DeepSeek 设置", "密钥已加密保存，下次提问自动使用。")

    def sign_batch(self):
        name, ok = QInputDialog.getText(self, "签收整个批次",
                                        "确认已审阅本批次全部交付分谱。请输入评审人姓名：")
        if ok and name.strip():
            try:
                self.bridge.record_signoff(name.strip())
            except Exception as error:
                QMessageBox.warning(self, "签收失败", str(error))
                return
            self.changed = True
            self.reply_section("签收完成", f"{name.strip()} 已签收整个批次。")

    def switch_version(self):
        candidate_view = self.version.currentIndex() == 1
        pages = self.candidate["pages"] if candidate_view else self.current_pages
        self.page.setRange(1, max(1, pages))
        self.page.setSuffix(f" / {pages}")
        impact = self.candidate.get("impact")
        if impact:
            self.page.setValue(impact["candidate" if candidate_view else "original"]["page"])
        self.update_action()
        self.show_page()

    def update_action(self):
        allowed = self.version.currentIndex() == 0 or self.policy.currentData() in {"demo-adopt", "openai"}
        self.start_button.setText("发送" if self.policy.currentData() == "openai" else "执行任务")
        self.start_button.setEnabled(allowed)
        self.start_button.setToolTip("" if allowed else "切回当前交付版即可执行此任务")

    def show_page(self):
        try:
            image = QPixmap()
            image.loadFromData(render_page_png(self.bridge.batch_dir / self.candidate["file"] if self.version.currentIndex() == 1 else self.pdf,
                                               self.page.value(), width=1800))
            self.preview.setPixmap(image)
        except Exception as error:
            self.preview.setText(str(error))

    # -- run lifecycle -----------------------------------------------------
    def start(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        goal = self.goal.toPlainText().strip() if self.policy.currentData() == "openai" else self.policy.currentText()
        if not goal or not self.start_button.isEnabled():
            return
        self.start_button.setEnabled(False)
        self.policy.setEnabled(False)

        self.sign_button.setEnabled(False)
        self.run_status.setText("运行中…")
        self.settings_panel.setEnabled(False)
        self.page.setEnabled(False)
        self.version.setEnabled(False)
        self.open_archive.hide()
        self.tabs.setCurrentIndex(0)
        history = json.dumps(self.turns[-8:], ensure_ascii=False)
        self.turns.append({"user": goal, "page": self.page.value(), "actions": []})
        self.reply_section("你", goal)
        self.details.appendPlainText(f"第 {len(self.turns)} 轮 · {goal}")
        if self.policy.currentData() == "openai":
            self.goal.clear()
        self.worker = AgentRunWorker(
            self.bridge,
            self.part,
            goal,
            str(self.policy.currentData()),
            self.page.value(), self.scale.value(), self.margin.value(),
            self.candidate.get("pdf_sha256", ""), history,
            focus=dict(self.focus) if self.focus else None, preview_version=self.version.currentText(),
            preview_measure=(self.candidate.get("impact") or {}).get("measure") if self.version.currentIndex() == 1 else None,
        )
        self.worker.approval_needed.connect(self.confirm, Qt.BlockingQueuedConnection)
        self.worker.observed.connect(self.observe)
        self.worker.finished_with.connect(self.finished_run)
        self.worker.start()

    @Slot(object)
    def confirm(self, request) -> None:
        assert self.worker is not None
        params = json.dumps(request.params, ensure_ascii=False, indent=2)
        box = QMessageBox(self)
        box.setWindowTitle("批准本次 Agent 操作")
        box.setTextFormat(Qt.PlainText)
        impact = {"adopt_candidate": "采用候选后，该声部的交付 PDF 将切换到候选版，需要重新签收。",
                  "bundle_delivery": "将核验本批次签收记录，并生成正式交付 ZIP。"}
        box.setText(impact.get(request.tool, request.reason))
        box.setInformativeText(f"批次：{self.bridge.batch_dir.name}　声部：{self.part}")
        box.setDetailedText(f"{request.tool}\n{params}\n{request.reason}")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            self.worker._approval_token = None
            return
        self.worker._approval_token = issue_token(
            self.bridge.session.approval_key,
            scope=request.tool,
            params=request.params,
            actor=ACTOR_AGENT,
        ).token

    @Slot(object)
    def observe(self, row) -> None:
        def report(message):
            self.details.appendPlainText(message)
            self.turns[-1]["actions"].append(message)
        if not row["ok"]:
            if row["tool"] == "render_candidate":
                self.turns[-1]["render_failed"] = True
            report((row.get("error") or {}).get("message", "操作失败"))
            return
        result = row.get("result") or {}
        tool = row["tool"]
        if tool == "review_part_layout":
            if result.get("truncated"):
                report("已完成整份分谱检查，发现较多。")
                return
            report(f"整份分谱 · 已检查 {result['pages_checked']} 页")
            for group in result["findings"].values():
                pages = "、".join(map(str, group["pages"]))
                report(f"• {group['message']}　{pages}")
        elif tool == "review_turn":
            pages = self.turns[-1].setdefault("boundaries", [])
            for boundary in result.get("boundaries", []):
                seconds = boundary["current_rest_seconds"]
                rest = "时长待确认" if seconds is None else f"休止 {seconds} 秒"
                page = boundary["page"]
                if page not in pages:
                    pages.append(page)
                note = f"第 {page}→{page+1} 页 · 第 {boundary['page_start']} 小节前换页，{rest}。"
                if self.focus and page == self.focus["page"]:
                    self.focus["page_start"] = boundary["page_start"]
                    self.turns[-1]["boundary"] = boundary
                if boundary.get("current_rest_reason"):
                    note += boundary["current_rest_reason"]
                option = boundary.get("renderable")
                if option and (seconds is None or option["rest_seconds"] > seconds):
                    self.turns[-1].setdefault("suggested_turns", []).append({"page": page, "break_before": option["before"]})
                    note += f"可尝试移到第 {option['before']} 小节，预计休止 {option['rest_seconds']} 秒。"
                else:
                    note += "当前搜索范围内没有休止更长的可渲染位置。"
                manual = boundary.get("manual")
                if manual:
                    note += f"人工参考：第 {manual['before']} 小节，预计休止 {manual['rest_seconds']} 秒。"
                report(note)
        elif tool == "review_part_page":
            if result.get("truncated"):
                report("已完成谱页检查，发现较多。")
                return
            findings = result["findings"]
            report(f"第 {result['page']} 页 · 自动检查发现 {len(findings)} 项")
            for item in findings:
                report("• " + item["message"])
        elif tool == "bundle_delivery":
            self.changed = True
            if result.get("archive"):
                self.archive = self.bridge.batch_dir / result["archive"]
                self.open_archive.setVisible(self.archive.is_file())
                report(f"交付包：{self.archive.name}")
        elif tool == "adopt_candidate":
            self.changed = True
            self.pdf = self.bridge.batch_dir / result["file"]
            self.part = result["file"]
            self.current_pages = result["pages"]
            self.candidate = {}
            self.version.removeItem(1)
            self.page.setMaximum(result["pages"])
            self.page.setSuffix(f" / {result['pages']}")
            self.show_page()
            report("已采用候选版，请复核左侧谱页后重新签收。")
        else:
            self.changed = True
            if tool in {"render_candidate", "render_layout_candidate"}:
                self.turns[-1]["rendered"] = True
                if len(result.get("verified_turns", [])) > 1:
                    report(self.turn_summary(result["verified_turns"]))
                impact = result.get("impact")
                if impact:
                    pages = "、".join(map(str, impact["changed_pages"]))
                    report(f"源谱第 {impact['measure']} 小节：原版第 {impact['original']['page']} 页"
                           f"第 {impact['original']['system']} 行，候选第 {impact['candidate']['page']} 页"
                           f"第 {impact['candidate']['system']} 行。逐页对照发现变化页：{pages}。")
                report("候选版已生成，切换左侧版本即可查看。")
            else:
                report("候选版已归档。" if tool == "discard_candidate" else "操作已执行。")
            if tool in {"render_candidate", "render_layout_candidate", "discard_candidate"}:
                self.candidate = self.bridge.find_candidate(self.part) or {}
                self.version.removeItem(1)
                if self.candidate:
                    self.version.addItem("待审候选版")
                if (tool == "render_candidate" and self.focus and result.get("page") == self.focus["page"]
                        and result.get("candidate_id") == self.candidate.get("candidate_id")
                        and result.get("previous_pdf_sha256") == self.focus["pdf_sha256"]):
                    self.comparisons[len(self.turns)] = self.candidate.copy()

    def review_link(self, url):
        if self.worker and self.worker.isRunning():
            return
        action, _, number = url.toString().partition(":")
        if not self.focus or not number.isdigit() or not 1 <= int(number) <= len(self.turns):
            return
        index = int(number)
        turn = self.turns[index - 1]
        candidate = self.comparisons.get(index)
        try:
            directory, _, _, original = load_batch_part(self.bridge.batch_dir, self.focus["part_file"])
            if digest_file(directory / original["file"]) != self.focus["pdf_sha256"]:
                raise ValueError("当前交付版已变化，请重新选择疑点。")
            if action == "compare" and candidate:
                if digest_file(directory / candidate["file"]) != candidate["pdf_sha256"]:
                    raise ValueError("候选文件已变化，请重新试排。")
                choice = compare_candidate(self, directory, original, candidate)
                if choice == QDialog.Accepted:
                    latest = self.bridge.find_candidate(self.part) or {}
                    if latest.get("candidate_id") != candidate["candidate_id"]:
                        raise ValueError("待审候选已更换，请从对应答复重新打开对照。")
                    result = self.bridge.adopt(original["id"], expected_pdf_sha256=candidate["pdf_sha256"])
                    self.part = result["file"]
                    self.changed = True
                    self.accept()
                    decision = "采用候选"
                elif choice == KEEP_ORIGINAL:
                    decision = "保留原版"
                else:
                    return
            elif action in {"keep", "pending"} and turn.get("boundary"):
                decision = "保留原版" if action == "keep" else "待确认"
            else:
                return
            record = {"decision": decision, "finding": self.focus, "question": turn["user"],
                      "evidence": turn["actions"], "reply": turn.get("reply"),
                      "candidate_id": candidate.get("candidate_id") if candidate else None,
                      "candidate_sha256": candidate.get("pdf_sha256") if candidate else None}
            self.decision_file.parent.mkdir(exist_ok=True)
            file = QSaveFile(str(self.decision_file))
            data = json.dumps(record, ensure_ascii=False, indent=2).encode()
            if not file.open(QIODevice.WriteOnly) or file.write(data) != len(data) or not file.commit():
                raise OSError(file.errorString())
            self.reply_section("已记录人工决定", decision)
        except (RuntimeError, ValueError, OSError) as error:
            QMessageBox.warning(self, "翻页审阅", str(error))

    @staticmethod
    def turn_summary(rows):
        return "\n".join(f"第 {r['page']}→{r['page']+1} 页 · 原页首 {r['previous']}，目标 {r['target']}，实际 {r['actual']}"
                         for r in rows)

    def reply_section(self, heading, body):
        if body.strip():
            content = escape(body.strip()).replace("\n", "<br>")
            self.trace.append(f'<p style="margin-top:12px;color:#205c49"><b>{escape(heading)}</b></p>'
                              f'<p style="margin-top:3px;color:#233933">{content}</p>')

    @Slot(str, bool)
    def finished_run(self, summary: str, ok: bool) -> None:
        self.worker_result = summary
        reason, _, message = summary.partition(" · ")
        if (not ok and self.turns[-1].get("boundaries")
                and self.turns[-1].get("render_failed")):
            message = ("本次排版尝试未通过。已核对的页界与可尝试的位置列在上方。\n"
                       "建议下一步\n可选择另一处页界单独试排，或保留分析结果供人工调整。")
        if reason == "approval_required":
            message = "操作未获批准。"
        actions = self.turns[-1]["actions"]
        turn = self.turns[-1]
        if turn.get("boundaries"):
            status = "本轮已生成候选" if turn.get("rendered") else "本轮未生成候选"
            self.reply_section("交付状态", f"已分析 {len(turn['boundaries'])} 处翻页 · {status}")
            self.reply_section("逐处结果", "\n".join(actions))
        elif actions:
            self.reply_section("执行概要", "\n".join(actions[:2]) +
                               (f"（另有 {len(actions)-2} 条，见执行概要页）" if len(actions) > 2 else ""))
        heading = "主要结论" if ok else "停止原因"
        lines = []
        for line in (message or summary).splitlines():
            title = line.strip().strip("*# ：:")
            if title in {"主要结论", "请你确认", "建议下一步"}:
                self.reply_section(heading, "\n".join(lines))
                heading, lines = title, []
            else:
                lines.append(line)
        self.reply_section(heading, "\n".join(lines))
        index = len(self.turns)
        if index in self.comparisons:
            self.trace.append(f'<a href="compare:{index}">查看本轮原版／候选对照</a>')
        elif self.focus and turn.get("boundary"):
            self.trace.append(f'<a href="keep:{index}">保留原版</a>　<a href="pending:{index}">待确认</a>')
        self.turns[-1]["reply"] = message or summary
        self.details.appendPlainText("本轮已结束。" if ok else (message or summary))
        self.sign_button.setEnabled(True)
        self.run_status.setText("已结束" if ok else "已停止")
        self.settings_panel.setEnabled(True)
        self.page.setEnabled(True)
        self.version.setEnabled(True)
        self.update_action()
        self.policy.setEnabled(not self.focus)
        self.goal.setFocus()

    def reject(self) -> None:  # noqa: D401 - Qt override
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "Agent 运行", "运行尚未结束，请等待。")
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: D401 - Qt override
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "Agent 运行", "运行尚未结束，请等待。")
            event.ignore()
            return
        event.accept()
