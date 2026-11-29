"""C3 approval-token contract tests (unit level, no tools)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from score_parts.agentd.contracts import approval
from score_parts.agentd.contracts.envelope import ContractError
from score_parts.agentd.contracts.approval import (
    ApprovalRequired,
    TokenError,
    issue_token,
    mark_used,
    token_params_digest,
    verify_token,
)

SECRET = "session-secret-" + "a" * 32


class ApprovalTokenTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="agentd-approval-")
        self.addCleanup(self.tmp.cleanup)
        self.used = Path(self.tmp.name) / "approvals.jsonl"
        self.params = {"batch_id": "batch-1", "part": "P1"}

    def token(self, *, scope: str = "adopt_candidate", ttl: int = 900,
              params: dict | None = None) -> str:
        return issue_token(SECRET, scope=scope, params=params or self.params,
                           ttl_seconds=ttl).token

    def test_issue_and_verify(self) -> None:
        token = self.token()
        verified = verify_token(token, secret=SECRET, scope="adopt_candidate",
                                params=self.params, used_file=self.used)
        self.assertEqual(verified.scope, "adopt_candidate")
        self.assertEqual(verified.params_digest, token_params_digest("adopt_candidate", self.params))
        self.assertEqual(len(verified.nonce), 24)
        self.assertTrue(token.startswith("v1."))

    def test_missing_token_is_approval_required(self) -> None:
        with self.assertRaises(ApprovalRequired):
            verify_token(None, secret=SECRET, scope="adopt_candidate", params=self.params)
        with self.assertRaises(ApprovalRequired):
            verify_token("", secret=SECRET, scope="adopt_candidate", params=self.params)

    def test_empty_secret_rejected(self) -> None:
        with self.assertRaises(TokenError):
            issue_token("", scope="adopt_candidate", params=self.params)
        token = self.token()
        with self.assertRaises(TokenError):
            verify_token(token, secret="", scope="adopt_candidate", params=self.params)

    def test_wrong_scope_rejected(self) -> None:
        token = self.token()
        with self.assertRaises(TokenError) as raised:
            verify_token(token, secret=SECRET, scope="bundle_delivery", params={})
        self.assertIn("scope", str(raised.exception))

    def test_changed_params_rejected(self) -> None:
        token = self.token()
        with self.assertRaises(TokenError) as raised:
            verify_token(token, secret=SECRET, scope="adopt_candidate",
                         params={"batch_id": "batch-1", "part": "P2"})
        self.assertIn("参数", str(raised.exception))

    def test_tampered_signature_rejected(self) -> None:
        token = self.token()
        head, payload, signature = token.split(".")
        flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        with self.assertRaises(TokenError):
            verify_token(f"{head}.{payload}.{flipped}", secret=SECRET,
                         scope="adopt_candidate", params=self.params)
        with self.assertRaises(TokenError):
            verify_token("not-a-token", secret=SECRET, scope="adopt_candidate", params=self.params)

    def test_expired_rejected(self) -> None:
        token = self.token(ttl=1)
        with self.assertRaises(TokenError) as raised:
            verify_token(token, secret=SECRET, scope="adopt_candidate", params=self.params,
                         now=10_000_000_000)
        self.assertIn("过期", str(raised.exception))

    def test_actor_mismatch_rejected(self) -> None:
        token = issue_token(SECRET, scope="adopt_candidate", params=self.params, actor="operator").token
        with self.assertRaises(TokenError):
            verify_token(token, secret=SECRET, scope="adopt_candidate", params=self.params,
                         actor="agent")

    def test_nonce_cannot_be_reused(self) -> None:
        token = self.token()
        verified = verify_token(token, secret=SECRET, scope="adopt_candidate",
                                params=self.params, used_file=self.used)
        mark_used(token, used_file=self.used)
        with self.assertRaises(TokenError) as raised:
            verify_token(token, secret=SECRET, scope="adopt_candidate",
                         params=self.params, used_file=self.used)
        self.assertIn("已使用", str(raised.exception))
        self.assertEqual(verified.nonce, verified.nonce)

    def test_consume_flag_marks_used(self) -> None:
        token = self.token()
        verify_token(token, secret=SECRET, scope="adopt_candidate", params=self.params,
                     used_file=self.used, consume=True)
        self.assertTrue(self.used.is_file())
        with self.assertRaises(TokenError):
            verify_token(token, secret=SECRET, scope="adopt_candidate",
                         params=self.params, used_file=self.used)

    def test_legacy_require_approval_fails_closed(self) -> None:
        with self.assertRaises(ContractError):
            approval.require_approval(None, actor="operator", scope="adopt_candidate",
                                      params_digest="x" * 64)


if __name__ == "__main__":
    unittest.main()
