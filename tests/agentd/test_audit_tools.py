"""W4 read-only tools: verify_output / diff_candidates / audit_delivery / investigate."""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from score_parts import batch as batch_module
from score_parts.agentd.contracts import approval
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import build_default_registry

try:  # supports both `discover -s tests` and `-s tests/agentd`
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


class AuditToolTest(TempFixture):
    session: Session
    registry: object
    batch_id: str
    batch_dir: Path
    part: str
    rendered: object
    adopted: object
    bundled: object

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.session = Session(cls.root / "session", create=True)
        cls.registry = build_default_registry()
        imported = cls.call_static("import_score", {"source": str(cls.source)})
        extracted = cls.call_static("extract_parts", {"score_id": imported.result["score_id"]})
        cls.batch_id = extracted.result["batch_id"]
        cls.part = extracted.result["parts"][0]["id"]

        def case_path() -> Path:
            data = json.loads((cls.session.root / "case" / "case.json").read_text(encoding="utf-8"))
            return cls.session.root / data["batches"][cls.batch_id]["dir"]

        cls.batch_dir = case_path()
        cls.rendered = cls.call_static("render_candidate", {
            "batch_id": cls.batch_id, "part": cls.part, "page": 1, "break_before": 75,
        })
        adopt_params = {"batch_id": cls.batch_id, "part": cls.part}
        adopt_token = approval.issue_token(cls.session.approval_key, scope="adopt_candidate",
                                           params=adopt_params).token
        cls.adopted = cls.call_static("adopt_candidate", adopt_params, approval_token=adopt_token)
        bundle_params = {"batch_id": cls.batch_id}
        bundle_token = approval.issue_token(cls.session.approval_key, scope="bundle_delivery",
                                            params=bundle_params).token
        cls.bundled = cls.call_static("bundle_delivery", bundle_params, approval_token=bundle_token)

    @classmethod
    def call_static(cls, name: str, params: dict, **kwargs):
        return cls.registry.call(name, params, session=cls.session, **kwargs)

    def copy_batch(self, name: str) -> Path:
        target = self.root / name
        shutil.copytree(self.batch_dir, target)
        return target

    def edit_manifest(self, batch_dir: Path, mutate) -> None:
        manifest_path = batch_dir / "manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        mutate(data)
        manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # -- verify_output ---------------------------------------------------
    def test_verify_output_ok(self) -> None:
        envelope = self.call_static("verify_output", {"batch": str(self.batch_dir), "part": self.part})
        self.assertTrue(envelope.ok, envelope.error)
        self.assertTrue(envelope.result["ok"])
        self.assertEqual(envelope.result["pages"], 2)
        self.assertEqual(envelope.result["manifest_pages"], 2)
        self.assertEqual(envelope.result["issues"], [])
        self.assertIn("pdf_sha256", envelope.result)

    def test_verify_output_page_count_mismatch(self) -> None:
        batch_dir = self.copy_batch("verify-mismatch")
        self.edit_manifest(batch_dir, lambda data: data["scores"][0]["outputs"][0].__setitem__("pages", 3))
        envelope = self.call_static("verify_output", {"batch": str(batch_dir), "part": self.part})
        self.assertTrue(envelope.ok, envelope.error)
        self.assertFalse(envelope.result["ok"])
        codes = {issue["code"] for issue in envelope.result["issues"]}
        self.assertIn("page_count_mismatch", codes)

    def test_verify_output_unknown_part(self) -> None:
        envelope = self.call_static("verify_output", {"batch": str(self.batch_dir), "part": "P9"})
        self.assertFalse(envelope.ok)
        self.assertIn("找不到声部", envelope.error["message"])

    # -- diff_candidates -------------------------------------------------
    def test_diff_initial_vs_current(self) -> None:
        envelope = self.call_static("diff_candidates", {
            "batch": str(self.batch_dir), "part": self.part, "a": "initial", "b": "current",
        })
        self.assertTrue(envelope.ok, envelope.error)
        result = envelope.result
        self.assertFalse(result["identical"])
        self.assertEqual(result["verdict"], "differs")
        self.assertEqual(result["a"]["ref"], "initial")
        self.assertEqual(result["b"]["ref"], "current")
        self.assertNotEqual(result["a"]["sha256"], result["b"]["sha256"])
        self.assertEqual(result["metric_deltas"]["pages"], 0)

    def test_diff_unknown_ref(self) -> None:
        envelope = self.call_static("diff_candidates", {
            "batch": str(self.batch_dir), "part": self.part, "a": "nope", "b": "current",
        })
        self.assertFalse(envelope.ok)
        self.assertIn("initial | current | candidate", envelope.error["message"])

    # -- audit_delivery --------------------------------------------------
    def test_audit_delivery_ok(self) -> None:
        envelope = self.call_static("audit_delivery", {"batch": str(self.batch_dir), "part": self.part})
        self.assertTrue(envelope.ok, envelope.error)
        result = envelope.result
        self.assertTrue(result["ok"])
        self.assertTrue(result["checks"]["manifest"]["reviewed"])
        self.assertTrue(result["checks"]["zip_integrity"]["ok"])
        self.assertFalse(result["checks"]["sha256sums"]["present"])
        self.assertIn("missing_sha256sums", {issue["code"] for issue in result["issues"]})

    def test_audit_delivery_not_reviewed(self) -> None:
        import zipfile

        batch_dir = self.copy_batch("audit-tampered")
        source = sorted(batch_dir.glob("delivery*.zip"))[-1]
        rebuilt = batch_dir / "delivery-20260101-000000.zip"
        with zipfile.ZipFile(source) as src_zip, zipfile.ZipFile(rebuilt, "w") as dst_zip:
            for name in src_zip.namelist():
                payload = src_zip.read(name)
                if name == "manifest.json":
                    data = json.loads(payload.decode("utf-8"))
                    data["reviewed"] = False
                    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
                dst_zip.writestr(name, payload)
        envelope = self.call_static("audit_delivery", {"batch": str(batch_dir), "part": self.part})
        self.assertTrue(envelope.ok, envelope.error)
        self.assertFalse(envelope.result["ok"])
        codes = {issue["code"] for issue in envelope.result["issues"]}
        self.assertIn("not_reviewed", codes)

    def test_audit_delivery_without_bundle(self) -> None:
        batch_dir = self.copy_batch("audit-no-bundle")
        for archive in batch_dir.glob("delivery*.zip"):
            archive.unlink()
        envelope = self.call_static("audit_delivery", {"batch": str(batch_dir), "part": self.part})
        self.assertFalse(envelope.ok)
        self.assertIn("没有 delivery", envelope.error["message"])

    # -- investigate -----------------------------------------------------
    def test_investigate_first_finding(self) -> None:
        before = self.session.current_state_digest()
        envelope = self.call_static("investigate", {
            "batch": str(self.batch_dir), "part": self.part,
            "finding_index": 0, "source": str(self.source),
        })
        self.assertTrue(envelope.ok, envelope.error)
        result = envelope.result
        self.assertIn(result["verdict"], ("已证实", "证据支持正常", "待谱务判断"))
        self.assertEqual(result["finding"]["code"], "page_turn_review")
        self.assertEqual(result["finding"]["page"], 1)
        self.assertTrue(result["report"].startswith("tmp/investigations/"))
        self.assertTrue((self.session.root / result["report"]).is_file())
        self.assertGreaterEqual(len(result["adjacent_pages"]), 1)
        for artifact in envelope.artifacts:
            self.assertTrue(Path(artifact.path).is_file())
        self.assertEqual(self.session.current_state_digest(), before, "只读工具不得改变会话状态")

    def test_investigate_index_out_of_range(self) -> None:
        envelope = self.call_static("investigate", {
            "batch": str(self.batch_dir), "part": self.part,
            "finding_index": 99, "source": str(self.source),
        })
        self.assertFalse(envelope.ok)
        self.assertIn("越界", envelope.error["message"])

    def test_investigate_unknown_part(self) -> None:
        envelope = self.call_static("investigate", {
            "batch": str(self.batch_dir), "part": "P9", "finding_index": 0,
        })
        self.assertFalse(envelope.ok)
        self.assertIn("找不到声部", envelope.error["message"])


if __name__ == "__main__":
    unittest.main()
