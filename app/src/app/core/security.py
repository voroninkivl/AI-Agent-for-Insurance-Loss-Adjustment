from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from src.app.core.config import settings


class TokenError(ValueError):
    pass


def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _base64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(f"{value}{padding}".encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise TokenError("Invalid token encoding") from exc


def _json_dumps(data: dict[str, Any]) -> bytes:
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _sign(message: bytes) -> str:
    signature = hmac.new(settings.jwt_secret_key.encode("utf-8"), message, hashlib.sha256).digest()
    return _base64url_encode(signature)


def create_access_token(subject: str) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    expires_in = settings.jwt_access_token_expire_minutes * 60
    expires_at = now + timedelta(seconds=expires_in)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": subject,
        "typ": "access",
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }

    signing_input = b".".join(
        [
            _base64url_encode(_json_dumps(header)).encode("ascii"),
            _base64url_encode(_json_dumps(payload)).encode("ascii"),
        ]
    )
    return f"{signing_input.decode('ascii')}.{_sign(signing_input)}", expires_in


def decode_access_token(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenError("Invalid token format")

    header_segment, payload_segment, signature = parts
    signing_input = f"{header_segment}.{payload_segment}".encode("ascii")
    expected_signature = _sign(signing_input)
    if not hmac.compare_digest(signature, expected_signature):
        raise TokenError("Invalid token signature")

    try:
        header = json.loads(_base64url_decode(header_segment))
        payload = json.loads(_base64url_decode(payload_segment))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise TokenError("Invalid token payload") from exc

    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise TokenError("Unsupported token header")
    if payload.get("typ") != "access":
        raise TokenError("Unsupported token type")

    exp = payload.get("exp")
    if not isinstance(exp, int):
        raise TokenError("Token expiration is missing")
    if datetime.now(timezone.utc).timestamp() >= exp:
        raise TokenError("Token has expired")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise TokenError("Token subject is missing")

    return payload
