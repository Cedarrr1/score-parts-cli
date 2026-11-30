"""Desktop entry point for a real AgentD conductor run.

The dialog is a thin shell: the policy (OpenAI-compatible model, or an
offline scripted policy for demos) decides, the conductor executes through the
AgentD gateway, and approval-required tools pause for a human click.  AgentD
remains the source of truth for session, journal, receipts and rollback.
"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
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

    def __init__(self, bridge, part: str, goal: str, policy_kind: str, demo_tool: str):
        super().__init__()
        self.bridge = bridge
        self.part = part
        self.goal = goal
        self.policy_kind = policy_kind
        self.demo_tool = demo_tool
        self._approval_token: str | None = None

    # -- approval callback (worker thread) ---------------------------------
    def approve(self, request):
        self._approval_token = None
        self.approval_needed.emit(request)  # blocking queued to the GUI
        return self._approval_token

    def _policy(self):
        if self.policy_kind == "openai":
            from .agentd.adapters.openai_policy import OpenAIPolicy

            return OpenAIPolicy.from_env()
        if self.policy_kind == "demo-adopt":
            params = {"batch_id": self.bridge._batch_id(), "part": self.part}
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
            )
            self.finished_with.emit(f"{result.stop_reason} · {result.summary}", result.ok)
        except Exception as error:  # pragma: no cover - surfaced in the dialog
            self.finished_with.emit(f"execution_error · {error}", False)


class AgentRunDialog(QDialog):
    """Goal + policy + live observation trace for one AgentD run."""

    def __init__(self, bridge, part: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Agent 运行")
        self.resize(720, 520)
        self.bridge = bridge
        self.part = part
        self.worker: AgentRunWorker | None = None
        self.changed = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"批次：{getattr(bridge, 'batch_dir', '')}\n声部：{part}"))
        self.goal = QLineEdit("检查当前声部，给出可以执行的下一步；需要采用或打包时暂停等我确认。")
        layout.addWidget(self.goal)
        self.policy = QComboBox()
        self.policy.addItem("模型策略（OpenAI 兼容，需 OPENAI_API_KEY）", "openai")
        self.policy.addItem("演示策略：采用当前声部候选", "demo-adopt")
        self.policy.addItem("演示策略：打包已签收批次", "demo-bundle")
        layout.addWidget(self.policy)
        self.start_button = QPushButton("运行")
        self.start_button.clicked.connect(self.start)
        layout.addWidget(self.start_button)
        self.trace = QPlainTextEdit()
        self.trace.setReadOnly(True)
        layout.addWidget(self.trace)

    # -- run lifecycle -----------------------------------------------------
    def start(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        self.start_button.setEnabled(False)
        self.policy.setEnabled(False)
        self.goal.setEnabled(False)
        self.trace.setPlainText("运行中…\n")
        self.worker = AgentRunWorker(
            self.bridge,
            self.part,
            self.goal.text().strip() or "检查当前声部",
            str(self.policy.currentData()),
            str(self.policy.currentData()),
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
        box.setText(f"{request.tool}\n{params}\n\n{request.reason}")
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
        if row.get("ok"):
            self.changed = True
        self.trace.appendPlainText(render_observation(row))
        payload = row.get("result") if row.get("ok") else row.get("error")
        self.trace.appendPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.trace.appendPlainText("")

    @Slot(str, bool)
    def finished_run(self, summary: str, ok: bool) -> None:
        self.trace.appendPlainText(("完成：" if ok else "停止：") + summary)
        self.start_button.setEnabled(True)
        self.policy.setEnabled(True)
        self.goal.setEnabled(True)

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
