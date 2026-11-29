"""End-to-end W2/W3 flow on the offline fixture (no model, no network)."""

from __future__ import annotations

import json
import unittest
from contextlib import redirect_stdout
from io import StringIO

from score_parts.agentd.contracts import approval
from score_parts.agentd.runtime.replay import replay_session
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import build_default_registry
from score_parts import batch as batch_module

try:
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


class FlowTest(TempFixture):
    def setUp(self) -> None:
        self.session = Session(self.make_session_dir("session-flow"), create=True)
        self.registry = build_default_registry()

    def call(self, name: str, params: dict, **kwargs):
        return self.registry.call(name, params, session=self.session, **kwargs)

    def token(self, scope: str, params: dict) -> str:
        return approval.issue_token(self.session.approval_key, scope=scope, params=params).token

    def manifest_path(self, batch_dir_name: str):
        case = json.loads((self.session.root / "case" / "case.json").read_text(encoding="utf-8"))
        entry = case["batches"][batch_dir_name]
        return self.session.root / entry["dir"] / "manifest.json"

    def test_full_flow_and_adopt_rollback(self) -> None:
        imported = self.call("import_score", {"source": str(self.source)})
        self.assertTrue(imported.ok, imported.error)
        extracted = self.call("extract_parts", {"score_id": imported.result["score_id"]})
        self.assertTrue(extracted.ok, extracted.error)
        batch_id = extracted.result["batch_id"]
        part = extracted.result["parts"][0]["id"]

        batch_dir = self.session.root / extracted.result["dir"]
        manifest_path = batch_dir / "manifest.json"
        original_bytes = manifest_path.read_bytes()

        rendered = self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 1, "break_before": 75,
        })
        self.assertTrue(rendered.ok, rendered.error)

        checked_before = self.call("check_layout", {"batch": str(batch_dir), "part": part})
        self.assertTrue(checked_before.ok, checked_before.error)

        params = {"batch_id": batch_id, "part": part}
        adopted = self.call("adopt_candidate", params,
                            approval_token=self.token("adopt_candidate", params))
        self.assertTrue(adopted.ok, adopted.error)
        self.assertIn("previous_layout",
                      batch_module.read_manifest(batch_dir)["scores"][0]["outputs"][0])

        checked_after = self.call("check_layout", {"batch": str(batch_dir), "part": part})
        self.assertTrue(checked_after.ok, checked_after.error)
        self.assertEqual(checked_after.result["pages"], 2)

        reverted = self.call("revert", {"undo_token": adopted.undo.token})
        self.assertTrue(reverted.ok, reverted.error)
        restored = batch_module.read_manifest(batch_dir)["scores"][0]["outputs"][0]
        self.assertNotIn("previous_layout", restored)
        self.assertIn("layout_candidate", restored)
        # Reverting the render itself restores the manifest bytes from before W2.
        reverted_render = self.call("revert", {"undo_token": rendered.undo.token})
        self.assertTrue(reverted_render.ok, reverted_render.error)
        self.assertEqual(manifest_path.read_bytes(), original_bytes)

        bundle_params = {"batch_id": batch_id}
        bundled = self.call("bundle_delivery", bundle_params,
                            approval_token=self.token("bundle_delivery", bundle_params))
        self.assertTrue(bundled.ok, bundled.error)
        self.assertTrue((batch_dir / bundled.result["archive"]).is_file())

        replayed = replay_session(self.session)
        self.assertTrue(replayed["consistent"], replayed)
        self.assertGreater(replayed["write_chain"], 0)

        journal = self.session.read_journal()
        tools = [record["tool"] for record in journal]
        self.assertEqual(tools[0], "import_score")
        self.assertIn("adopt_candidate", tools)
        self.assertIn("bundle_delivery", tools)
        self.assertTrue(all(record["ok"] for record in journal))

    def test_cli_round_trip(self) -> None:
        from score_parts.agentd import cli

        session_dir = self.make_session_dir("session-cli")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli.main(["session", "--session", str(session_dir), "--create"]), 0)
        meta = json.loads(output.getvalue())
        self.assertEqual(meta["journal_records"], 0)

        for argv in (
            ["import", "--session", str(session_dir), "--source", str(self.source)],
            ["tools"],
        ):
            buffer = StringIO()
            with redirect_stdout(buffer):
                code = cli.main(argv)
            self.assertEqual(code, 0, buffer.getvalue())

        # The CLI session can now be replayed by the registry-based replay tool only
        # for read tools; write sessions are validated through their receipts here.
        lines = [line for line in (session_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        journal = [json.loads(line) for line in lines]
        self.assertEqual(journal[0]["tool"], "import_score")
        self.assertTrue(journal[0]["ok"])


if __name__ == "__main__":
    unittest.main()
