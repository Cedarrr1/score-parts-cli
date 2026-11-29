"""Read-tool tests on a real Verovio-rendered fixture batch."""

from __future__ import annotations

import unittest
from pathlib import Path

from score_parts.agentd.contracts import digest_file
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import build_default_registry

try:
    from .helpers import TempFixture
except ImportError:  # direct discovery from tests/agentd
    from helpers import TempFixture


class ReadToolsTest(TempFixture):
    def setUp(self) -> None:
        import tempfile

        self._session_tmp = tempfile.TemporaryDirectory(prefix="agentd-read-")
        self.session = Session(Path(self._session_tmp.name) / "session", create=True)
        self.registry = build_default_registry()

    def tearDown(self) -> None:
        self._session_tmp.cleanup()

    def test_inspect_score(self) -> None:
        envelope = self.registry.call("inspect_score", {"file": str(self.source)},
                                      session=self.session)
        self.assertTrue(envelope.ok, envelope.error)
        self.assertEqual(envelope.result["title"], "Agentd Fixture")
        self.assertEqual(envelope.result["parts"][0]["id"], "P1")
        self.assertEqual(envelope.result["parts"][0]["measures"], 80)
        self.assertTrue(envelope.evidence)
        self.assertGreaterEqual(len(envelope.evidence), 2)
        self.assertEqual(envelope.state_before_digest, envelope.state_after_digest)

    def test_analyze_boundaries(self) -> None:
        envelope = self.registry.call(
            "analyze_boundaries",
            {"batch": str(self.batch_dir), "source": str(self.source), "part": self.part_ref()},
            session=self.session,
        )
        self.assertTrue(envelope.ok, envelope.error)
        result = envelope.result
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(len(result["boundaries"]), 1)
        boundary = result["boundaries"][0]
        for key in ("page", "current_rest_seconds", "confidence", "candidates"):
            self.assertIn(key, boundary)
        self.assertIn(boundary["confidence"], {"verified", "none", "unknown"})
        self.assertEqual(result["summary"]["boundaries"], len(result["boundaries"]))
        self.assertEqual(sum(result["summary"][key] for key in ("verified", "none", "unknown")),
                         result["summary"]["boundaries"])
        self.assertTrue(envelope.artifacts)
        artifact = envelope.artifacts[0]
        self.assertEqual(artifact.sha256, digest_file(Path(artifact.path)))

    def test_analyze_boundaries_single_page(self) -> None:
        envelope = self.registry.call(
            "analyze_boundaries",
            {"batch": str(self.batch_dir), "source": str(self.source),
             "part": self.part_ref(), "page": 1},
            session=self.session,
        )
        self.assertTrue(envelope.ok, envelope.error)
        self.assertEqual(len(envelope.result["boundaries"]), 1)

    def test_analyze_boundaries_invalid_page(self) -> None:
        envelope = self.registry.call(
            "analyze_boundaries",
            {"batch": str(self.batch_dir), "source": str(self.source),
             "part": self.part_ref(), "page": 99},
            session=self.session,
        )
        self.assertFalse(envelope.ok)
        self.assertIn("page", envelope.error["message"])

    def test_analyze_boundaries_source_sha_mismatch(self) -> None:
        tampered = self.root / "tampered.musicxml"
        tampered.write_text(self.source.read_text(encoding="utf-8") + "\n<!-- x -->\n",
                            encoding="utf-8")
        envelope = self.registry.call(
            "analyze_boundaries",
            {"batch": str(self.batch_dir), "source": str(tampered), "part": self.part_ref()},
            session=self.session,
        )
        self.assertFalse(envelope.ok)
        self.assertIn("摘要", envelope.error["message"])

    def test_check_layout(self) -> None:
        envelope = self.registry.call(
            "check_layout", {"batch": str(self.batch_dir), "part": self.part_ref()},
            session=self.session,
        )
        self.assertTrue(envelope.ok, envelope.error)
        result = envelope.result
        self.assertEqual(result["pages"], 2)
        self.assertTrue(result["pages_match"])
        self.assertIsInstance(result["findings"], list)
        for finding in result["findings"]:
            self.assertIn("code", finding)
            self.assertIn("severity", finding)
        self.assertIn("review", result["finding_counts"])
        self.assertTrue(envelope.artifacts)
        self.assertEqual(envelope.artifacts[0].sha256, digest_file(Path(envelope.artifacts[0].path)))

    def test_check_layout_unknown_part(self) -> None:
        envelope = self.registry.call(
            "check_layout", {"batch": str(self.batch_dir), "part": "no-such-part"},
            session=self.session,
        )
        self.assertFalse(envelope.ok)

    def test_inspect_missing_file(self) -> None:
        envelope = self.registry.call("inspect_score", {"file": str(self.root / "missing.musicxml")},
                                      session=self.session)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "ContractError")

    def test_boundaries_does_not_change_state(self) -> None:
        before = self.session.current_state_digest()
        envelope = self.registry.call(
            "analyze_boundaries",
            {"batch": str(self.batch_dir), "source": str(self.source), "part": self.part_ref()},
            session=self.session,
        )
        self.assertTrue(envelope.ok, envelope.error)
        self.assertEqual(self.session.current_state_digest(), before)


if __name__ == "__main__":
    unittest.main()
