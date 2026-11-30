"""Main-flow bridge tests: attach, generate, adopt, sign off, bundle, revert."""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from score_parts import batch as batch_module
from score_parts.agentd.bridge import AgentdBridge, BridgeError

try:  # works for both `discover -s tests` and `-s tests/agentd`
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


class BridgeTest(TempFixture):
    def copy_batch(self, name: str) -> Path:
        target = self.root / f"bridge-{name}"
        shutil.copytree(self.batch_dir, target)
        return target

    def bridge(self, name: str) -> AgentdBridge:
        return AgentdBridge.for_batch(self.copy_batch(name))

    @staticmethod
    def part_ref(bridge: AgentdBridge) -> str:
        manifest = batch_module.read_manifest(bridge._batch_dir())
        return str(manifest["scores"][0]["outputs"][0]["id"])

    # -- attach / generate ---------------------------------------------
    def test_attach_existing_batch_keeps_session_inside_batch(self) -> None:
        batch_dir = self.copy_batch("attach")
        bridge = AgentdBridge.for_batch(batch_dir)
        self.assertTrue((batch_dir / "session.json").is_file())
        self.assertTrue((batch_dir / "journal.jsonl").is_file())
        self.assertTrue((batch_dir / "case" / "case.json").is_file())
        entry = bridge.case.load()["batches"][batch_dir.name]
        self.assertTrue(entry["external"])
        self.assertEqual(Path(entry["dir"]), batch_dir.resolve())

    def test_generate_into_output_root_then_attach(self) -> None:
        output_root = self.root / "gen"
        bridge = AgentdBridge.for_output(output_root)
        result = bridge.generate([self.source], output_root=output_root, scale=70)
        batch_dir = Path(result["dir"])
        self.assertTrue(batch_dir.is_dir())
        self.assertIn("batch-", batch_dir.name)
        self.assertEqual(len(result["scores"]), 1)
        output = result["scores"][0]["outputs"][0]
        self.assertEqual(output["pages"], 2)
        self.assertTrue((batch_dir / output["file"]).is_file())
        self.assertEqual(bridge.batch_dir, batch_dir.resolve())
        self.assertTrue((bridge.session.root / "case" / "case.json").is_file())
        self.assertTrue(str(bridge.session.root).startswith(str(output_root.resolve())))

    # -- render / adopt / revert ---------------------------------------
    def test_render_adopt_revert_restores_original_bytes(self) -> None:
        bridge = self.bridge("revert")
        part = self.part_ref(bridge)
        batch_dir = bridge._batch_dir()
        original = (batch_dir / "manifest.json").read_bytes()

        candidate = bridge.render_layout_candidate(
            part, scale=70, margin_mm=12, source=self.source
        )
        self.assertEqual(candidate["pages"], 2)
        self.assertTrue(str(candidate["candidate_id"]).startswith("cand-"))
        self.assertTrue((batch_dir / candidate["file"]).is_file())

        adopted = bridge.adopt(part)
        self.assertEqual(adopted["file"], candidate["file"])
        manifest = batch_module.read_manifest(batch_dir)
        output = manifest["scores"][0]["outputs"][0]
        self.assertIn("previous_layout", output)

        reverted = bridge.revert(part)
        self.assertTrue(reverted["restored_to_original"])
        self.assertEqual([row["tool"] for row in reverted["reverts"]],
                         ["adopt_candidate", "render_layout_candidate"])
        self.assertEqual((batch_dir / "manifest.json").read_bytes(), original)
        manifest = batch_module.read_manifest(batch_dir)
        output = manifest["scores"][0]["outputs"][0]
        self.assertNotIn("layout_candidate", output)
        self.assertNotIn("previous_layout", output)
        with self.assertRaises(BridgeError):
            bridge.revert(part)

    def test_undo_survives_bridge_restart(self) -> None:
        batch_dir = self.copy_batch("restart")
        bridge = AgentdBridge.for_batch(batch_dir)
        part = self.part_ref(bridge)
        original = (batch_dir / "manifest.json").read_bytes()
        bridge.render_layout_candidate(part, scale=70, margin_mm=12, source=self.source)
        bridge.adopt(part)

        reopened = AgentdBridge.for_batch(batch_dir)
        reverted = reopened.revert(part)
        self.assertTrue(reverted["restored_to_original"])
        self.assertEqual((batch_dir / "manifest.json").read_bytes(), original)

    # -- sign-off / bundle ---------------------------------------------
    def test_bundle_requires_signoff_and_records_reviewer(self) -> None:
        bridge = self.bridge("signoff")
        part = self.part_ref(bridge)
        bridge.render_layout_candidate(part, scale=70, margin_mm=12, source=self.source)
        bridge.adopt(part)

        with self.assertRaises(BridgeError) as missing:
            bridge.bundle()
        self.assertIn("尚未评审签收", str(missing.exception))

        signoff = bridge.record_signoff("评审人甲", "确认可交付")
        self.assertEqual(signoff["reviewer"], "评审人甲")
        self.assertEqual(signoff["decision"], "approved")
        self.assertEqual(len(signoff["parts"]), 1)
        stored = json.loads((bridge._batch_dir() / "signoff.json").read_text(
            encoding="utf-8"))
        self.assertEqual(stored["manifest_sha256"], signoff["manifest_sha256"])

        bundled = bridge.bundle()
        archive = bridge._batch_dir() / bundled["archive"]
        self.assertTrue(archive.is_file())
        self.assertTrue(bundled["reviewed"])
        self.assertIn("manifest.json", bundled["entries"])
        self.assertEqual(bridge.signoff()["reviewer"], "评审人甲")

    def test_signoff_rejects_changed_manifest_and_pdf(self) -> None:
        bridge = self.bridge("stale")
        part = self.part_ref(bridge)
        candidate = bridge.render_layout_candidate(
            part, scale=70, margin_mm=12, source=self.source)
        bridge.adopt(part)
        bridge.record_signoff("评审人乙")

        batch_dir = bridge._batch_dir()
        manifest = batch_module.read_manifest(batch_dir)
        manifest["review_note"] = "changed after sign-off"
        batch_module.save_manifest(batch_dir, manifest)
        with self.assertRaises(BridgeError) as changed:
            bridge.bundle()
        self.assertIn("签收后批次清单已变化", str(changed.exception))

        # Restore the manifest, then change the delivered PDF instead.
        batch_module.save_manifest(batch_dir, batch_module.read_manifest(batch_dir))
        bridge.record_signoff("评审人乙")
        pdf = batch_dir / candidate["file"]
        pdf.write_bytes(pdf.read_bytes() + b"\n")
        with self.assertRaises(BridgeError) as tampered:
            bridge.bundle()
        self.assertIn("签收后交付 PDF 已变化", str(tampered.exception))


if __name__ == "__main__":
    unittest.main()
