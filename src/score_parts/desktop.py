"""Windows-first desktop workflow for part delivery."""

from __future__ import annotations

import json
import os
import tempfile
from functools import partial
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QThread, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QTabWidget, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QDoubleSpinBox, QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .ai_client import request_page, save_review
from .investigation import digest, investigate, page_binding, region
from .layout_agent import boundary_summary, request_action, run_round
from .batch import collect_sources, layout_candidate, make_bundle, read_manifest, run_batch, save_manifest
from .engine import inspect_score
from .score_view import PageNumber, ScoreView
from .quality import render_page_png


class BatchWorker(QThread):
    progress = Signal(int, int, str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, sources, output_root, selected, scale, pattern):
        super().__init__()
        self.sources, self.output_root = sources, output_root
        self.selected, self.scale, self.pattern = selected, scale, pattern

    def run(self):
        try:
            batch = run_batch(self.sources, self.output_root, selected=self.selected,
                              scale=self.scale, filename_pattern=self.pattern,
                              on_event=lambda i, n, text: self.progress.emit(i, n, text))
            self.completed.emit(str(batch))
        except Exception as error:
            self.failed.emit(str(error))


class AgentdGenerateWorker(QThread):
    """生成主路径：agentd import + extract_batch（带会话/回执/回滚）。"""

    progress = Signal(int, int, str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, sources, output_root, selected, scale, pattern):
        super().__init__()
        self.sources, self.output_root = sources, output_root
        self.selected, self.scale, self.pattern = selected, scale, pattern
        self.bridge = None

    def run(self):
        try:
            from .agentd.bridge import AgentdBridge

            bridge = AgentdBridge.for_output(self.output_root)
            result = bridge.generate(
                self.sources,
                output_root=self.output_root,
                selected=self.selected,
                scale=self.scale,
                filename_pattern=self.pattern,
            )
            self.bridge = bridge
            self.completed.emit(str(Path(result["dir"])))
        except Exception as error:
            self.failed.emit(str(error))


class LayoutWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, work):
        super().__init__()
        self.work = work

    def run(self):
        try:
            self.completed.emit(self.work())
        except Exception as error:
            self.failed.emit(str(error))


class AiWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, batch_dir, relative_pdf, page, endpoint, token, binding, png):
        super().__init__()
        self.args = (batch_dir, relative_pdf, page, endpoint, token, binding, png)

    def run(self):
        try:
            batch_dir, relative_pdf, page, endpoint, token, binding, png = self.args
            result = request_page(batch_dir, relative_pdf, page, endpoint=endpoint,
                                 trial_token=token, consent=True, expected_binding=binding, preview_png=png)
            self.completed.emit(result)
        except Exception as error:
            self.failed.emit(str(error))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        for font_file in ("msyh.ttc", "simsun.ttc", "msjh.ttc"):
            path = Path("C:/Windows/Fonts") / font_file
            if path.exists():
                font_id = QFontDatabase.addApplicationFont(str(path))
                if font_id >= 0:
                    families = QFontDatabase.applicationFontFamilies(font_id)
                    if families:
                        QApplication.instance().setFont(QFont(families[0], 10))
                        break
        self.setWindowTitle("AI 谱务助手 · 分谱交付")
        self.resize(1200, 820)
        self.setAcceptDrops(True)
        self.settings = QSettings("score-parts", "AI-score-librarian")
        self.batch_dir: Path | None = None
        self.manifest: dict | None = None
        self.worker: QThread | None = None
        self.current_part: dict | None = None
        self.batch_sources = []
        self.bridge = None

        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)

        self.workflow_tabs = QTabWidget()
        layout.addWidget(self.workflow_tabs, 1)
        setup = QWidget()
        setup_layout = QVBoxLayout(setup)
        self.workflow_tabs.addTab(setup, "总谱与交付设置")
        import_bar = QHBoxLayout()
        add_files = QPushButton("添加总谱")
        add_files.clicked.connect(self._choose_files)
        add_folder = QPushButton("添加文件夹")
        add_folder.clicked.connect(self._choose_folder)
        clear = QPushButton("清空列表")
        clear.clicked.connect(self.import_tree_clear)
        import_bar.addWidget(add_files)
        import_bar.addWidget(add_folder)
        import_bar.addWidget(clear)
        reopen = QPushButton("打开已有批次")
        reopen.clicked.connect(self._open_batch)
        import_bar.addWidget(reopen)
        import_bar.addStretch()
        setup_layout.addLayout(import_bar)

        self.import_tree = QTreeWidget()
        self.import_tree.setHeaderLabels(["曲目 / 声部", "小节数", "状态"])
        self.import_tree.setColumnWidth(0, 550)
        self.import_tree.setColumnWidth(1, 100)
        self.import_tree.setMinimumHeight(170)
        setup_layout.addWidget(self.import_tree)
        self.selection_summary = QLabel("已选 0 个声部")
        self.selection_summary.setWordWrap(True)
        setup_layout.addWidget(self.selection_summary)
        self.import_tree.itemChanged.connect(self._selection_changed)
        self.import_tree.model().rowsInserted.connect(self._selection_changed)
        self.import_tree.model().modelReset.connect(self._selection_changed)

        settings_box = QGroupBox("交付规则")
        form = QFormLayout(settings_box)
        output_row = QHBoxLayout()
        self.output_edit = QLineEdit(self.settings.value("output", str(Path.home() / "Documents" / "分谱交付")))
        browse_output = QPushButton("选择")
        browse_output.clicked.connect(self._choose_output)
        output_row.addWidget(self.output_edit)
        output_row.addWidget(browse_output)
        form.addRow("输出根目录", output_row)
        self.pattern_edit = QLineEdit(self.settings.value("pattern", "{title} - {part}"))
        self.pattern_edit.setToolTip("可用变量：{title}、{part}、{id}")
        form.addRow("PDF 文件名", self.pattern_edit)
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(25, 100)
        self.scale_spin.setValue(int(self.settings.value("scale", 70)))
        form.addRow("谱面比例", self.scale_spin)
        preset_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("选择预设")
        self._refresh_presets()
        self.preset_combo.currentTextChanged.connect(self._load_preset)
        save_preset = QPushButton("保存当前预设")
        save_preset.clicked.connect(self._save_preset)
        preset_row.addWidget(self.preset_combo)
        preset_row.addWidget(save_preset)
        form.addRow("预设", preset_row)
        setup_layout.addWidget(settings_box)

        action_row = QHBoxLayout()
        self.run_button = QPushButton("生成并检查分谱")
        self.run_button.clicked.connect(self._run_batch)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.status = QLabel("拖入 MXL/MusicXML，或点击“添加总谱”。")
        action_row.addWidget(self.run_button)
        action_row.addWidget(self.progress, 1)
        self.statusBar().addWidget(self.status, 1)
        setup_layout.addLayout(action_row)

        splitter = QSplitter()
        self.workflow_tabs.addTab(splitter, "分谱审阅")
        splitter.setChildrenCollapsible(False)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("交付结果与质检"))
        self.result_list = QListWidget()
        self.result_list.currentItemChanged.connect(self._select_pdf)
        left_layout.addWidget(self.result_list, 1)
        self.findings_list = QListWidget()
        self.findings_list.setWordWrap(True)
        self.findings_list.setSpacing(3)
        self.findings_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.findings_list.currentItemChanged.connect(self._select_finding)
        self.findings_list.itemDoubleClicked.connect(lambda _item: self._investigate())
        self.findings_list.setToolTip("双击疑点，核对对应谱面")
        left_layout.addWidget(QLabel("当前声部的疑点"))
        left_layout.addWidget(self.findings_list, 2)
        self.agent_run_button = QPushButton("与 Agent 讨论当前声部")
        self.agent_run_button.setStyleSheet("background: #205c49; color: white; padding: 8px; border-radius: 4px")
        self.agent_run_button.clicked.connect(self._open_agent_run)
        left_layout.addWidget(self.agent_run_button)
        actions = QHBoxLayout()
        self.signoff_button = QPushButton("评审签收")
        self.signoff_button.clicked.connect(self._signoff)
        inspect = QPushButton("核对选中疑点")
        inspect.clicked.connect(self._investigate)
        actions.addWidget(inspect)
        actions.addWidget(self.signoff_button)
        more = QPushButton("更多操作")
        menu = QMenu(more)
        for label, callback in [
            ("标记疑点为已处理", self._resolve_finding),
            ("多目标交互排版", self._multi_layout),
            ("单声部重排与对照", self._compare_layout), ("撤回选中声部的重排", self._undo_layout),
            ("用自然语言调整", self._layout_agent), ("打开本地报告", self._open_report),
            ("交付验版与审计", self._open_agentd), ("人工打包交付", self._bundle),
        ]:
            menu.addAction(label, callback)
        more.setMenu(menu)
        actions.addWidget(more)
        left_layout.addLayout(actions)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        page_row = QHBoxLayout()
        page_row.addWidget(QLabel("PDF 页面"))
        self.preview = ScoreView()
        self.page_spin = PageNumber()
        self.page_spin.setRange(1, 1)
        self.page_spin.valueChanged.connect(self._show_page)
        self.preview.add_navigation(page_row, self.page_spin)
        open_pdf = QPushButton("打开 PDF")
        open_pdf.clicked.connect(self._open_pdf)
        page_row.addWidget(open_pdf)
        self.ai_button = QCheckBox("AI 检查此页")
        self.ai_button.clicked.connect(self._ai_review)
        page_row.addWidget(self.ai_button)
        ai_settings = QPushButton("AI 设置")
        ai_settings.clicked.connect(self._ai_settings)
        page_row.addWidget(ai_settings)
        page_row.addStretch()
        right_layout.addLayout(page_row)
        self.preview.setText("选择声部以查看谱面")
        right_layout.addWidget(self.preview, 1)
        right_layout.addWidget(QLabel("滚轮上下阅读   ·   Ctrl + 滚轮缩放   ·   左键拖动   ·   双击恢复整页"))
        self.ai_endpoint = os.environ.get("SCORE_PARTS_AI_URL") or self.settings.value("ai_endpoint", "")
        self.ai_token = os.environ.get("SCORE_PARTS_AI_TRIAL_TOKEN", "")
        splitter.addWidget(right)
        splitter.setSizes([390, 790])

    def _refresh_presets(self):
        self.preset_combo.clear()
        self.preset_combo.addItem("选择预设")
        self.settings.beginGroup("presets")
        self.preset_combo.addItems(self.settings.childKeys())
        self.settings.endGroup()

    def _save_preset(self):
        name, accepted = QInputDialog.getText(self, "保存预设", "预设名称")
        if accepted and name.strip():
            self.settings.setValue(f"presets/{name.strip()}", [self.output_edit.text(),
                                   self.pattern_edit.text(), self.scale_spin.value()])
            self._refresh_presets()
            self.preset_combo.setCurrentText(name.strip())

    def _load_preset(self, name):
        if name == "选择预设":
            return
        data = self.settings.value(f"presets/{name}")
        if isinstance(data, list) and len(data) == 3:
            self.output_edit.setText(str(data[0]))
            self.pattern_edit.setText(str(data[1]))
            self.scale_spin.setValue(int(data[2]))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self._add_paths([Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()])

    def _choose_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "选择总谱", "", "MusicXML (*.mxl *.musicxml *.xml);;所有文件 (*)")
        self._add_paths([Path(item) for item in files])

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择总谱文件夹")
        if folder:
            self._add_paths([Path(folder)])

    def _choose_output(self):
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", self.output_edit.text())
        if folder:
            self.output_edit.setText(folder)

    def import_tree_clear(self):
        self.import_tree.clear()

    def _add_paths(self, paths):
        self.workflow_tabs.setCurrentIndex(0)
        existing = {self.import_tree.topLevelItem(i).data(0, Qt.UserRole)
                    for i in range(self.import_tree.topLevelItemCount())}
        for source in collect_sources(paths):
            absolute = str(source.resolve())
            if absolute in existing:
                continue
            existing.add(absolute)
            try:
                info = inspect_score(source)
                item = QTreeWidgetItem([f"{info['title']}  ·  {source.name}", "", "可处理"])
                item.setData(0, Qt.UserRole, absolute)
                for part in info["parts"]:
                    child = QTreeWidgetItem([part["name"], str(part["measures"]), part["id"]])
                    child.setData(0, Qt.UserRole, part["id"])
                    child.setCheckState(0, Qt.Checked)
                    item.addChild(child)
            except Exception as error:
                item = QTreeWidgetItem([source.name, "", f"无法读取：{error}"])
                item.setData(0, Qt.UserRole, absolute)
            self.import_tree.addTopLevelItem(item)
            if item.childCount():
                item.setExpanded(True)

    def _selection_changed(self, *_args):
        groups = []
        count = 0
        for i in range(self.import_tree.topLevelItemCount()):
            item = self.import_tree.topLevelItem(i)
            names = [item.child(j).text(0) for j in range(item.childCount())
                     if item.child(j).checkState(0) == Qt.Checked]
            count += len(names)
            if names:
                groups.append(item.text(0).split("  ·  ")[0] + "：" + "、".join(names))
        summary = "；".join(groups)
        self.selection_summary.setText(f"已选 {count} 个声部 · {summary[:160]}")
        self.selection_summary.setToolTip(summary)

    def _run_batch(self):
        paths, selected = [], {}
        for index in range(self.import_tree.topLevelItemCount()):
            item = self.import_tree.topLevelItem(index)
            source = item.data(0, Qt.UserRole)
            paths.append(Path(source))
            if item.childCount():
                ids = [item.child(i).data(0, Qt.UserRole) for i in range(item.childCount())
                       if item.child(i).checkState(0) == Qt.Checked]
                if not ids:
                    QMessageBox.warning(self, "未选声部", f"请为 {Path(source).name} 至少选择一个声部。")
                    return
                selected[source] = ids
        if not paths:
            QMessageBox.information(self, "没有总谱", "请先添加总谱文件。")
            return
        output = Path(self.output_edit.text()).expanduser()
        self.settings.setValue("output", str(output))
        self.settings.setValue("pattern", self.pattern_edit.text())
        self.settings.setValue("scale", self.scale_spin.value())
        self.run_button.setEnabled(False)
        self.ai_button.setEnabled(False)
        self.progress.setRange(0, len(paths))
        self.progress.setValue(0)
        self.worker = AgentdGenerateWorker(paths, output, selected, self.scale_spin.value(), self.pattern_edit.text())
        self.batch_sources = paths
        self.worker.progress.connect(self._progress)
        self.worker.completed.connect(self._batch_done)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(lambda: (self.run_button.setEnabled(True), self.ai_button.setEnabled(True)))
        self.worker.start()

    def _progress(self, index, total, message):
        self.progress.setValue(index - 1)
        self.status.setText(f"{index}/{total} · {message}")

    def _batch_done(self, directory):
        self.progress.setValue(self.progress.maximum())
        self.batch_dir = Path(directory)
        bridge = getattr(self.worker, "bridge", None)
        if bridge is not None:
            self.bridge = bridge
        self._reload_results()
        for source in self.batch_sources:
            if source.is_file():
                self.settings.setValue(f"sources/{digest(source)}", str(source.resolve()))
        failed = sum(item["status"] == "failed" for item in self.manifest["scores"])
        self.status.setText(f"已生成：{self.batch_dir}；失败 {failed} 份。请审阅报告。")

    def _worker_error(self, message):
        self.status.setText(message)
        QMessageBox.critical(self, "处理失败", message)

    def _open_batch(self):
        if self.worker and self.worker.isRunning():
            return
        path, _ = QFileDialog.getOpenFileName(self, "打开批次清单", "", "manifest.json (manifest.json)")
        if path:
            try:
                batch = Path(path).parent
                manifest = read_manifest(batch)
                from .agentd.bridge import AgentdBridge

                self.bridge = AgentdBridge.for_batch(batch)
                self.batch_dir = batch
                self.batch_sources = []
                scores = manifest["scores"]
                linked = None
                if len(scores) == 1:
                    linked = self._find_batch_source(scores[0])
                    if linked:
                        self.bridge.attach(batch, source=linked)
                        self.batch_sources.append(linked)
                self._reload_results()
                if linked:
                    self.status.setText(f"已自动关联总谱 · {linked.name}")
            except Exception as error:
                self._worker_error(str(error))

    def _find_batch_source(self, score):
        expected = score.get("source_sha256")
        registered = self.bridge.source_path()
        if not expected:
            return registered
        key = f"sources/{expected}"
        candidates = [registered, self.settings.value(key)]
        name = Path(score["source"]).name
        for root in (self.batch_dir, self.batch_dir.parent, self.batch_dir / "sources"):
            candidates.extend([root / name, *root.glob("*.musicxml"), *root.glob("*.mxl"), *root.glob("*.xml")])
        sessions = self.batch_dir.parent / ".agentd"
        candidates.extend(sessions.glob(f"*/case/sources/score-{expected[:12]}.*"))
        for candidate in dict.fromkeys(candidates):
            if candidate:
                path = Path(candidate)
                if path.is_file() and digest(path) == expected:
                    self.settings.setValue(key, str(path.resolve()))
                    return path
        return None

    def _source(self, score):
        for source in self.batch_sources:
            if source.name == score["source"] and source.is_file():
                from .investigation import digest
                if not score.get("source_sha256") or digest(source) == score["source_sha256"]:
                    return source
        if self.bridge is not None:
            from .investigation import digest
            registered = self.bridge.source_path()
            if registered is not None:
                if not score.get("source_sha256") or digest(registered) == score["source_sha256"]:
                    return registered
        path, _ = QFileDialog.getOpenFileName(self, "选择该批次的原始总谱", "", "总谱 (*.xml *.musicxml *.mxl)")
        if path:
            self.batch_sources.append(Path(path))
            return Path(path)

    def _reload_results(self):
        self.workflow_tabs.setCurrentIndex(1)
        self.manifest = read_manifest(self.batch_dir)
        self.result_list.clear()
        for score in self.manifest["scores"]:
            if score["status"] == "failed":
                item = QListWidgetItem(f"失败 · {Path(score['source']).name} · {score['error']}")
                item.setFlags(Qt.ItemIsEnabled)
                self.result_list.addItem(item)
            for part in score["outputs"]:
                item = QListWidgetItem(f"{score['title']} · {part['name']} · {part['pages']} 页 · {len(part['findings'])} 项疑点")
                item.setData(Qt.UserRole, part["file"])
                self.result_list.addItem(item)
        if self.result_list.count():
            self.result_list.setCurrentRow(0)

    def _select_pdf(self, current, _previous):
        self.current_part = None
        self.findings_list.clear()
        self.preview.setText("选择一份 PDF 预览")
        if not current or not self.manifest:
            return
        relative = current.data(Qt.UserRole)
        for score in self.manifest["scores"]:
            for part in score["outputs"]:
                if part["file"] == relative:
                    self.current_part = part
                    self.page_spin.blockSignals(True)
                    self.page_spin.setRange(1, max(1, part["pages"]))
                    self.page_spin.setSuffix(f" / {part['pages']}")
                    self.page_spin.setValue(1)
                    self.page_spin.blockSignals(False)
                    self._show_page()
                    self._list_findings()
                    return

    def _list_findings(self):
        self.findings_list.clear()
        if not self.current_part:
            return
        for index, issue in enumerate(self.current_part["findings"]):
            prefix = "AI 建议" if issue["source"] == "ai" else "程序检查"
            severity = {"review": "待核对", "warning": "提醒", "error": "错误"}.get(issue["severity"], issue["severity"])
            text = f"第 {issue['page'] or '?'} 页 · {severity} · {prefix}\n{issue['message']}"
            if issue["source"] == "ai" and not region(issue.get("region")):
                text += " · 仅有页码"
            if issue["resolved"]:
                text += "  ✓ 已处理"
            item = QListWidgetItem(text)
            item.setToolTip("\n".join(filter(None, (issue.get("evidence"), issue.get("check")))))
            item.setData(Qt.UserRole, index)
            self.findings_list.addItem(item)

    def _select_finding(self, item, _previous):
        if item and self.current_part:
            page = self.current_part["findings"][item.data(Qt.UserRole)].get("page")
            if page:
                self.page_spin.setValue(page)
                self._show_page()

    def _show_page(self):
        if not self.current_part or not self.batch_dir:
            return
        try:
            image = render_page_png(self.batch_dir / self.current_part["file"], self.page_spin.value(), width=1800)
            pixmap = QPixmap()
            pixmap.loadFromData(image)
            item = self.findings_list.currentItem()
            box = None
            if item:
                issue = self.current_part["findings"][item.data(Qt.UserRole)]
                if issue.get("page") == self.page_spin.value():
                    bound = issue.get("binding")
                    score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
                    if not bound or bound == page_binding(self.batch_dir, score, self.current_part, issue["page"]):
                        box = region(issue.get("region"))
            if box:
                x, y, right, bottom = [round(v * n) for v,n in zip(box,(pixmap.width(),pixmap.height())*2)]
                painter = QPainter(pixmap)
                painter.setPen(QPen(QColor("#d84b18"), 3))
                painter.drawRect(x, y, right-x, bottom-y)
                painter.end()
            self.preview.setPixmap(pixmap)
            if box:
                self.preview.centerOn((x + right) / 2, (y + bottom) / 2)
        except Exception as error:
            self.preview.setText(f"无法预览：{error}")

    def _investigate(self):
        item = self.findings_list.currentItem()
        if not item or not self.current_part:
            QMessageBox.information(self, "调查此疑点", "请先选中一条疑点。")
            return
        issue = self.current_part["findings"][item.data(Qt.UserRole)]
        score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
        try:
            source = self._source(score)
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                path, report = investigate(self.batch_dir, score, self.current_part, issue, source)
            finally:
                QApplication.restoreOverrideCursor()
            if report.get("region") and not report.get("context"):
                issue["region"] = report["region"]
            if not score.get("source_sha256") and report.get("events"):
                score["source_sha256"] = report["binding"]["source_sha256"]
            if report.get("events") and (not issue.get("binding") or not issue["binding"].get("source_sha256")):
                issue["binding"] = report["binding"]
            issue["investigation"] = path.relative_to(self.batch_dir.resolve()).as_posix()
            save_manifest(self.batch_dir, self.manifest)
            self._show_page()
            context = report.get("context")
            if context:
                selected = self._investigation_context(path, report)
                if selected is not None:
                    followup = dict(issue, measure_index=selected, selection_source="user",
                                    parent_investigation=issue["investigation"])
                    QApplication.setOverrideCursor(Qt.WaitCursor)
                    try:
                        path, report = investigate(self.batch_dir, score, self.current_part, followup, source)
                    finally:
                        QApplication.restoreOverrideCursor()
                    issue["investigation_followup"] = path.relative_to(self.batch_dir.resolve()).as_posix()
                    save_manifest(self.batch_dir, self.manifest)
                else:
                    return
            dialog = QMessageBox(self)
            dialog.setWindowTitle("调查此疑点")
            dialog.setText(report["verdict"] + " · " + report["reason"])
            dialog.setInformativeText(f"第 {issue.get('page')} 页 · 小节 {report.get('measure_number', '待定位')}\n{path}")
            crop = path.parent / "final.png"
            if crop.exists():
                dialog.setIconPixmap(QPixmap(str(crop)).scaledToWidth(320, Qt.SmoothTransformation))
            candidate = None
            if issue.get("code") == "page_turn_review" and 1 <= (issue.get("page") or 0) < self.current_part["pages"]:
                candidate = dialog.addButton("指定小节试排翻页", QMessageBox.ActionRole)
            elif report.get("region") and issue.get("code") in {"sparse_last_page", "tight_margin", "dense_layout"}:
                candidate = dialog.addButton("比较排版候选", QMessageBox.ActionRole)
            folder = dialog.addButton("查看证据文件", QMessageBox.ActionRole)
            dialog.addButton(QMessageBox.Close)
            dialog.exec()
            if dialog.clickedButton() == folder:
                os.startfile(path.parent)
            elif candidate and dialog.clickedButton() == candidate:
                if issue.get("code") == "page_turn_review":
                    self._compare_layout(turn=issue["page"])
                else:
                    self._compare_layout(investigation=True)
        except Exception as error:
            self._worker_error(str(error))

    def _investigation_context(self, path, report):
        context = report["context"]
        dialog = QDialog(self)
        dialog.setWindowTitle("调查此疑点")
        layout = QVBoxLayout(dialog)
        summary = QLabel(report["verdict"] + " · " + report["reason"])
        summary.setWordWrap(True)
        layout.addWidget(summary)
        candidates = None
        if context["type"] == "page_turn":
            images = QHBoxLayout()
            layout.addLayout(images)
            for item in context["pages"]:
                column = QVBoxLayout()
                images.addLayout(column)
                numbers = [m["measure_number"] or str(m["measure_index"]) for m in item["measures"]]
                suffix = "页末" if item is context["pages"][0] else "页首"
                column.addWidget(QLabel(f"第 {item['page']} 页 · {suffix} · 小节 " + "、".join(numbers)))
                picture = QLabel()
                picture.setPixmap(QPixmap(str(path.parent / item["file"])).scaledToWidth(
                    420, Qt.SmoothTransformation))
                column.addWidget(picture)
            for m in context.get("boundary_measures", []):
                words = " · " + "、".join(m["words"]) if m["words"] else ""
                layout.addWidget(QLabel(f"小节 {m['number']} · 实音 {m['pitched']} · 休止 {m['rests']}"
                                        f" · 延音标记 {m['ties']}{words}"))
            if context.get("timing_reason"):
                tempo = context["last_encoded_quarter_bpm"]
                seconds = context["rest_seconds"]
                timing = f"四分音符速度 {tempo} bpm · " if tempo else ""
                if seconds is not None:
                    timing += f"交界显式休止约 {seconds} 秒 · "
                label = QLabel(timing + context["timing_reason"])
                label.setWordWrap(True)
                layout.addWidget(label)
        else:
            items = context["measures"]
            previews = QHBoxLayout()
            layout.addLayout(previews)
            for name, file in [("原提示区域", "final.png"), ("候选小节", None)]:
                column = QVBoxLayout()
                previews.addLayout(column)
                column.addWidget(QLabel(name))
                picture = QLabel()
                column.addWidget(picture)
                if file and (path.parent / file).exists():
                    picture.setPixmap(QPixmap(str(path.parent / file)).scaledToWidth(
                        360, Qt.SmoothTransformation))
            if items:
                candidates = QComboBox()
                for m in items:
                    staff = "、".join(map(str, m["overlapping_staves"])) or "谱表间"
                    number = m["measure_number"] or str(m["measure_index"])
                    candidates.addItem(f"谱行 {m['system'] or '?'} · 小节 {number}"
                                       f"（源谱序号 {m['measure_index']}） · 谱表 {staff}",
                                       m["measure_index"])
                def show_candidate(index):
                    picture.setPixmap(QPixmap(str(path.parent / items[index]["file"])).scaledToWidth(
                        360, Qt.SmoothTransformation))
                candidates.currentIndexChanged.connect(show_candidate)
                show_candidate(0)
                layout.addWidget(candidates)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        folder = buttons.addButton("查看证据文件", QDialogButtonBox.ActionRole)
        folder.clicked.connect(lambda: os.startfile(path.parent))
        if candidates is not None:
            choose = buttons.addButton("核查所选小节", QDialogButtonBox.AcceptRole)
            choose.clicked.connect(dialog.accept)
        elif context["type"] == "page_turn" and context["pages"]:
            compare = buttons.addButton("指定小节试排翻页", QDialogButtonBox.ActionRole)
            compare.clicked.connect(lambda: dialog.done(2))
        agent = buttons.addButton("用自然语言调整", QDialogButtonBox.ActionRole)
        agent.clicked.connect(lambda: dialog.done(3))
        layout.addWidget(buttons)
        action = dialog.exec()
        if action == 2:
            self._compare_layout(turn=context["pages"][0]["page"])

        elif action == 3:
            self._open_agent_run()
        if action == QDialog.Accepted and candidates is not None:
            return candidates.currentData()
        return None

    def _resolve_finding(self):
        item = self.findings_list.currentItem()
        if not item or not self.current_part:
            return
        self.current_part["findings"][item.data(Qt.UserRole)]["resolved"] = True
        save_manifest(self.batch_dir, self.manifest)
        self._list_findings()

    def _open_pdf(self):
        if not self.current_part or not self.batch_dir:
            self.status.setText("请先在交付结果中选择声部。")
            return
        path = (self.batch_dir / self.current_part["file"]).resolve()
        if not path.is_relative_to(self.batch_dir.resolve()) or not path.is_file():
            self._worker_error("当前分谱 PDF 不可用")
            return
        try:
            os.startfile(path)
        except OSError as error:
            self._worker_error(str(error))

    def _ai_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("AI 服务设置")
        form = QFormLayout(dialog)
        endpoint = QLineEdit(self.ai_endpoint)
        token = QLineEdit(self.ai_token)
        token.setEchoMode(QLineEdit.Password)
        form.addRow("服务地址", endpoint)
        form.addRow("试用令牌（本次会话）", token)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.ai_endpoint = endpoint.text().strip()
            self.ai_token = token.text().strip()
            self.settings.setValue("ai_endpoint", self.ai_endpoint)

    def _ai_review(self):
        self.ai_button.setChecked(False)
        if not self.current_part or not self.batch_dir:
            QMessageBox.information(self, "选择页面", "请先选择一份 PDF 和页码。")
            return
        if not self.ai_endpoint.strip() or not self.ai_token.strip():
            page = self.page_spin.value()
            indices = [i for i,f in enumerate(self.current_part["findings"]) if f.get("page")==page]
            if indices:
                self.findings_list.setCurrentRow(indices[0])
            self.status.setText(f"第 {page} 页有 {len(indices)} 条已有提示。配置服务地址和令牌后可在线检查。")
            return
        page = self.page_spin.value()
        score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
        try:
            binding = page_binding(self.batch_dir, score, self.current_part, page)
            png = render_page_png(self.batch_dir / self.current_part["file"], page)
            if binding != page_binding(self.batch_dir, score, self.current_part, page):
                raise ValueError("PDF 已变化，请重新检查")
        except Exception as error:
            self._worker_error(str(error))
            return
        confirm = QMessageBox(self)
        confirm.setWindowTitle("确认上传此页")
        confirm.setText(f"上传这张 PNG、曲名 {score['title']}、声部 {self.current_part['name']} 和页码 {page}？")
        thumb = QPixmap()
        thumb.loadFromData(png)
        confirm.setIconPixmap(thumb.scaledToHeight(360, Qt.SmoothTransformation))
        confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        confirm.setDefaultButton(QMessageBox.No)
        if confirm.exec() != QMessageBox.Yes:
            return
        self.ai_button.setEnabled(False)
        self.run_button.setEnabled(False)
        self.worker = AiWorker(self.batch_dir, self.current_part["file"], page,
                               self.ai_endpoint, self.ai_token, binding, png)
        self.worker.completed.connect(self._ai_done)
        self.worker.failed.connect(self._worker_error)
        self.worker.finished.connect(lambda: (self.ai_button.setEnabled(True), self.run_button.setEnabled(True)))
        self.worker.start()

    def _ai_done(self, review):
        try:
            save_review(self.batch_dir, review)
            self.manifest = read_manifest(self.batch_dir)
            if self.current_part:
                selected = self.current_part["file"]
                self.current_part = next(p for s in self.manifest["scores"] for p in s["outputs"]
                                         if p["file"] == selected)
                self._list_findings()
                self._show_page()
            self.status.setText(f"第 {review['binding']['page']} 页检查完成，{len(review['findings'])} 条建议已归档。")
        except Exception as error:
            self._worker_error(str(error))

    def _replace_layout(self, score, replacement, *, memory=None):
        from .task_memory import record
        from copy import deepcopy
        row = self.result_list.currentRow()
        if memory is not None and read_manifest(self.batch_dir) != self.manifest:
            raise ValueError("批次已变化，请重新打开")
        manifest = deepcopy(self.manifest)
        score = next(s for s in manifest["scores"] if self.current_part in s["outputs"])
        if memory is not None:
            record(score, self.batch_dir, self.current_part, replacement, **memory)
        score["outputs"][score["outputs"].index(self.current_part)] = replacement
        manifest["reviewed"] = False
        save_manifest(self.batch_dir, manifest)
        self.manifest = manifest
        self._reload_results()
        self.result_list.setCurrentRow(row)

    def _multi_layout(self):
        from .layout_dialog import LayoutDialog

        if not self.current_part or (self.worker and self.worker.isRunning()):
            return
        batch = self.batch_dir.resolve()
        original = self.current_part
        score = next(s for s in self.manifest["scores"] if original in s["outputs"])
        source = self._source(score)
        if not source:
            return
        try:
            baseline = digest(batch / original["file"])
            revision = digest(batch / "manifest.json")
            with tempfile.TemporaryDirectory(dir=batch, ignore_cleanup_errors=True) as tmp:
                dialog = LayoutDialog(self, Path(tmp), source, score, original)
                accepted = dialog.exec()
                dialog.search.requestInterruption()
                dialog.search.wait()
                dialog.deleteLater()
                if accepted != QDialog.Accepted:
                    return
                part = dialog.selected()
                pdf = Path(tmp) / part["file"]
                if (self.batch_dir.resolve() != batch or self.current_part != original
                        or digest(batch / "manifest.json") != revision
                        or digest(batch / original["file"]) != baseline
                        or digest(source) != score["source_sha256"]
                        or digest(pdf) != part["layout_metrics"]["pdf_sha256"]):
                    raise ValueError("总谱、批次或候选已变化，请重新试排")
                parent_event = dialog.candidate_parents.get(part["file"])
                def persist(verified):
                    if verified != pdf.resolve():
                        raise ValueError("候选已经切换")
                    target = Path(tempfile.mkdtemp(prefix="layout-", dir=batch)) / pdf.name
                    verified.replace(target)
                    replacement=dict(part,file=target.relative_to(batch).as_posix(),previous_layout=original,
                                     **dialog.controller.manifest_fields())
                    self._replace_layout(score,replacement,memory=dict(candidates=dialog.rows,
                                         parent_event=parent_event,origins=dialog.controller.state.origins))
                    return replacement["file"]
                dialog.controller.commit(dialog.ticket,Path(tmp),persist)
        except Exception as error:
            self._worker_error(str(error))

    def _undo_layout(self):
        if not self.current_part:
            return
        if "layout_preferences" in self.current_part and "previous_layout" in self.current_part:
            score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
            try:
                previous = dict(self.current_part["previous_layout"])
                if "layout_preferences" in previous:
                    previous["layout_preferences"] = dict(previous["layout_preferences"], fallback_pages=0)
                self._replace_layout(score, previous, memory=dict(undo=True))
            except (ValueError, OSError) as error:
                self._worker_error(str(error))
            return
        if self.bridge is not None:
            ref = str(self.current_part.get("id") or self.current_part.get("name") or self.current_part["file"])
            try:
                result = self.bridge.revert(ref)
                self.manifest = read_manifest(self.batch_dir)
                self._reload_results()
                self.status.setText(f"已撤回 AgentD 写入：{result.get('restores') or result.get('token') or '完成'}")
                return
            except Exception as error:
                message = str(error)
                if "没有可由 agentd 撤回的写入" not in message:
                    self._worker_error(message)
                    return
        if "previous_layout" not in self.current_part:
            return
        row = self.result_list.currentRow()
        score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
        score["outputs"][score["outputs"].index(self.current_part)] = self.current_part["previous_layout"]
        self.manifest["reviewed"] = False
        save_manifest(self.batch_dir, self.manifest)
        self._reload_results()
        self.result_list.setCurrentRow(row)

    def _layout_agent(self):
        if not self.current_part or (self.worker and self.worker.isRunning()):
            return
        if not self.ai_endpoint or not self.ai_token:
            self._ai_settings()
            if not self.ai_endpoint or not self.ai_token:
                return
        batch = self.batch_dir.resolve()
        original = self.current_part
        score = next(record for record in self.manifest["scores"] if original in record["outputs"])
        source = self._source(score)
        if source is None:
            return
        page = self.page_spin.value()
        binding = page_binding(batch, score, original, page)
        history = []
        rounds = []
        candidate = None
        session_file = None
        worker = None
        class LayoutDialog(QDialog):
            def reject(self):
                if not worker or not worker.isRunning():
                    super().reject()

        dialog = LayoutDialog(self)
        dialog.setWindowTitle("用自然语言调整 · " + original["name"])
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"当前第 {page} 页 · {original['pages']} 页"))
        try:
            boundary = boundary_summary(batch, source, score, original, page)
        except Exception:
            boundary = {"pages": original["pages"], "page_start": None, "rest_seconds": None}
        minimum = QDoubleSpinBox()
        minimum.setRange(0.0, 10.0)
        minimum.setDecimals(2)
        minimum.setSingleStep(0.5)
        minimum.setSuffix(" 秒")
        minimum.setValue(0.0)
        boundary_info = QLabel()
        boundary_info.setWordWrap(True)

        def update_boundary_label():
            if boundary.get("page_start"):
                reason = boundary.get("rest_reason")
                if boundary["rest_seconds"] is None:
                    rest_text = "未知"
                elif reason and (boundary["rest_seconds"] or 0) <= 0:
                    rest_text = f"0 s（{reason}）"
                else:
                    rest_text = f"{boundary['rest_seconds']} s"
                boundary_info.setText(f"当前页界：第 {page+1} 页从第 {boundary['page_start']} 小节开始"
                                      f" · 休止 {rest_text}（门槛 {minimum.value():g} s）")
            else:
                boundary_info.setText("当前页之后没有页界，无需设置翻页门槛。")
                minimum.setEnabled(False)
        update_boundary_label()
        minimum.valueChanged.connect(update_boundary_label)
        boundary_row = QHBoxLayout()
        boundary_row.addWidget(QLabel("翻页最低休止"))
        boundary_row.addWidget(minimum)
        boundary_row.addWidget(boundary_info, 1)
        layout.addLayout(boundary_row)
        feedback = QLineEdit()
        feedback.setPlaceholderText("例如：保持页数和谱表大小，把翻页移到共同休止处")
        layout.addWidget(feedback)
        status = QLabel("反馈和小节摘要由已配置的 AI 服务处理，PDF 在本机试排；试排结果由本地工具按门槛校验。")
        status.setWordWrap(True)
        layout.addWidget(status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        send = buttons.addButton("试排", QDialogButtonBox.ActionRole)
        original_pdf = buttons.addButton("打开原版 PDF", QDialogButtonBox.ActionRole)
        preview = buttons.addButton("打开候选 PDF", QDialogButtonBox.ActionRole)
        adopt = buttons.addButton("采用候选", QDialogButtonBox.AcceptRole)
        preview.setEnabled(False)
        adopt.setEnabled(False)
        original_pdf.clicked.connect(lambda: os.startfile(batch / original["file"]))
        preview.clicked.connect(lambda: os.startfile(batch / candidate["file"]))

        def finished(result):
            nonlocal candidate
            rounds.append(result)
            session_file.write_text(json.dumps({"binding": binding, "feedback": history, "rounds": rounds},
                                               ensure_ascii=False, indent=2), encoding="utf8")
            candidate = result["candidate"]
            summary = (result["message"] if result.get("needs_clarification")
                       else "本轮生成候选，可打开 PDF 核对。" if candidate
                       else "本轮没有可采用的新候选，交付版保持原样。")
            if boundary.get("page_start"):
                summary += f"\n原版第 {page+1} 页起于源谱序号 {boundary['page_start']}"
            failed = [step["result"]["error"] for step in result["observations"] if "error" in step["result"]]
            if failed:
                summary += "\n试排反馈 · " + failed[-1]
            calls = result.get("calls") or []
            model_seconds = round(sum(call.get("seconds", 0) for call in calls), 3)
            tokens = sum(((call.get("meta") or {}).get("usage") or {}).get("total_tokens") or 0
                         for call in calls)
            summary += (f"\n模型 {len(calls)} 次调用 · 模型耗时 {model_seconds:g} s"
                        f" · 本地试排 {result.get('render_count', 0)} 次"
                        f" · 整轮 {result.get('elapsed_seconds', 0):g} s")
            if tokens:
                summary += f" · token {tokens}"
            if candidate:
                metrics = candidate["layout_metrics"]
                starts = "、".join(str(p[0][0]) for p in metrics["pages"][1:])
                summary += (f"\n候选 {candidate['pages']} 页 · 谱表 {metrics['staff_mm']:.2f} mm"
                            f" · 分页起始源序号 {starts or '无'}")
                try:
                    selected_break = boundary_summary(batch, source, score, candidate, page)
                    if selected_break.get("page_start"):
                        rest = selected_break["rest_seconds"]
                        summary += (f"\n候选页界：第 {page+1} 页从第 {selected_break['page_start']} 小节开始"
                                    f" · 休止 {rest if rest is not None else '未知'} s"
                                    f"（门槛 {minimum.value():g} s）")
                except Exception:
                    pass
            status.setText(summary)
            preview.setEnabled(candidate is not None)
            adopt.setEnabled(candidate is not None)

        def start():
            nonlocal worker, session_file, candidate
            value = feedback.text().strip()
            if not value or (worker and worker.isRunning()):
                return
            if session_file is None:
                session_file = Path(tempfile.mkdtemp(prefix="layout-session-", dir=batch)) / "session.json"
            history.append(value[:2000])
            feedback.clear()
            status.setText("正在调查和试排…")
            send.setEnabled(False)
            adopt.setEnabled(False)
            minimum.setEnabled(False)
            previous, candidate = candidate, None
            preview.setEnabled(False)
            work = partial(run_round, batch, source, score, original, previous or original, page,
                           history.copy(), partial(request_action, self.ai_endpoint, self.ai_token),
                           baseline=rounds[0]["baseline"] if rounds else None,
                           minimum_rest_seconds=float(minimum.value()))
            worker = LayoutWorker(work)
            worker.completed.connect(finished)
            worker.failed.connect(status.setText)
            close = buttons.button(QDialogButtonBox.Close)
            close.setEnabled(False)
            worker.finished.connect(lambda: (send.setEnabled(True), close.setEnabled(True),
                                               minimum.setEnabled(bool(boundary.get("page_start"))),
                                               adopt.setEnabled(candidate is not None)))
            worker.start()

        def reset_candidate():
            nonlocal candidate
            if candidate is not None:
                candidate = None
                preview.setEnabled(False)
                adopt.setEnabled(False)
                status.setText("翻页门槛已更改，请按新门槛试排。")

        minimum.valueChanged.connect(reset_candidate)
        send.clicked.connect(start)
        adopt.clicked.connect(dialog.accept)
        layout.addWidget(buttons)
        action = dialog.exec()
        if worker and worker.isRunning():
            worker.wait()
        if action != QDialog.Accepted or candidate is None:
            return
        if (self.batch_dir.resolve() != batch or self.current_part != original
                or page_binding(batch, score, original, page) != binding
                or digest(batch / candidate["file"]) != candidate["layout_metrics"]["pdf_sha256"]):
            self._worker_error("当前声部或 PDF 已变化，请重新比较候选")
            return
        candidate["layout_session"] = session_file.relative_to(batch).as_posix()
        candidate["previous_layout"] = original
        self._replace_layout(score, candidate)

    def _compare_layout(self, checked=False, *, investigation=False, turn=None):
        if not self.current_part or (isinstance(self.worker, QThread) and self.worker.isRunning()):
            return
        if self.bridge is None:
            self._worker_error("批次未接入 AgentD 会话，请重新打开批次")
            return
        score = next(s for s in self.manifest["scores"] if self.current_part in s["outputs"])
        if turn:
            page = turn
            try:
                source = self._source(score)
                if not source:
                    return
                registration = self.bridge.attach(self.batch_dir, source=source)
                ref = self.current_part["id"]
                review = self.bridge.call("review_turn", {"batch_id": registration["batch_id"],
                                                        "part": ref, "page": page})
                boundary = review.result["boundaries"][0]
                start = boundary["page_start"]
                recommendation = boundary.get("renderable")
                prompt = f"第 {page + 1} 页目前从源谱第 {start} 小节开始。"
                default = start
                current_rest = boundary.get("current_rest_seconds")
                if current_rest is not None:
                    prompt += f"当前休止约 {current_rest} 秒。"
                if recommendation and (current_rest is None or recommendation["rest_seconds"] > current_rest):
                    default = recommendation["before"]
                    prompt += f"附近可试排第 {default} 小节，休止约 {recommendation['rest_seconds']} 秒。"
                measure, ok = QInputDialog.getInt(self, "调整翻页位置", prompt + "\n新页起始小节（源谱序号）",
                                                  default, 2, self.current_part["expected_measures"])
                if not ok or measure == start:
                    return
                candidate = self.bridge.render_page_turn(ref, page, measure)
                self._review_candidate(ref, candidate)
            except Exception as error:
                self._worker_error(str(error))
            return
        scale, ok = QInputDialog.getInt(self, "单声部重排", "谱面比例", 65, 25, 100)
        if not ok:
            return
        margin, ok = QInputDialog.getInt(self, "单声部重排", "左右页边距（毫米）", 12, 6, 30)
        if not ok:
            return
        try:
            source = self._source(score)
            if not source:
                return
            if investigation:
                budget = self.manifest.setdefault("investigation_renders", {})
                key = page_binding(self.batch_dir, score, self.current_part, 1)["pdf_sha256"]
                used = budget.get(key, 0) + len(self.current_part.get("layout_attempts", []))
                if used >= 2:
                    self.status.setText("该版声部已用完两次候选试排，保留当前 PDF。")
                    return
                budget[key] = budget.get(key, 0) + 1
                save_manifest(self.batch_dir, self.manifest)
            ref = str(self.current_part.get("id") or self.current_part.get("name") or self.current_part["file"])
            candidate = self.bridge.render_layout_candidate(ref, scale=scale, margin_mm=margin, source=source)
            self._review_candidate(ref, candidate)
        except Exception as error:
            self._worker_error(str(error))

    def _review_candidate(self, ref, candidate):
        from .candidate_compare import compare_candidate
        if compare_candidate(self, self.batch_dir, self.current_part, candidate) != QDialog.Accepted:
            original_file = self.current_part["file"]
            self._reload_results()
            for row in range(self.result_list.count()):
                if self.result_list.item(row).data(Qt.UserRole) == original_file:
                    self.result_list.setCurrentRow(row)
                    break
            return
        adopted = self.bridge.adopt(ref, expected_pdf_sha256=candidate["pdf_sha256"])
        self.manifest = read_manifest(self.batch_dir)
        self._reload_results()
        for row in range(self.result_list.count()):
            item = self.result_list.item(row)
            if item.data(Qt.UserRole) == adopted.get("file"):
                self.result_list.setCurrentRow(row)
                break
        self.status.setText(
            f"已采用候选（{adopted.get('pages')} 页），旧版已存档；可撤回。"
        )

    def _open_report(self):
        if not self.batch_dir:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.batch_dir / "report.html")))

    def _open_agent_run(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "Agent 运行", "请等待当前任务结束。")
            return
        if self.bridge is None or not self.current_part:
            QMessageBox.information(self, "Agent 运行", "请先打开批次并选择声部。")
            return
        from .agent_run_ui import AgentRunDialog

        part = self.current_part
        ref = str(part["file"])
        try:
            scores = self.manifest["scores"]
            if len(scores) == 1:
                source = self._find_batch_source(scores[0]) or self._source(scores[0])
                if source:
                    expected = scores[0].get("source_sha256")
                    if expected and digest(source) != expected:
                        raise ValueError("所选文件与该批次的原始总谱不一致，请重新选择。")
                    self.bridge.attach(self.batch_dir, source=source)
                    if expected:
                        self.settings.setValue(f"sources/{expected}", str(source.resolve()))
            page = self.page_spin.value()
            selected = self.findings_list.currentItem()
            index = selected.data(Qt.UserRole) if selected else None
            if index is not None and part["findings"][index].get("page") != page:
                index = None
            dialog = AgentRunDialog(self.bridge, ref, self, page=page, finding_index=index)
        except (ValueError, OSError) as error:
            self._worker_error(str(error))
            return
        dialog.exec()
        if dialog.changed:
            self._reload_results()
            for index in range(self.result_list.count()):
                item = self.result_list.item(index)
                if item.data(Qt.UserRole) == dialog.part:
                    self.result_list.setCurrentItem(item)
                    self.page_spin.setValue(dialog.page.value())
                    break

    def _open_agentd(self):
        """在桌面内打开 AgentD 只读工具（回执写入独立会话目录）。"""
        if not self.batch_dir or not self.current_part:
            QMessageBox.information(self, "AgentD", "请先打开批次并选中一个声部。")
            return
        try:
            from .agentd_ui import AgentdDialog
        except Exception as error:  # pragma: no cover - 依赖缺失时给出可读提示
            QMessageBox.warning(self, "AgentD", f"无法加载 AgentD 界面：{error}")
            return
        part_ref = str(self.current_part.get("id") or self.current_part.get("name") or self.current_part.get("file"))
        dialog = AgentdDialog(self.batch_dir, part_ref, parent=self)
        dialog.exec()

    def _signoff(self):
        if not self.batch_dir or self.bridge is None:
            QMessageBox.information(self, "评审签收", "请先打开批次并接入 AgentD 会话。")
            return
        default = str(self.settings.value("reviewer", "评审人"))
        reviewer, ok = QInputDialog.getText(self, "评审签收", "评审人姓名：", text=default)
        if not ok or not reviewer.strip():
            return
        note, ok = QInputDialog.getMultiLineText(self, "评审签收", "评审意见（可留空）：")
        if not ok:
            return
        try:
            result = self.bridge.record_signoff(reviewer.strip(), note.strip())
            self.settings.setValue("reviewer", reviewer.strip())
            self.status.setText(
                f"评审签收完成：{result['reviewer']} · 绑定 {len(result['parts'])} 份 PDF"
            )
        except Exception as error:
            self._worker_error(str(error))

    def _bundle(self):
        if not self.batch_dir:
            return
        if self.bridge is None:
            self._worker_error("批次未接入 AgentD 会话，请重新打开批次")
            return
        signoff = self.bridge.signoff()
        if not signoff:
            QMessageBox.information(
                self, "需要评审签收",
                "主流程要求评审人签收后才能打包交付；请先点击“评审签收”。",
            )
            return
        groups = []
        count = pages = 0
        for score in self.manifest["scores"]:
            parts = score["outputs"]
            count += len(parts)
            pages += sum(part["pages"] for part in parts)
            groups.append(score["title"] + "：" + "、".join(p["name"] for p in parts))
        summary = "\n".join(groups)
        response = QMessageBox.question(self, "确认人工审阅",
            f"{summary}\n共 {count} 份 PDF，{pages} 页。\n"
            f"评审人：{signoff.get('reviewer')}（{signoff.get('decided_at', '')[:16]}）。已审阅并打包？")
        if response == QMessageBox.Yes:
            try:
                result = self.bridge.bundle(require_signoff=True)
                self.manifest = read_manifest(self.batch_dir)
                self._reload_results()
                self.status.setText(
                    f"交付包：{result['archive']}（{result.get('bytes')} 字节，签收人 {signoff.get('reviewer')}）"
                )
            except Exception as error:
                self._worker_error(str(error))

    def closeEvent(self, event):
        if (self.worker and self.worker.isRunning()) or any(
                task.isRunning() for task in self.findChildren(LayoutWorker)):
            QMessageBox.information(self, "仍在处理", "请等待当前任务完成。")
            event.ignore()
        else:
            event.accept()


def main() -> int:
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    window = MainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
