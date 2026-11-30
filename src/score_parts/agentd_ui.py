"""AgentD 交付助手（桌面只读工具入口）。

在现有桌面上打开一个批次后，可直接调用 W4 只读工具：

- 独立验版 `verify_output`
- 初版/当前对照 `diff_candidates`
- 交付包审计 `audit_delivery`
- 疑点调查 `investigate`

工具回执写入用户选择的 AgentD 会话目录（`session.json` / `journal.jsonl`），
因此每次点击都有回执、可回放；界面本身不写业务规则。
"""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from . import batch as batch_module
from .agentd.contracts.envelope import ContractError
from .agentd.runtime.session import Session, SessionError
from .agentd.tools._registry import ToolError, build_default_registry


class AgentdWorker(QThread):
    """在后台线程里调用一个只读工具并回传回执。"""

    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, session_dir: Path, tool: str, params: dict, parent=None) -> None:
        super().__init__(parent)
        self.session_dir = session_dir
        self.tool = tool
        self.params = params

    def run(self) -> None:  # pragma: no cover - 线程路径由 UI 冒烟测试间接覆盖
        try:
            session = Session(self.session_dir, create=False)
            envelope = build_default_registry().call(self.tool, self.params, session=session)
            self.done.emit(envelope.to_dict())
        except (ContractError, ToolError, SessionError, OSError, ValueError) as exc:
            self.failed.emit(str(exc))


