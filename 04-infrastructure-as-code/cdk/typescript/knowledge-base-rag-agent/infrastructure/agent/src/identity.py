"""
Caller identity for an invocation.

AgentCore Runtime validates the caller's Cognito access token before it runs
this code, and forwards the Authorization header because the runtime
allowlists it. The agent verifies the token again (signature, issuer, expiry,
token use and app client) against the user pool's published keys, so its
identity check holds even if the runtime's authorizer configuration changes.
The user is the token's `sub` claim, never a value from the request payload:
anyone holding a valid token can call the runtime directly and put any
user_id in the payload.

Each runtime session belongs to one user. The chat API starts every session
ID with the user's `sub`, so a session ID that doesn't is refused here. That
keeps one user from reading or writing another user's session, even when
calling the runtime directly.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional

import jwt


class IdentityError(Exception):
    """The invocation carries no usable caller identity."""


@dataclass(frozen=True)
class Caller:
    user_id: str
    session_id: str


_jwks_clients: dict = {}


def _issuer() -> str:
    pool_id = os.environ.get("COGNITO_USER_POOL_ID")
    if not pool_id:
        raise IdentityError("COGNITO_USER_POOL_ID is not set")
    region = pool_id.split("_", 1)[0]
    return f"https://cognito-idp.{region}.amazonaws.com/{pool_id}"


def _signing_key(token: str, issuer: str):
    """The user pool key that signed the token, fetched once and cached."""
    client = _jwks_clients.get(issuer)
    if client is None:
        client = jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", cache_keys=True)
        _jwks_clients[issuer] = client
    return client.get_signing_key_from_jwt(token).key


def _verified_claims(token: str) -> dict:
    client_id = os.environ.get("COGNITO_CLIENT_ID")
    if not client_id:
        raise IdentityError("COGNITO_CLIENT_ID is not set")
    issuer = _issuer()
    try:
        claims = jwt.decode(
            token,
            _signing_key(token, issuer),
            algorithms=["RS256"],
            issuer=issuer,
            # Cognito access tokens carry client_id, not aud
            options={"require": ["exp", "iat", "iss", "sub", "token_use", "client_id"], "verify_aud": False},
        )
    except jwt.PyJWTError as e:
        raise IdentityError(f"token rejected: {type(e).__name__}") from e
    if claims.get("token_use") != "access":
        raise IdentityError("token is not an access token")
    if claims.get("client_id") != client_id:
        raise IdentityError("token was issued to another app client")
    return claims


def _header(headers: Mapping[str, str] | None, name: str) -> str:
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

    claims = _verified_claims(token.strip())
    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not user_id:
        raise IdentityError("token has no sub claim")

    session_id = getattr(context, "session_id", None) or ""
    if not session_id.startswith(f"{user_id}-"):
        raise IdentityError("session does not belong to the caller")

    return Caller(user_id=user_id, session_id=session_id)
