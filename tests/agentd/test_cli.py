"""CLI end-to-end tests: offline, no model, replayable."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from score_parts.agentd.cli import main

try:
    from .helpers import TempFixture
except ImportError:  # direct discovery from tests/agentd
    from helpers import TempFixture


class CliTest(TempFixture):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentd-cli-")
        self.session = Path(self._tmp.name) / "session"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, dict | list | None]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(list(args))
        text = buffer.getvalue().strip()
        payload = json.loads(text) if text else None
        return code, payload

    def test_tools_listing(self) -> None:
        code, payload = self.run_cli("tools")
        self.assertEqual(code, 0)
        names = {item["name"] for item in payload}
        self.assertIn("inspect_score", names)
        self.assertIn("analyze_boundaries", names)
        self.assertIn("check_layout", names)

    def test_session_create_and_journal(self) -> None:
        code, payload = self.run_cli("session", "--session", str(self.session), "--create")
        self.assertEqual(code, 0)
        self.assertEqual(payload["seq"], 0)
        self.assertTrue(self.session.joinpath("journal.jsonl").is_file())
        code, journal = self.run_cli("journal", "--session", str(self.session))
        self.assertEqual(code, 0)
        self.assertEqual(journal, [])

    def test_inspect_check_replay_roundtrip(self) -> None:
        self.run_cli("session", "--session", str(self.session), "--create")
        code, inspected = self.run_cli(
            "inspect", "--session", str(self.session), "--file", str(self.source))
        self.assertEqual(code, 0)
        self.assertTrue(inspected["ok"])
        code, checked = self.run_cli(
            "check", "--session", str(self.session), "--batch", str(self.batch_dir),
            "--part", self.part_ref())
        self.assertEqual(code, 0)
        self.assertTrue(checked["ok"])
        code, replay = self.run_cli("replay", "--session", str(self.session))
        self.assertEqual(code, 0)
        self.assertTrue(replay["consistent"])
        self.assertEqual(replay["records"], 2)
        code, receipt = self.run_cli("receipt", "--session", str(self.session), "--seq", "1")
        self.assertEqual(code, 0)
        self.assertEqual(receipt["tool"], "inspect_score")

    def test_boundaries_cli(self) -> None:
        self.run_cli("session", "--session", str(self.session), "--create")
        code, payload = self.run_cli(
            "boundaries", "--session", str(self.session), "--batch", str(self.batch_dir),
            "--source", str(self.source), "--part", self.part_ref(), "--page", "1")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["boundaries"][0]["page"], 1)

    def test_checkup_offline(self) -> None:
        code, payload = self.run_cli(
            "checkup", "--session", str(self.session), "--batch", str(self.batch_dir),
            "--source", str(self.source))
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["records"], 3)  # inspect + check_layout + boundaries
        self.assertEqual(payload["boundary_totals"]["verified"]
                         + payload["boundary_totals"]["none"]
                         + payload["boundary_totals"]["unknown"], 1)

    def test_missing_session_is_error(self) -> None:
        code, payload = self.run_cli(
            "inspect", "--session", str(self.session), "--file", str(self.source))
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
