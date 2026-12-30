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
