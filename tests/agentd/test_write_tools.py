"""W2 write-tool tests: import/extract/render/discard/revert on the fixture."""

from __future__ import annotations

import unittest
from pathlib import Path

from score_parts.agentd.contracts import approval
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import build_default_registry
from score_parts import batch as batch_module

try:  # works for both `discover -s tests` and `-s tests/agentd`
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


class WriteToolTest(TempFixture):
    def setUp(self) -> None:
        self.session = Session(self.make_session_dir(f"session-{self._testMethodName}"),
                               create=True)
        self.registry = build_default_registry()

    # -- helpers ---------------------------------------------------------
    def call(self, name: str, params: dict, **kwargs):
        return self.registry.call(name, params, session=self.session, **kwargs)

    def import_and_extract(self) -> dict:
        imported = self.call("import_score", {"source": str(self.source)})
        self.assertTrue(imported.ok, imported.error)
        extracted = self.call("extract_parts", {"score_id": imported.result["score_id"]})
        self.assertTrue(extracted.ok, extracted.error)
        return extracted.result

    def token(self, scope: str, params: dict) -> str:
        return approval.issue_token(self.session.approval_key, scope=scope, params=params).token

    def manifest_path(self) -> Path:
        case = self.session.root / "case" / "case.json"
        import json

        data = json.loads(case.read_text(encoding="utf-8"))
        batch_id = next(iter(data["batches"]))
        return self.session.root / data["batches"][batch_id]["dir"] / "manifest.json"

    # -- import / extract -------------------------------------------------
    def test_import_and_extract(self) -> None:
        imported = self.call("import_score", {"source": str(self.source)})
        self.assertTrue(imported.ok, imported.error)
        self.assertTrue(imported.result["score_id"].startswith("score-"))
        self.assertEqual(imported.result["part_count"], 1)
        self.assertTrue((self.session.root / "case" / "case.json").is_file())

        extracted = self.call("extract_parts", {"score_id": imported.result["score_id"]})
        self.assertTrue(extracted.ok, extracted.error)
        self.assertEqual(len(extracted.result["parts"]), 1)
        part = extracted.result["parts"][0]
        self.assertEqual(part["pages"], 2)
        batch_dir = self.session.root / extracted.result["dir"]
        self.assertTrue((batch_dir / "manifest.json").is_file())
        self.assertTrue((batch_dir / part["pdf"]).is_file())

    def test_extract_unknown_score_handle(self) -> None:
        envelope = self.call("extract_parts", {"score_id": "score-missing"})
        self.assertFalse(envelope.ok)
        self.assertIn("未知的总谱句柄", envelope.error["message"])

    # -- render -----------------------------------------------------------
    def test_render_candidate_and_discard_then_revert(self) -> None:
        extracted = self.import_and_extract()
        batch_id = extracted["batch_id"]
        part = extracted["parts"][0]["id"]
        rendered = self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 1, "break_before": 75,
        })
        self.assertTrue(rendered.ok, rendered.error)
        self.assertTrue(rendered.result["candidate_id"].startswith("cand-"))
        manifest = batch_module.read_manifest(self.session.root / extracted["dir"])
        output = manifest["scores"][0]["outputs"][0]
        self.assertIn("layout_candidate", output)
        self.assertEqual(output["layout_candidate"]["pdf_sha256"], rendered.result["pdf_sha256"])

        impact = rendered.result["impact"]
        self.assertEqual(impact["measure"], 75)
        self.assertEqual(impact["candidate"]["page"], 2)
        self.assertEqual(impact["candidate"]["system"], 1)
        self.assertIn(1, impact["changed_pages"])
        self.assertIn(2, impact["changed_pages"])
        discarded = self.call("discard_candidate", {"batch_id": batch_id, "part": part})
        self.assertTrue(discarded.ok, discarded.error)
        manifest = batch_module.read_manifest(self.session.root / extracted["dir"])
        self.assertNotIn("layout_candidate", manifest["scores"][0]["outputs"][0])
        self.assertEqual(len(manifest["discarded_candidates"]), 1)

        reverted = self.call("revert", {"undo_token": discarded.undo.token})
        self.assertTrue(reverted.ok, reverted.error)
        manifest = batch_module.read_manifest(self.session.root / extracted["dir"])
        self.assertIn("layout_candidate", manifest["scores"][0]["outputs"][0])

    def test_earlier_turn_tracks_same_measure_across_pages(self):
        extracted = self.import_and_extract()
        params = {"batch_id": extracted["batch_id"], "part": extracted["parts"][0]["id"]}
        boundary = self.call("review_turn", {**params, "page": 1}).result["boundaries"][0]
        target = boundary["page_start"] - 1
        rendered = self.call("render_candidate", {**params, "page": 1, "break_before": target})
        self.assertTrue(rendered.ok, rendered.error)
        impact = rendered.result["impact"]
        self.assertEqual((impact["original"]["page"], impact["candidate"]["page"]), (1, 2))
        self.assertEqual(impact["candidate"]["system"], 1)
        self.assertEqual(impact["measure"], target)

    def test_render_rejects_bad_page_and_break(self) -> None:
        extracted = self.import_and_extract()
        batch_id = extracted["batch_id"]
        part = extracted["parts"][0]["id"]
        bad_page = self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 0, "break_before": 5,
        })
        self.assertFalse(bad_page.ok)
        self.assertIn("page 必须", bad_page.error["message"])

        bad_break = self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 1, "break_before": 1,
        })
        self.assertFalse(bad_break.ok)
        self.assertIn("必须大于当前页起点", bad_break.error["message"])

        huge = self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 1, "break_before": 10_000,
        })
        self.assertFalse(huge.ok)
        self.assertIn("必须小于下一页起点", huge.error["message"])

    def test_render_expected_state_conflict(self) -> None:
        extracted = self.import_and_extract()
        envelope = self.call("render_candidate", {
            "batch_id": extracted["batch_id"],
            "part": extracted["parts"][0]["id"],
            "page": 1,
            "break_before": 75,
        }, expected_state="0" * 64)
        self.assertFalse(envelope.ok)
        self.assertEqual(envelope.error["type"], "StateConflict")

    def test_render_unknown_batch_handle(self) -> None:
        envelope = self.call("render_candidate", {
            "batch_id": "batch-missing", "part": "P1", "page": 1, "break_before": 75,
        })
        self.assertFalse(envelope.ok)
        self.assertIn("未知的批次句柄", envelope.error["message"])

    # -- rollback ---------------------------------------------------------
    def test_ten_reverts_restore_manifest_bytes(self) -> None:
        extracted = self.import_and_extract()
        manifest_path = self.session.root / extracted["dir"] / "manifest.json"
        batch_id = extracted["batch_id"]
        part = extracted["parts"][0]["id"]
        before = manifest_path.read_bytes()
        for attempt in range(10):
            rendered = self.call("render_candidate", {
                "batch_id": batch_id, "part": part, "page": 1, "break_before": 75,
            })
            self.assertTrue(rendered.ok, rendered.error)
            self.assertNotEqual(manifest_path.read_bytes(), before)
            reverted = self.call("revert", {"undo_token": rendered.undo.token})
            self.assertTrue(reverted.ok, reverted.error)
            self.assertEqual(manifest_path.read_bytes(), before,
                             f"attempt {attempt}: manifest bytes not identical after revert")

    def test_revert_twice_uses_single_token(self) -> None:
        extracted = self.import_and_extract()
        rendered = self.call("render_candidate", {
            "batch_id": extracted["batch_id"],
            "part": extracted["parts"][0]["id"],
            "page": 1,
            "break_before": 75,
        })
        self.assertTrue(rendered.ok, rendered.error)
        token = rendered.undo.token
        self.assertTrue(self.call("revert", {"undo_token": token}).ok)
        second = self.call("revert", {"undo_token": token})
        self.assertFalse(second.ok)

    # -- approvals --------------------------------------------------------
    def test_adopt_requires_valid_single_use_token(self) -> None:
        extracted = self.import_and_extract()
        batch_id = extracted["batch_id"]
        part = extracted["parts"][0]["id"]
        self.assertTrue(self.call("render_candidate", {
            "batch_id": batch_id, "part": part, "page": 1, "break_before": 75,
        }).ok)

        denied = self.call("adopt_candidate", {"batch_id": batch_id, "part": part})
        self.assertFalse(denied.ok)
        self.assertEqual(denied.error["type"], "ApprovalRequired")

        params = {"batch_id": batch_id, "part": part}
        token = self.token("adopt_candidate", params)
        approved = self.call("adopt_candidate", params, approval_token=token)
        self.assertTrue(approved.ok, approved.error)
        manifest = batch_module.read_manifest(self.session.root / extracted["dir"])
        output = manifest["scores"][0]["outputs"][0]
        self.assertFalse(manifest["reviewed"])
        self.assertIn("previous_layout", output)
        self.assertEqual(output["file"], approved.result["file"])

        reused = self.call("adopt_candidate", params, approval_token=token)
        self.assertFalse(reused.ok)
        self.assertIn("已使用", reused.error["message"])

    def test_bundle_requires_approval_and_marks_reviewed(self) -> None:
        extracted = self.import_and_extract()
        batch_id = extracted["batch_id"]
        denied = self.call("bundle_delivery", {"batch_id": batch_id})
        self.assertFalse(denied.ok)
        self.assertEqual(denied.error["type"], "ApprovalRequired")
        params = {"batch_id": batch_id}
        bundled = self.call("bundle_delivery", params,
                            approval_token=self.token("bundle_delivery", params))
        self.assertTrue(bundled.ok, bundled.error)
        self.assertTrue(bundled.result["reviewed"])
        archive = self.session.root / extracted["dir"] / bundled.result["archive"]
        self.assertTrue(archive.is_file())
        self.assertIn("manifest.json", bundled.result["entries"])


if __name__ == "__main__":
    unittest.main()
