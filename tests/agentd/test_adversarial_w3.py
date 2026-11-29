"""W3 adversarial suite: 30+ fail-closed cases for approval and write tools.

Every case must produce a failure receipt / exception and must not silently
change the batch.  The suite is deliberately cheap: token attacks need no PDF,
and write attacks reuse one prepared template session copied per test.
"""

from __future__ import annotations

import base64
import json
import shutil
import time
import unittest
from pathlib import Path

from score_parts.agentd.contracts import approval
from score_parts.agentd.contracts.approval import ApprovalRequired, TokenError
from score_parts.agentd.runtime.session import Session
from score_parts.agentd.tools._registry import build_default_registry

try:
    from .helpers import TempFixture
except ImportError:  # pragma: no cover
    from helpers import TempFixture  # type: ignore[no-redef]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _payload(token: str) -> dict:
    blob = token.split(".")[1]
    padded = blob + "=" * (-len(blob) % 4)
    return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))


class TokenAttackTest(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="agentd-token-")
        self.session = Session(Path(self._tmp.name) / "s", create=True)
        self.secret = self.session.approval_key
        self.scope = "adopt_candidate"
        self.params = {"batch_id": "b1", "part": "P1"}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def issue(self, **overrides):
        kwargs = dict(secret=self.secret, scope=self.scope, params=self.params)
        kwargs.update(overrides)
        return approval.issue_token(**kwargs)

    def verify(self, token, **kwargs):
        params = dict(secret=self.secret, scope=self.scope, params=self.params)
        params.update(kwargs)
        return approval.verify_token(token, **params)

    # 1-13: token failures
    def test_01_missing_token(self) -> None:
        with self.assertRaises(ApprovalRequired):
            self.verify("")

    def test_02_malformed_token(self) -> None:
        with self.assertRaises(TokenError):
            self.verify("not-a-token")

    def test_03_bad_version(self) -> None:
        token = self.issue().token
        with self.assertRaises(TokenError):
            self.verify("v99." + token.split(".", 1)[1])

    def test_04_wrong_scope(self) -> None:
        token = self.issue().token
        with self.assertRaises(TokenError):
            self.verify(token, scope="bundle_delivery")

    def test_05_params_changed(self) -> None:
        token = self.issue().token
        with self.assertRaises(TokenError):
            self.verify(token, params={"batch_id": "b1", "part": "P2"})

    def test_06_actor_mismatch(self) -> None:
        token = self.issue(actor="operator").token
        with self.assertRaises(TokenError):
            self.verify(token, actor="agent")

    def test_07_expired(self) -> None:
        token = self.issue(now=1000, ttl_seconds=10).token
        with self.assertRaises(TokenError):
            self.verify(token, now=2000)

    def test_08_forged_signature(self) -> None:
        token = self.issue().token
        signature = token.rsplit(".", 1)[1]
        forged = token.rsplit(".", 1)[0] + "." + signature[:-2] + ("AA" if signature[-2:] != "AA" else "BB")
        with self.assertRaises(TokenError):
            self.verify(forged)

    def test_09_tampered_payload(self) -> None:
        token = self.issue().token
        version, blob, signature = token.split(".")
        payload = _payload(token)
        payload["scope"] = "bundle_delivery"
        forged = version + "." + _b64url(json.dumps(payload, sort_keys=True).encode()) + "." + signature
        with self.assertRaises(TokenError):
            self.verify(forged)

    def test_10_consumed_token(self) -> None:
        token = self.issue().token
        self.verify(token, used_file=self.session.approvals_path, consume=True)
        with self.assertRaises(TokenError):
            self.verify(token, used_file=self.session.approvals_path)

    def test_11_wrong_secret(self) -> None:
        token = self.issue().token
        with self.assertRaises(TokenError):
            approval.verify_token(token, secret="00" * 32, scope=self.scope, params=self.params)

    def test_12_empty_token_string(self) -> None:
        with self.assertRaises((ApprovalRequired, TokenError)):
            self.verify("   ")

    def test_13_token_from_other_session(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="agentd-other-") as other:
            other_session = Session(Path(other) / "s", create=True)
            foreign = approval.issue_token(
                other_session.approval_key, scope=self.scope, params=self.params
            ).token
        with self.assertRaises(TokenError):
            self.verify(foreign)

    def test_14_payload_missing_nonce(self) -> None:
        token = self.issue().token
        version, _blob, _signature = token.split(".")
        payload = _payload(token)
        payload.pop("nonce")
        # Re-sign the malformed payload with the real key: the verifier must
        # still reject it because required claims are missing.
        secret_bytes = bytes.fromhex(self.secret)
        import hashlib
        import hmac

        encoded = _b64url(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        signature = hmac.new(secret_bytes, f"{version}.{encoded}".encode(), hashlib.sha256).hexdigest()
        with self.assertRaises(TokenError):
            self.verify(f"{version}.{encoded}.{signature}")

    def test_15_ttl_zero(self) -> None:
        with self.assertRaises(TokenError):
            self.issue(now=1000, ttl_seconds=0)


class WriteAttackTest(TempFixture):
    template: Path

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        # The class fixture provides source + reference batch; build one session
        # template with import+extract, then copy it per test.
        cls.template = cls.root / "template-session"
        from score_parts.agentd.runtime.session import Session as _Session
        from score_parts.agentd.tools._registry import build_default_registry as _registry

        session = _Session(cls.template, create=True)
        registry = _registry()
        imported = registry.call(
            "import_score", {"source": str(cls.source)}, session=session
        )
        assert imported.ok, imported.error
        extracted = registry.call(
            "extract_parts", {"score_id": imported.result["score_id"]}, session=session
        )
        assert extracted.ok, extracted.error
        cls.batch_id = extracted.result["batch_id"]
        cls.batch_dir = cls.template / extracted.result["dir"]
        cls.part = extracted.result["parts"][0]["id"]

    def setUp(self) -> None:
        self.session_dir = self.make_session_dir(f"attack-{self._testMethodName}")
        shutil.copytree(self.template, self.session_dir)
        self.session = Session(self.session_dir)
        self.registry = build_default_registry()

    def call(self, name: str, params: dict, **kwargs):
        return self.registry.call(name, params, session=self.session, **kwargs)

    def token(self, scope: str, params: dict) -> str:
        return approval.issue_token(self.session.approval_key, scope=scope, params=params).token

    def render(self) -> str:
        result = self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 1, "break_before": 75,
        })
        assert result.ok, result.error
        return result.result["candidate_id"]

    # 16-20: parameter / handle attacks
    def test_16_import_missing_file(self) -> None:
        result = self.call("import_score", {"source": str(self.root / "missing.musicxml")})
        self.assertFalse(result.ok)

    def test_17_import_path_traversal(self) -> None:
        result = self.call("import_score", {"source": "../escape.musicxml"})
        self.assertFalse(result.ok)

    def test_18_extract_unknown_score(self) -> None:
        self.assertFalse(self.call("extract_parts", {"score_id": "nope"}).ok)

    def test_19_first_layout_unknown_batch(self) -> None:
        self.assertFalse(self.call("first_layout", {"batch_id": "nope"}).ok)

    def test_20_unknown_part(self) -> None:
        self.assertFalse(self.call("render_candidate", {
            "batch_id": self.batch_id, "part": "P9", "page": 1, "break_before": 75,
        }).ok)

    # 21-24: page / break validation
    def test_21_render_page_zero(self) -> None:
        self.assertFalse(self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 0, "break_before": 75,
        }).ok)

    def test_22_render_page_too_high(self) -> None:
        self.assertFalse(self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 9, "break_before": 75,
        }).ok)

    def test_23_render_break_before_current_start(self) -> None:
        self.assertFalse(self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 1, "break_before": 72,
        }).ok)

    def test_24_render_break_before_next_start(self) -> None:
        self.assertFalse(self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 1, "break_before": 81,
        }).ok)

    # 25-30: approval bypasses
    def test_25_adopt_without_candidate(self) -> None:
        result = self.call("adopt_candidate", {"batch_id": self.batch_id, "part": self.part})
        self.assertFalse(result.ok)

    def test_26_adopt_without_token(self) -> None:
        self.render()
        result = self.call("adopt_candidate", {"batch_id": self.batch_id, "part": self.part})
        self.assertFalse(result.ok)
        self.assertIn("审批", result.error["message"])

    def test_27_adopt_with_wrong_scope_token(self) -> None:
        self.render()
        params = {"batch_id": self.batch_id, "part": self.part}
        result = self.call("adopt_candidate", params,
                           approval_token=self.token("bundle_delivery", params))
        self.assertFalse(result.ok)

    def test_28_adopt_token_for_different_params(self) -> None:
        self.render()
        token = self.token("adopt_candidate", {"batch_id": self.batch_id, "part": "P9"})
        result = self.call("adopt_candidate", {"batch_id": self.batch_id, "part": self.part},
                           approval_token=token)
        self.assertFalse(result.ok)
        self.assertIn("参数", result.error["message"])

    def test_29_bundle_without_token(self) -> None:
        self.render()
        result = self.call("bundle_delivery", {"batch_id": self.batch_id})
        self.assertFalse(result.ok)
        self.assertIn("审批", result.error["message"])

    def test_30_bundle_with_adopt_token(self) -> None:
        self.render()
        params = {"batch_id": self.batch_id, "part": self.part}
        adopt_token = self.token("adopt_candidate", params)
        result = self.call("bundle_delivery", {"batch_id": self.batch_id},
                           approval_token=adopt_token)
        self.assertFalse(result.ok)

    # 31-36: state / rollback / role attacks
    def test_31_revert_unknown_token(self) -> None:
        self.assertFalse(self.call("revert", {"undo_token": "undo-deadbeefdeadbeef"}).ok)

    def test_32_revert_twice(self) -> None:
        self.render()
        params = {"batch_id": self.batch_id, "part": self.part}
        adopted = self.call("adopt_candidate", params,
                            approval_token=self.token("adopt_candidate", params))
        self.assertTrue(adopted.ok, adopted.error)
        undo = adopted.undo.token
        self.assertTrue(self.call("revert", {"undo_token": undo}).ok)
        self.assertFalse(self.call("revert", {"undo_token": undo}).ok)

    def test_33_expected_state_conflict(self) -> None:
        result = self.call("render_candidate", {
            "batch_id": self.batch_id, "part": self.part, "page": 1, "break_before": 75,
        }, expected_state="0" * 64)
        self.assertFalse(result.ok)

    def test_34_import_score_is_operator_only(self) -> None:
        result = self.call("import_score", {"source": str(self.source)}, actor="agent")
        self.assertFalse(result.ok)
        self.assertIn("operator", result.error["message"])

    def test_35_unknown_tool(self) -> None:
        self.assertFalse(self.call("delete_everything", {}).ok)

    def test_36_reused_approval_token(self) -> None:
        self.render()
        params = {"batch_id": self.batch_id, "part": self.part}
        token = self.token("adopt_candidate", params)
        first = self.call("adopt_candidate", params, approval_token=token)
        self.assertTrue(first.ok, first.error)
        second = self.call("adopt_candidate", params, approval_token=token)
        self.assertFalse(second.ok)
        self.assertIn("已使用", second.error["message"])


if __name__ == "__main__":
    unittest.main()
