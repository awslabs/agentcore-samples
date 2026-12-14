"""Unit tests for frontend/app.py's /auth/callback error handling.

authorize_access_token validates the ID token Okta returns. The stub below runs
the installed Authlib's own ID-token claim validation on an expired token, so it
raises the same ExpiredTokenError the real callback would: authlib.jose's on
Authlib 1.3.2-1.6, joserfc's on Authlib 1.7+.

Run from real-world/ (after `pip install -r requirements.txt pytest`):
    python -m pytest tests
"""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import pytest
from authlib.integrations.base_client import OAuthError
from authlib.oidc.core import CodeIDToken
from fastapi.testclient import TestClient

_APP = Path(__file__).resolve().parent.parent / "frontend" / "app.py"
_ENV = {
    "OKTA_DOMAIN": "example.okta.com",
    "OKTA_AUTH_SERVER_ID": "default",
    "FRONTEND_CLIENT_ID": "web-app-client",
    "FRONTEND_CLIENT_SECRET": "test-secret",
    "FRONTEND_REDIRECT_URI": "http://localhost:8000/auth/callback",
}


@pytest.fixture
def frontend(monkeypatch):
    for name, value in _ENV.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("okta_frontend_app", _APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _expired_id_token_claims() -> CodeIDToken:
    now = int(time.time())
    issuer = f"https://{_ENV['OKTA_DOMAIN']}/oauth2/{_ENV['OKTA_AUTH_SERVER_ID']}"
    payload = {
        "iss": issuer,
        "sub": "user-1",
        "aud": _ENV["FRONTEND_CLIENT_ID"],
        "iat": now - 7200,
        "exp": now - 3600,
        "nonce": "n-1",
    }
    return CodeIDToken(
        payload,
        {"alg": "RS256"},
        {"iss": {"values": [issuer]}},
        {"nonce": "n-1", "client_id": _ENV["FRONTEND_CLIENT_ID"]},
    )


def _callback(frontend, monkeypatch, authorize_access_token):
    monkeypatch.setattr(frontend.oauth.okta, "authorize_access_token", authorize_access_token)
    with TestClient(frontend.app, raise_server_exceptions=False) as client:
        return client.get("/auth/callback", params={"code": "c", "state": "s"}, follow_redirects=False)


def test_expired_id_token_returns_400(frontend, monkeypatch):
    raised: list[Exception] = []

    async def authorize_access_token(request, **kwargs):
        try:
            _expired_id_token_claims().validate(leeway=120)
        except Exception as e:
            raised.append(e)
            raise
        raise AssertionError("expired ID token passed validation")

    response = _callback(frontend, monkeypatch, authorize_access_token)
    assert type(raised[0]).__name__ == "ExpiredTokenError"
    assert response.status_code == 400
    assert "OAuth callback failed" in response.json()["detail"]


def test_oauth_error_still_returns_400(frontend, monkeypatch):
    async def authorize_access_token(request, **kwargs):
        raise OAuthError(error="access_denied", description="User denied consent")

    response = _callback(frontend, monkeypatch, authorize_access_token)
    assert response.status_code == 400
    assert "access_denied" in response.json()["detail"]


def test_valid_callback_signs_the_user_in(frontend, monkeypatch):
    async def authorize_access_token(request, **kwargs):
        return {"access_token": "at-1", "userinfo": {"sub": "user-1", "name": "Test User"}}

    response = _callback(frontend, monkeypatch, authorize_access_token)
    assert response.status_code == 302
    assert response.headers["location"] == "/"