class AgentdDialog(QDialog):
    """一次桌面内的 AgentD 会话：只读工具 + 回执。"""

    def __init__(self, batch_dir: Path, part_ref: str, *, source_hint: Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AgentD 交付助手（只读）")
        self.resize(760, 620)
        self.batch_dir = Path(batch_dir).resolve()
        self.part_ref = str(part_ref)
        self.source_hint = Path(source_hint).resolve() if source_hint else None
        self.manifest = batch_module.read_manifest(self.batch_dir)
        self._worker: AgentdWorker | None = None

        root = QVBoxLayout(self)
        self.heading = QLabel()
        root.addWidget(self.heading)

        session_row = QHBoxLayout()
        session_row.addWidget(QLabel("会话目录"))
        self.session_edit = QLineEdit(str(self.default_session_dir()))
        session_row.addWidget(self.session_edit, 1)
        pick = QPushButton("选择…")
        pick.clicked.connect(self._pick_session)
        session_row.addWidget(pick)
        create = QPushButton("新建会话")
        create.clicked.connect(self._create_session)
        session_row.addWidget(create)
        open_button = QPushButton("查看会话")
        open_button.clicked.connect(self._show_session)
        session_row.addWidget(open_button)
        root.addLayout(session_row)
        self.session_info = QLabel("会话：未打开（点击任一工具会自动创建）")
        root.addWidget(self.session_info)

        buttons = QHBoxLayout()
        verify = QPushButton("独立验版")
        verify.clicked.connect(self._verify)
        buttons.addWidget(verify)
        compare = QPushButton("初版/当前对照")
        compare.clicked.connect(self._diff)
        buttons.addWidget(compare)
        audit = QPushButton("审计交付包")
        audit.clicked.connect(self._audit)
        buttons.addWidget(audit)
        buttons.addStretch()
        root.addLayout(buttons)

        finding_row = QHBoxLayout()
        finding_row.addWidget(QLabel("疑点"))
        self.finding_combo = QComboBox()
        finding_row.addWidget(self.finding_combo, 1)
        investigate = QPushButton("调查此疑点")
        investigate.clicked.connect(self._investigate)
        finding_row.addWidget(investigate)
        root.addLayout(finding_row)

        self.status = QLabel("未运行")
        root.addWidget(self.status)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        root.addWidget(self.output, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        root.addWidget(close, alignment=Qt.AlignRight)

        self._refresh()

    # -- 基础 ---------------------------------------------------------
    def default_session_dir(self) -> Path:
        return self.batch_dir.parent / f"agentd-session-{self.batch_dir.name}"

    def part_output(self) -> dict:
        for score in self.manifest.get("scores", []):
            for output in score.get("outputs", []):
                keys = {
                    str(output.get("id", "")),
                    str(output.get("name", "")),
                    str(output.get("file", "")),
                    Path(str(output.get("file", ""))).stem,
                }
                if self.part_ref in keys:
                    return output
        raise ValueError(f"批次中找不到声部：{self.part_ref}")

    def _refresh(self) -> None:
        try:
            output = self.part_output()
        except ValueError:
            output = {}
        self.heading.setText(
            f"批次：{self.batch_dir.name}　声部：{output.get('name') or self.part_ref}"
            f"（{output.get('id') or '?'}）· {output.get('pages') or '?'} 页"
        )
        self.finding_combo.clear()
        for index, finding in enumerate(output.get("findings") or []):
            self.finding_combo.addItem(
                f"#{index} {finding.get('code')} · 第 {finding.get('page')} 页 · {finding.get('message')}",
                index,
            )
        if self.finding_combo.count() == 0:
            self.finding_combo.addItem("（该声部没有疑点）", None)

    # -- 会话 ---------------------------------------------------------
    def _session_path(self) -> Path:
        return Path(self.session_edit.text().strip()).expanduser()

    def _ensure_session(self) -> Session:
        session = Session(self._session_path(), create=True)
        self.session_info.setText(
            f"会话：{session.root.name} · seq={session.seq} · 状态摘要={session.current_state_digest()[:16]}…"
        )
        return session

    def _pick_session(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择 AgentD 会话目录", str(self.batch_dir.parent))
        if directory:
            self.session_edit.setText(directory)

    def _create_session(self) -> None:
        try:
            self._ensure_session()
        except (ContractError, SessionError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "AgentD", f"无法创建会话：{exc}")

    def _show_session(self) -> None:
        self._create_session()

    # -- 工具 ---------------------------------------------------------
    def _run(self, tool: str, params: dict) -> None:
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, "AgentD", "上一个工具还在运行")
            return
        try:
            self._ensure_session()
        except (ContractError, SessionError, OSError, ValueError) as exc:
            QMessageBox.warning(self, "AgentD", f"无法创建会话：{exc}")
            return
        params = {"batch": str(self.batch_dir), "part": self.part_ref, **params}
        self.status.setText(f"正在运行：{tool}（离线，不调用模型）")
        self.output.clear()
        self._worker = AgentdWorker(self._session_path(), tool, params, self)
        self._worker.done.connect(self._show_envelope)
        self._worker.failed.connect(self._show_error)
        self._worker.finished.connect(self._worker_finished)
        self._worker.start()

    def _show_envelope(self, envelope: dict) -> None:
        self.status.setText(f"{envelope.get('tool')} · {'成功' if envelope.get('ok') else '失败'}")
        self.output.setPlainText(json.dumps(envelope, ensure_ascii=False, indent=2))

    def _show_error(self, message: str) -> None:
        self.status.setText("工具调用失败")
        self.output.setPlainText(f"❌ {message}")

    def _worker_finished(self) -> None:
        self._worker = None
        try:
            session = Session(self._session_path(), create=False)
            self.session_info.setText(
                f"会话：{session.root.name} · seq={session.seq} · 状态摘要={session.current_state_digest()[:16]}…"
            )
        except (ContractError, SessionError, OSError, ValueError):
            pass

    def _verify(self) -> None:
        self._run("verify_output", {})

    def _diff(self) -> None:
        if "previous_layout" not in self.part_output():
            QMessageBox.information(self, "AgentD", "当前声部没有“初版”记录（尚未采用过候选），先采用候选再对照")
            return
        self._run("diff_candidates", {"a": "initial", "b": "current"})

    def _audit(self) -> None:
        self._run("audit_delivery", {})

    def _investigate(self) -> None:
        index = self.finding_combo.currentData()
        if index is None:
            QMessageBox.information(self, "AgentD", "该声部没有可调查的疑点")
            return
        source = self.source_hint
        if source is None:
            filename, _ = QFileDialog.getOpenFileName(
                self, "选择该批次的原始总谱", str(self.batch_dir.parent), "MusicXML (*.musicxml *.xml *.mxl)"
            )
            if not filename:
                return
            source = Path(filename)
        self._run("investigate", {"finding_index": int(index), "source": str(source)})


__all__ = ["AgentdDialog", "AgentdWorker"]
