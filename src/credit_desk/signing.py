"""Standard Webhooks v1 HMAC-SHA256 verification for Sim Hours endpoint calls."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time


class SignatureVerificationError(ValueError):
    """Raised when Standard Webhooks headers are missing, stale, or invalid."""


def _decode_secret(secret: str) -> bytes:
    cleaned = secret.strip()
    if cleaned.startswith("whsec_"):
        cleaned = cleaned[len("whsec_") :]
    # Restore padding if omitted
    pad = (-len(cleaned)) % 4
    if pad:
        cleaned += "=" * pad
    try:
        return base64.b64decode(cleaned)
    except Exception:
        return secret.encode("utf-8")


def sign_standard_webhook(
    *,
    secret: str,
    webhook_id: str,
    webhook_timestamp: int | str,
    raw_body: bytes,
) -> str:
    """Compute the Standard Webhooks v1 signature header value."""
    key = _decode_secret(secret)
    signed_content = f"{webhook_id}.{webhook_timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(key, signed_content, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode('ascii')}"


def verify_standard_webhook(
    *,
    secret: str,
    webhook_id: str | None,
    webhook_timestamp: str | None,
    webhook_signature: str | None,
    raw_body: bytes,
    tolerance_seconds: int = 300,
    now_seconds: float | None = None,
) -> None:
    """Verify Standard Webhooks v1 headers.

    Rejects timestamps older/newer than `tolerance_seconds` (default 5 minutes)
    and validates against any `v1,<b64>` entry in the space-separated signature header.
    """
    if not secret:
        return

    if not webhook_id or not webhook_timestamp or not webhook_signature:
        raise SignatureVerificationError("missing Standard Webhooks headers")

    try:
        ts = int(webhook_timestamp)
    except ValueError as exc:
        raise SignatureVerificationError("invalid webhook-timestamp") from exc

    now = time.time() if now_seconds is None else now_seconds
    if abs(now - ts) > tolerance_seconds:
        raise SignatureVerificationError("webhook-timestamp outside 5-minute tolerance")

    expected = sign_standard_webhook(
        secret=secret,
        webhook_id=webhook_id,
        webhook_timestamp=ts,
        raw_body=raw_body,
    )

    candidates = [part.strip() for part in webhook_signature.split() if part.strip()]
    for candidate in candidates:
        if hmac.compare_digest(candidate, expected):
            return

    raise SignatureVerificationError("invalid webhook-signature")
