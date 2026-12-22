"""
Caller identity for an invocation.

AgentCore Runtime validates the caller's Cognito access token (signature,
issuer, expiry and client) before it runs this code, and forwards the
Authorization header because the runtime allowlists it. The user is the
token's `sub` claim, never a value from the request payload: anyone holding
a valid token can call the runtime directly and put any user_id in the
payload.

Each runtime session belongs to one user. The chat API starts every session
ID with the user's `sub`, so a session ID that doesn't is refused here. That
keeps one user from reading or writing another user's session, even when
calling the runtime directly.
"""

import base64
import json
from dataclasses import dataclass
from typing import Any, Mapping, Optional


class IdentityError(Exception):
    """The invocation carries no usable caller identity."""


@dataclass(frozen=True)
class Caller:
    user_id: str
    session_id: str


def _token_claims(token: str) -> dict:
    """Read a JWT's claims. The runtime has already verified the signature."""
    parts = token.split(".")
    if len(parts) != 3:
        raise IdentityError("Authorization header is not a JWT")
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, json.JSONDecodeError) as e:
        raise IdentityError("JWT claims are not readable") from e
    if not isinstance(claims, dict):
        raise IdentityError("JWT claims are not an object")
    return claims


def _header(headers: Optional[Mapping[str, str]], name: str) -> str:
    for key, value in (headers or {}).items():
        if key.lower() == name.lower():
            return value or ""
    return ""


def caller_from_context(context: Any) -> Caller:
    """The verified user and their session for this invocation."""
    authorization = _header(getattr(context, "request_headers", None), "Authorization")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise IdentityError("missing bearer token")

    claims = _token_claims(token.strip())
    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not user_id:
        raise IdentityError("token has no sub claim")
    if claims.get("token_use") != "access":
        raise IdentityError("token is not an access token")

    session_id = getattr(context, "session_id", None) or ""
    if not session_id.startswith(f"{user_id}-"):
        raise IdentityError("session does not belong to the caller")

    return Caller(user_id=user_id, session_id=session_id)
