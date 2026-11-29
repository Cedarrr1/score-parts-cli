"""Session journal, receipts, optimistic locking, and replay tests."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from score_parts.agentd.contracts import Envelope, digest_file
from score_parts.agentd.runtime.replay import replay_session
from score_parts.agentd.runtime.session import Session, SessionError
from score_parts.agentd.tools._registry import build_default_registry

try:
    from .helpers import TempFixture
except ImportError:  # direct discovery from tests/agentd
    from helpers import TempFixture


class SessionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentd-session-")
        self.root = Path(self._tmp.name) / "session"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_create_layout(self) -> None:
        session = Session(self.root, create=True, case_id="case-1")
        self.assertTrue((self.root / "session.json").is_file())
        self.assertTrue((self.root / "journal.jsonl").is_file())
        self.assertTrue((self.root / "receipts").is_dir())
        self.assertTrue((self.root / "tmp").is_dir())
        meta = json.loads((self.root / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["case_id"], "case-1")
        self.assertEqual(meta["seq"], 0)
        self.assertEqual(session.next_seq(), 1)

    def test_open_missing_without_create(self) -> None:
        with self.assertRaises(SessionError):
            Session(self.root, create=False)

    def test_expected_state_guard(self) -> None:
        session = Session(self.root, create=True)
        session.assert_expected_state(session.current_state_digest())
        with self.assertRaises(SessionError):
            session.assert_expected_state("0" * 64)

    def test_append_requires_envelope(self) -> None:
        session = Session(self.root, create=True)
        with self.assertRaises(SessionError):
            session.append({"seq": 1})  # type: ignore[arg-type]


class ReplayTest(TempFixture):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="agentd-replay-")
        self.session = Session(Path(self._tmp.name) / "session", create=True)
        self.registry = build_default_registry()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record_two_reads(self) -> None:
        for name, params in (
            ("inspect_score", {"file": str(self.source)}),
            ("check_layout", {"batch": str(self.batch_dir), "part": self.part_ref()}),
        ):
            envelope = self.registry.call(name, params, session=self.session)
            self.assertTrue(envelope.ok, envelope.error)

    def test_replay_is_consistent(self) -> None:
        self._record_two_reads()
        report = replay_session(self.session, self.registry)
        self.assertEqual(report["records"], 2)
        self.assertEqual(report["matched"], 2)
        self.assertTrue(report["consistent"])
        self.assertEqual(report["artifact_failures"], [])
        self.assertEqual(report["receipt_failures"], [])
        self.assertTrue(report["state_unchanged"])

    def test_replay_detects_artifact_tamper(self) -> None:
        self._record_two_reads()
        pdf = Path(self.registry.call(
            "check_layout", {"batch": str(self.batch_dir), "part": self.part_ref()},
            session=self.session,
        ).artifacts[0].path)
        original = pdf.read_bytes()
        try:
            pdf.write_bytes(original + b"\n% tampered")
            report = replay_session(self.session, self.registry)
        finally:
            pdf.write_bytes(original)
        self.assertGreaterEqual(len(report["artifact_failures"]), 1)
        self.assertFalse(report["consistent"])

    def test_replay_detects_receipt_tamper(self) -> None:
        self._record_two_reads()
        receipt = sorted((self.session.root / "receipts").glob("*.json"))[0]
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["ok"] = not data["ok"]
        receipt.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        report = replay_session(self.session, self.registry)
        self.assertGreaterEqual(len(report["receipt_failures"]), 1)
        self.assertFalse(report["consistent"])

    def test_replay_without_records_not_consistent(self) -> None:
        report = replay_session(self.session, self.registry)
        self.assertEqual(report["records"], 0)
        self.assertFalse(report["consistent"])


if __name__ == "__main__":
    unittest.main()
