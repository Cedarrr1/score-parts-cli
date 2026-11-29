"""C3 contract placeholder: approval tokens are W3 work, fail closed now.

The plan freezes C3 last because it depends on the ids from C1/C2/C5.  W1
therefore ships only the interface and a fail-closed verifier: any tool that
declares ``requires_approval`` is refused until W3 provides an HMAC signer.
Do not add a "chat says yes" path here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .envelope import ContractError


class ApprovalRequired(ContractError):
    """A write/approve tool was called without a valid token."""


@dataclass(frozen=True)
class ApprovalToken:
    token: str
    actor: str
    scope: str
    params_digest: str
    nonce: str
    expires_at: str


def verify_token(token: str | None, *, actor: str, scope: str,
                 params_digest: str, now: str | None = None) -> bool:
    """W1 fail-closed stub. W3 replaces this with an HMAC check."""

    if not token:
        return False
    # No signing key exists yet; an arbitrary string must never count as approval.
    return False


def require_approval(token: str | None, *, actor: str, scope: str, params_digest: str) -> None:
    if not verify_token(token, actor=actor, scope=scope, params_digest=params_digest):
        raise ApprovalRequired(
            "该操作需要一次性审批令牌；W1 尚未启用审批签发（计划 W3），已按失败关闭处理"
        )
