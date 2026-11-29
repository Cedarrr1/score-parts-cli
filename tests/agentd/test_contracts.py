"""Contract tests: C1 envelope, C2 snapshot, C5 rollback, C3 approval."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from score_parts.agentd.contracts import (
    Artifact,
    ApprovalRequired,
    ContractError,
    Envelope,
    Evidence,
    RollbackRecord,
    RestoreItem,
    StateSnapshot,
    canonical_json,
    digest_file,
    digest_json,
    make_envelope,
    new_rollback,
    require_approval,
    sha256_hex,
    snapshot_files,
)


HEX_A = "a" * 64
HEX_B = "b" * 64


class CanonicalJsonTest(unittest.TestCase):
    def test_key_order_does_not_matter(self) -> None:
        self.assertEqual(canonical_json({"b": 1, "a": 2}), canonical_json({"a": 2, "b": 1}))

    def test_unicode_is_preserved(self) -> None:
        self.assertIn("总谱", canonical_json({"title": "总谱"}))

    def test_digest_is_stable_and_sha256(self) -> None:
        value = {"a": 1, "b": [1, 2, 3]}
        self.assertEqual(digest_json(value), digest_json(dict(reversed(list(value.items())))))
        self.assertEqual(len(digest_json(value)), 64)
        self.assertEqual(digest_json(value), sha256_hex(canonical_json(value).encode("utf-8")))

    def test_non_serializable_rejected(self) -> None:
        with self.assertRaises((TypeError, ValueError)):
            canonical_json({"x": object()})


class EvidenceAndArtifactTest(unittest.TestCase):
    def test_evidence_requires_all_fields(self) -> None:
        with self.assertRaises(ContractError):
            Evidence(source="", locator="p1", claim="x", digest=HEX_A)
        with self.assertRaises(ContractError):
            Evidence(source="s", locator="p1", claim="", digest=HEX_A)
        with self.assertRaises(ContractError):
            Evidence(source="s", locator="p1", claim="c", digest="abc")
        Evidence(source="s", locator="p1", claim="c", digest=HEX_A)

    def test_artifact_from_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.bin"
            path.write_bytes(b"agentd")
            artifact = Artifact.from_path(path)
            self.assertEqual(artifact.sha256, digest_file(path))
            self.assertEqual(artifact.bytes, 6)
            self.assertEqual(artifact.to_dict()["role"], "output")


class EnvelopeContractTest(unittest.TestCase):
    def _base(self):
        return make_envelope(
            tool="inspect_score",
            tool_version="1.0",
            session_id="sess",
            seq=1,
            params={"file": "a.musicxml"},
            result={"ok": True},
            evidence=[Evidence(source="a.musicxml", locator="sha256", claim="c", digest=HEX_A)],
            state_before_digest=HEX_B,
            state_after_digest=HEX_B,
            duration_ms=12,
        )

    def test_roundtrip_and_stable_digest(self) -> None:
        envelope = self._base()
        restored = Envelope.from_dict(json.loads(json.dumps(envelope.to_dict())))
        self.assertEqual(restored.stable_dict(), envelope.stable_dict())
        self.assertEqual(restored.stable_digest(), envelope.stable_digest())
        self.assertNotIn("duration_ms", envelope.stable_dict())
        self.assertNotIn("created_at", envelope.stable_dict())

    def _invalid(self, **changes):
        data = self._base().to_dict()
        data.update(changes)
        return data

    def test_ok_true_cannot_carry_error(self) -> None:
        data = self._invalid(error={"type": "X", "message": "bad"})
        data["ok"] = True
        with self.assertRaises(ContractError):
            Envelope.from_dict(data)

    def test_ok_false_requires_error(self) -> None:
        data = self._invalid()
        data["ok"] = False
        with self.assertRaises(ContractError):
            Envelope.from_dict(data)

    def test_seq_must_be_positive(self) -> None:
        with self.assertRaises(ContractError):
            Envelope.from_dict(self._invalid(seq=0))

    def test_digest_shape_checked(self) -> None:
        with self.assertRaises(ContractError):
            Envelope.from_dict(self._invalid(state_before_digest="not-a-digest"))

    def test_artifact_sha_shape_checked(self) -> None:
        data = self._invalid(artifacts=[{"path": "x.pdf", "sha256": "c" * 63, "bytes": 1,
                                         "role": "output"}])
        with self.assertRaises(ContractError):
            Envelope.from_dict(data)


class StateSnapshotTest(unittest.TestCase):
    def test_digest_tracks_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("1", encoding="utf-8")
            state = StateSnapshot(case_id="c", files=snapshot_files(root))
            before = state.digest()
            (root / "a.txt").write_text("2", encoding="utf-8")
            after = StateSnapshot(case_id="c", files=snapshot_files(root))
            self.assertNotEqual(after.digest(), before)
            self.assertIn("a.txt", after.changed_files(state))

    def test_unsafe_paths_rejected(self) -> None:
        with self.assertRaises(ContractError):
            StateSnapshot(case_id="c", files={"../escape": HEX_A})
        with self.assertRaises(ContractError):
            StateSnapshot(case_id="c", files={"/abs": HEX_A})

    def test_digest_is_order_independent(self) -> None:
        a = StateSnapshot(case_id="c", files={"a": HEX_A, "b": HEX_B})
        b = StateSnapshot(case_id="c", files={"b": HEX_B, "a": HEX_A})
        self.assertEqual(a.digest(), b.digest())


class RollbackTest(unittest.TestCase):
    def test_deterministic_token(self) -> None:
        items = [RestoreItem(path="p.pdf", sha256=HEX_A, backup="backups/p.pdf")]
        first = new_rollback(tool="revert", session_id="s", state_before_digest=HEX_A,
                             state_after_digest=HEX_B, restores=items)
        second = new_rollback(tool="revert", session_id="s", state_before_digest=HEX_A,
                              state_after_digest=HEX_B, restores=items)
        self.assertIsInstance(first, RollbackRecord)
        self.assertEqual(first.token, second.token)
        self.assertTrue(first.token.startswith("undo-"))
        self.assertEqual(first.restores[0].to_dict()["backup"], "backups/p.pdf")
        first.fingerprint()

    def test_invalid_digest_rejected(self) -> None:
        with self.assertRaises(ContractError):
            RollbackRecord(token="undo-x", tool="revert", session_id="s",
                           state_before_digest="bad", state_after_digest=HEX_B)


class ApprovalFailClosedTest(unittest.TestCase):
    def test_require_approval_always_rejects_in_w1(self) -> None:
        with self.assertRaises(ApprovalRequired):
            require_approval(None, actor="operator", scope="adopt_candidate",
                             params_digest=HEX_A)
        with self.assertRaises(ApprovalRequired):
            require_approval("token", actor="agent", scope="bundle_delivery",
                             params_digest=HEX_A)


if __name__ == "__main__":
    unittest.main()
