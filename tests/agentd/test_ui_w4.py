"""W4 桌面接入冒烟 + agentctl W4 命令测试（离线）。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from score_parts import batch as batch_module
from score_parts.agentd.cli import main as cli_main
from score_parts.agentd.runtime.session import Session

try:  # supports both `discover -s tests` and `-s tests/agentd`
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


class CliW4Test(TempFixture):
    session_dir: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.session_dir = cls.root / "session"
        Session(cls.session_dir, create=True)
        batch_module.make_bundle(cls.batch_dir, confirm_review=True)

    def run_cli(self, *args: str) -> tuple[int, dict | None]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            code = cli_main(list(args))
        text = buffer.getvalue().strip()
        return code, json.loads(text) if text.startswith("{") else None

    def common(self) -> list[str]:
        return ["--session", str(self.session_dir), "--batch", str(self.batch_dir),
                "--part", self.part_ref()]

    def test_verify_cli(self) -> None:
        code, payload = self.run_cli("verify", *self.common())
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["result"]["ok"])
        self.assertEqual(payload["result"]["pages"], 2)

    def test_diff_cli(self) -> None:
        code, payload = self.run_cli("diff", *self.common(), "--a", "initial", "--b", "current")
        self.assertEqual(code, 0)
        self.assertTrue(payload["result"]["identical"])

    def test_audit_cli(self) -> None:
        code, payload = self.run_cli("audit", *self.common())
        self.assertEqual(code, 0)
        self.assertTrue(payload["result"]["ok"])
        self.assertTrue(payload["result"]["checks"]["manifest"]["reviewed"])

    def test_investigate_cli(self) -> None:
        code, payload = self.run_cli("investigate", *self.common(),
                                     "--finding-index", "0", "--source", str(self.source))
        self.assertEqual(code, 0)
        result = payload["result"]
        self.assertEqual(result["finding"]["code"], "page_turn_review")
        self.assertTrue((self.session_dir / result["report"]).is_file())


class DesktopDialogSmokeTest(TempFixture):
    def test_agentd_dialog_builds_offscreen(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication
            from score_parts.agentd_ui import AgentdDialog
        except ImportError:  # pragma: no cover - 桌面依赖缺失时跳过
            self.skipTest("PySide6 不可用")
        application = QApplication.instance() or QApplication([])
        dialog = AgentdDialog(self.batch_dir, self.part_ref())
        try:
            self.assertIn("Violin 1", dialog.heading.text())
            self.assertGreaterEqual(dialog.finding_combo.count(), 1)
            self.assertIn("agentd-session-", dialog.default_session_dir().name)
            text = dialog.output.toPlainText()
            self.assertEqual(text, "")
        finally:
            dialog.close()
            application.processEvents()


class AgentRunDialogSmokeTest(TempFixture):
    def test_agent_run_dialog_builds_offscreen(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication
            from score_parts.agent_run_ui import AgentRunDialog
            from score_parts.agentd.bridge import AgentdBridge
        except ImportError:  # pragma: no cover - 桌面依赖缺失时跳过
            self.skipTest("PySide6 不可用")
        application = QApplication.instance() or QApplication([])
        work = self.root / "batch-agent-run"
        if not work.exists():
            shutil.copytree(self.batch_dir, work)
        bridge = AgentdBridge.for_batch(work)
        dialog = AgentRunDialog(bridge, self.part_ref())
        try:
            self.assertEqual(dialog.policy.currentData(), "openai")
            self.assertFalse(dialog.preview.pixmap().isNull())
            self.assertTrue(dialog.goal.placeholderText())
            self.assertFalse(dialog.changed)
        finally:
            dialog.close()
            application.processEvents()

    def test_focused_turn_compare_keep_adopt_and_revert(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from PySide6.QtCore import QEventLoop, QTimer, QUrl
        from PySide6.QtWidgets import QApplication, QDialogButtonBox
        from score_parts.agent_run_ui import AgentRunDialog
        from score_parts.agentd.adapters.openai_policy import OpenAIPolicy
        from score_parts.agentd.bridge import AgentdBridge

        app = QApplication.instance() or QApplication([])
        directory = self.root / "focused-turn"
        shutil.copytree(self.batch_dir, directory)
        bridge = AgentdBridge.for_batch(directory)
        bridge.attach(directory, source=self.source)
        output = batch_module.read_manifest(directory)["scores"][0]["outputs"][0]
        original = (directory / output["file"]).read_bytes()
        manifest_bytes = (directory / "manifest.json").read_bytes()
        index = next(i for i, item in enumerate(output["findings"]) if item["code"] == "page_turn_review")
        dialog = AgentRunDialog(bridge, output["file"], finding_index=index)
        goal = dialog.goal.toPlainText()
        self.assertEqual(goal, "这里值得改吗？")
        params = {"batch_id": bridge._batch_id(), "part": output["file"], "page": 1, "break_before": 69}
        def run(reply):
            responses = SimpleNamespace(create=lambda **_: SimpleNamespace(output_text=json.dumps(reply)))
            policy = OpenAIPolicy(client=SimpleNamespace(responses=responses))
            with patch.object(OpenAIPolicy, "from_env", return_value=policy):
                loop = QEventLoop()
                dialog.start()
                dialog.worker.finished.connect(loop.quit)
                QTimer.singleShot(90000, loop, loop.quit)
                loop.exec()
                self.assertFalse(dialog.worker.isRunning())
                self.assertIn("finished", dialog.worker_result)
                self.assertEqual(policy.review_context["selected_turn"]["finding_index"], index)

        run({"action": "finish", "summary": "速度待确认"})
        self.assertFalse(bridge.find_candidate(output["file"]))
        dialog.review_link(QUrl("pending:1"))
        dialog.review_link(QUrl("keep:1"))
        reopened = AgentRunDialog(bridge, output["file"], finding_index=index)
        self.assertIn("保留原版", reopened.trace.toPlainText())
        reopened.close()

        dialog.goal.setPlainText("指定从源小节 69 开始新页")
        run({"action": "tool", "tool": "render_candidate", "params": params})
        self.assertEqual(dialog.comparisons[2]["impact"]["measure"], 69)
        self.assertIn("compare:2", dialog.trace.toHtml())
        def compare(button):
            def click():
                box = app.activeModalWidget().findChild(QDialogButtonBox)
                box.button(button).click()
            QTimer.singleShot(0, click)
            dialog.trace.anchorClicked.emit(QUrl("compare:2"))
        compare(QDialogButtonBox.Cancel)
        self.assertEqual((directory / output["file"]).read_bytes(), original)
        compare(QDialogButtonBox.Ok)
        self.assertTrue(dialog.changed)
        self.assertEqual(json.loads(dialog.decision_file.read_text(encoding="utf-8"))["decision"], "采用候选")
        self.assertTrue(bridge.revert(output["id"])["restored_to_original"])
        self.assertEqual((directory / "manifest.json").read_bytes(), manifest_bytes)
        self.assertEqual((directory / output["file"]).read_bytes(), original)

    def test_review_candidate_adoption_and_delivery(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox
        from score_parts.agent_run_ui import AgentRunDialog
        from score_parts.agentd.bridge import AgentdBridge

        app = QApplication.instance() or QApplication([])
        directory = self.root / "review-delivery"
        shutil.copytree(self.batch_dir, directory)
        bridge = AgentdBridge(directory, batch_dir=directory)
        bridge.attach(directory, source=self.source)
        dialog = AgentRunDialog(bridge, self.part_ref())
        dialog.show()

        def run_task(task, expected, approve=True):
            dialog.policy.setCurrentIndex(dialog.policy.findData(task))
            loop = QEventLoop()
            timer = QTimer()
            def confirm():
                modal = app.activeModalWidget()
                if isinstance(modal, QMessageBox):
                    modal.button(QMessageBox.Yes if approve else QMessageBox.No).click()
            timer.timeout.connect(confirm)
            timer.start(20)
            dialog.start_button.click()
            dialog.worker.finished.connect(loop.quit)
            QTimer.singleShot(120000, loop, loop.quit)
            loop.exec()
            timer.stop()
            self.assertFalse(dialog.worker.isRunning())
            self.assertIn(expected, dialog.worker_result)

        try:
            run_task("review", "finished")
            self.assertFalse(dialog.changed)
            run_task("candidate", "finished")
            dialog.version.setCurrentIndex(1)
            self.assertFalse(dialog.preview.pixmap().isNull())
            dialog.version.setCurrentIndex(0)
            run_task("demo-adopt", "approval_required", approve=False)
            run_task("demo-adopt", "finished")
            self.assertTrue(dialog.pdf.is_file())
            self.assertEqual(dialog.version.count(), 1)
            run_task("demo-bundle", "execution_error")
            bridge.record_signoff("test reviewer", "fixture")
            run_task("demo-bundle", "finished")
            self.assertTrue(dialog.archive.is_file())
            self.assertTrue(dialog.open_archive.isVisible())
        finally:
            dialog.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
