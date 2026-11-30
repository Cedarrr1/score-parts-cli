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
            self.assertEqual(dialog.policy.count(), 3)
            self.assertIn("OpenAI", dialog.policy.itemText(0))
            self.assertTrue(dialog.goal.text().strip())
            self.assertFalse(dialog.changed)
        finally:
            dialog.close()
            application.processEvents()


if __name__ == "__main__":
    unittest.main()
