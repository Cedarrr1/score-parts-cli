"""C3 contract: one-time HMAC approval tokens.

The W1 fail-closed stub is replaced here with a real signer.  A token binds
``actor + scope + params_digest + nonce + expiry`` under a per-session secret
that lives in ``session.json`` (excluded from state snapshots) and is never
printed in a receipt.  Verification is fail closed: missing secret, bad MAC,
wrong scope/params, expiry, or reuse all reject.

Tokens are consumed exactly once.  ``verify_token`` checks without consuming by
default; the gateway marks a token used only after the approved tool succeeded,
so a failed approval can be retried with the same token inside its TTL.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .envelope import ContractError, canonical_json, digest_json, require_hex

TOKEN_VERSION = 1
DEFAULT_TTL_SECONDS = 900


class ApprovalRequired(ContractError):
    """A write/approve tool was called without a valid token."""


class TokenError(ContractError):
    """The supplied token is malformed, expired, forged, or already used."""


@dataclass(frozen=True)
class ApprovalToken:
    token: str
    actor: str
    scope: str
    params_digest: str
    nonce: str
    expires_at: str
    issued_at: str = ""


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def token_params_digest(scope: str, params: Mapping[str, Any]) -> str:
    return digest_json({"scope": scope, "params": dict(params)})


def issue_token(
    secret: str,
    *,
    scope: str,
    params: Mapping[str, Any],
    actor: str = "operator",
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now: float | None = None,
) -> ApprovalToken:
    """Create a signed one-time approval token.  Never echoes the secret."""

    if not secret:
        raise TokenError("会话没有审批密钥；拒绝签发令牌")
    if not scope or not actor:
        raise TokenError("scope 与 actor 都不能为空")
    if ttl_seconds <= 0:
        raise TokenError("ttl_seconds 必须为正数")
    issued = time.time() if now is None else float(now)
    expires = issued + int(ttl_seconds)
    digest = token_params_digest(scope, params)
    nonce = secrets.token_hex(12)
    payload = {
        "v": TOKEN_VERSION,
        "actor": str(actor),
        "scope": str(scope),
        "digest": digest,
        "nonce": nonce,
        "issued": round(issued, 3),
        "exp": expires,
    }
    encoded = _b64encode(canonical_json(payload).encode("utf-8"))
    signature = _sign(secret, encoded.encode("ascii"))
    token = f"v{TOKEN_VERSION}.{encoded}.{signature}"
    return ApprovalToken(
        token=token,
        actor=str(actor),
        scope=str(scope),
        params_digest=digest,
        nonce=nonce,
        expires_at=time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(expires)),
        issued_at=time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(issued)),
    )


def _parse(token: str) -> tuple[dict[str, Any], str, str]:
    if not token or not isinstance(token, str):
        raise TokenError("缺少审批令牌")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != f"v{TOKEN_VERSION}":
        raise TokenError("审批令牌格式无效")
    encoded, signature = parts[1], parts[2]
    try:
        payload = json.loads(_b64decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise TokenError(f"审批令牌载荷无法解码: {error}") from error
    if not isinstance(payload, dict):
        raise TokenError("审批令牌载荷必须是对象")
    for key in ("v", "actor", "scope", "digest", "nonce", "exp"):
        if key not in payload:
            raise TokenError(f"审批令牌缺少字段: {key}")
    return payload, encoded, signature


def _used_nonces(used_file: Path | None) -> set[str]:
    if used_file is None or not used_file.exists():
        return set()
    used: set[str] = set()
    for line in used_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("nonce"):
            used.add(str(record["nonce"]))
    return used


def verify_token(
    token: str | None,
    *,
    secret: str,
    scope: str,
    params: Mapping[str, Any],
    actor: str | None = None,
    used_file: str | Path | None = None,
    consume: bool = False,
    now: float | None = None,
) -> ApprovalToken:
    """Verify a token without consuming it unless ``consume`` is true."""

    if not token:
        raise ApprovalRequired("该操作需要一次性人工审批令牌（C3）；未提供令牌")
    if not secret:
        raise TokenError("会话没有审批密钥，无法验证令牌")
    payload, encoded, signature = _parse(token)
    expected = _sign(secret, encoded.encode("ascii"))
    if not hmac.compare_digest(expected, signature):
        raise TokenError("审批令牌签名无效")
    if payload["v"] != TOKEN_VERSION:
        raise TokenError("审批令牌版本不支持")
    if str(payload["scope"]) != str(scope):
        raise TokenError(f"审批令牌 scope 不匹配：{payload['scope']} ≠ {scope}")
    current = time.time() if now is None else float(now)
    try:
        expires = int(payload["exp"])
    except (TypeError, ValueError) as error:
        raise TokenError("审批令牌过期时间无效") from error
    if current > expires:
        raise TokenError("审批令牌已过期")
    digest = token_params_digest(scope, params)
    if not hmac.compare_digest(str(payload["digest"]), digest):
        raise TokenError("审批令牌绑定的参数已变化（改后批）")
    if actor is not None and str(payload["actor"]) != str(actor):
        raise TokenError(f"审批令牌 actor 不匹配：{payload['actor']} ≠ {actor}")
    used_path = Path(used_file) if used_file is not None else None
    nonce = str(payload["nonce"])
    if nonce in _used_nonces(used_path):
        raise TokenError("审批令牌已使用（一次性）")
    if consume and used_path is not None:
        mark_used(token, used_file=used_path)
    return ApprovalToken(
        token=str(token),
        actor=str(payload["actor"]),
        scope=str(payload["scope"]),
        params_digest=str(payload["digest"]),
        nonce=nonce,
        expires_at=time.strftime(
            "%Y-%m-%dT%H:%M:%S%z", time.localtime(expires)
        ),
        issued_at=str(payload.get("issued", "")),
    )


def mark_used(token: str, *, used_file: str | Path) -> None:
    """Append a one-time consumption record (journal, not state)."""

    payload, _, _ = _parse(token)
    path = Path(used_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "nonce": str(payload["nonce"]),
        "scope": str(payload["scope"]),
        "used_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()


def require_approval(token: str | None, *, actor: str, scope: str,
                     params_digest: str) -> None:
    """Legacy fail-closed helper used by W1 contract tests.

    There is no signing secret in this signature, so any token must be
    rejected.  Real approvals go through :func:`verify_token` with a secret.
    """

    if not token:
        raise ApprovalRequired("该操作需要一次性审批令牌（C3）；未提供令牌")
    raise ApprovalRequired(
        "该入口没有会话密钥，无法验证审批令牌；请通过 registry 的会话审批路径"
    )
