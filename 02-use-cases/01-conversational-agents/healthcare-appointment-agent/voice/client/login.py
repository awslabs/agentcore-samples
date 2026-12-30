"""Local voice client: Cognito Hosted UI login (authorization code + PKCE) and the browser page.

Usage:
    uv run voice/client/login.py            # opens http://localhost:8765/ in your browser

1. GET /          -> redirect to the Cognito Hosted UI (S256 code challenge, random state)
2. GET /callback  -> exchange the code for tokens with the code verifier (public client, no secret)
3. GET /app       -> healthcare-voice.html
4. GET /session   -> {access_token, ws_url} for the page (same-origin only, never cached)
The page connects straight to the AgentCore Runtime WebSocket, passing the access token as the
`base64UrlBearerAuthorization.<token>` subprotocol (browsers cannot set an Authorization header).
Tokens live only in this process's memory. Sign in as guardian1 / guardian2 (passwords in .env).
"""

import base64
import hashlib
import json
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common import load_env  # noqa: E402

PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}/callback"
PAGE = Path(__file__).resolve().parent / "healthcare-voice.html"

ENV = load_env()
STATE = {"verifier": "", "state": "", "token": None}
_lock = threading.Lock()


def runtime_ws_url() -> str:
    arn = ENV["runtime_arn"]
    return f"wss://bedrock-agentcore.{ENV['aws_region']}.amazonaws.com/runtimes/{quote(arn, safe='')}/ws"


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        # Refuse DNS-rebinding hosts and cross-site requests (the page fetches /session).
        if not super().parse_request():
            return False
        hosts = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
        if self.headers.get("Host") not in hosts or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_error(403)
            return False
        return True

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass  # request lines contain the authorization code

    def redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def send_body(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - http.server API
        parts = urlsplit(self.path)
        if parts.path == "/":
            with _lock:
                STATE["verifier"] = secrets.token_urlsafe(64)
                STATE["state"] = secrets.token_urlsafe(24)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(STATE["verifier"].encode()).digest()).rstrip(b"=")
            query = urlencode(
                {
                    "response_type": "code",
                    "client_id": ENV["cognito_client_id"],
                    "redirect_uri": REDIRECT_URI,
                    "scope": "openid profile",
                    "state": STATE["state"],
                    "code_challenge": challenge.decode(),
                    "code_challenge_method": "S256",
                }
            )
            return self.redirect(f"{ENV['cognito_domain']}/oauth2/authorize?{query}")
        if parts.path == "/callback":
            params = parse_qs(parts.query)
            expected, got = STATE["state"], params.get("state", [""])[0]
            # Empty expected state: no login in progress (or the state was already used).
            if not expected or not secrets.compare_digest(got, expected) or "code" not in params:
                return self.send_body(b"Login failed (state mismatch)", "text/plain", 400)
            resp = requests.post(
                f"{ENV['cognito_domain']}/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": ENV["cognito_client_id"],
                    "code": params["code"][0],
                    "redirect_uri": REDIRECT_URI,
                    "code_verifier": STATE["verifier"],
                },
                timeout=15,
            )
            if resp.status_code != 200:
                return self.send_body(b"Token exchange failed", "text/plain", 400)
            with _lock:
                STATE["token"] = resp.json()["access_token"]
                STATE["state"] = ""  # one-time use
            return self.redirect("/app")
        if parts.path == "/app":
            return self.send_body(PAGE.read_bytes(), "text/html; charset=utf-8")
        if parts.path == "/session":
            if not STATE["token"]:
                return self.send_body(b'{"error":"not logged in"}', "application/json", 401)
            body = json.dumps({"access_token": STATE["token"], "ws_url": runtime_ws_url()}).encode()
            return self.send_body(body, "application/json")
        self.send_error(404)


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Open http://localhost:{PORT}/ (Ctrl+C to stop)")
    webbrowser.open(f"http://localhost:{PORT}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
