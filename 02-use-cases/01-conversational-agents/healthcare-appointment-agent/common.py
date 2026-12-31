"""Shared helpers for the setup, test and cleanup scripts (account-agnostic)."""

import os
from pathlib import Path

import boto3

SAMPLE_DIR = Path(__file__).resolve().parent
ENV_FILE = SAMPLE_DIR / ".env"
STACK_NAME = os.environ.get("STACK_NAME", "healthcare-voice")


def load_env() -> dict:
    """Read KEY=value lines from the sample's git-ignored .env (environment wins)."""
    values = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"')
    values.update({k: v for k, v in os.environ.items() if k in values})
    return values


def update_env(**updates) -> None:
    values = load_env() if ENV_FILE.exists() else {}
    values.update({k: str(v) for k, v in updates.items()})
    ENV_FILE.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    ENV_FILE.chmod(0o600)


def region() -> str:
    return os.environ.get("AWS_REGION") or boto3.Session().region_name or "us-east-1"


def session() -> boto3.Session:
    return boto3.Session(region_name=region())


def account_id() -> str:
    return session().client("sts").get_caller_identity()["Account"]


def stack_outputs(name: str = STACK_NAME) -> dict:
    stack = session().client("cloudformation").describe_stacks(StackName=name)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def user_token(username: str, env: dict | None = None) -> str:
    """Access token for a test user (USER_PASSWORD_AUTH; the browser client uses PKCE instead)."""
    env = env or load_env()
    result = (
        session()
        .client("cognito-idp")
        .initiate_auth(
            ClientId=env["cognito_client_id"],
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": username, "PASSWORD": env[f"password_{username}"]},
        )
    )
    return result["AuthenticationResult"]["AccessToken"]


def fhir_request(method: str, path: str, body: dict | None = None, params: dict | None = None):
    """SigV4-signed HealthLake FHIR REST call."""
    import json

    import requests
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    url = load_env()["healthlake_endpoint"].rstrip("/") + "/" + path
    data = json.dumps(body) if body is not None else None
    req = AWSRequest(
        method=method, url=url, data=data, params=params, headers={"Content-Type": "application/fhir+json"}
    )
    SigV4Auth(session().get_credentials().get_frozen_credentials(), "healthlake", region()).add_auth(req)
    prepared = req.prepare()
    return requests.request(method, prepared.url, headers=dict(prepared.headers), data=data, timeout=30)


POLICY_SESSION_HEADER = "x-amzn-bedrock-agentcore-policy-session-id"


class GatewaySession:
    """Minimal MCP JSON-RPC client for direct `tools/call` against the gateway.

    One instance = one Dogwood policy session (a fresh UUID unless one is given). The
    gateway scopes temporal history to (session id, user identity).
    """

    def __init__(self, url: str, token: str, session_id: str | None = None):
        import uuid

        self.url, self.token = url, token
        self.session_id = session_id or str(uuid.uuid4())
        self._id = 0

    def call(self, tool: str, **arguments) -> dict:
        """Returns {"decision": ALLOW|DENY|ERROR, "result": <tool JSON>|None, "error": <json-rpc error>|None}."""
        import json

        import requests

        self._id += 1
        resp = requests.post(
            self.url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                POLICY_SESSION_HEADER: self.session_id,
            },
            json={
                "jsonrpc": "2.0",
                "id": self._id,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
            timeout=30,
        )
        if resp.status_code != 200:
            return {"decision": "ERROR", "result": None, "error": {"http": resp.status_code, "body": resp.text[:300]}}
        body = resp.json()
        if "error" in body:
            denied = body["error"].get("code") == -32002 and "Denied" in body["error"].get("message", "")
            return {"decision": "DENY" if denied else "ERROR", "result": None, "error": body["error"]}
        content = body["result"].get("content") or [{}]
        try:
            result = json.loads(content[0].get("text", "{}"))
        except ValueError:
            # Permitted, but the target failed (gateway error text instead of the tool's JSON).
            return {"decision": "ERROR", "result": None, "error": {"message": content[0].get("text", "")[:300]}}
        return {"decision": "ALLOW", "result": result, "error": None}
