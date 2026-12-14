"""Settings and shared helpers.

The region comes from AWS_REGION (default us-west-2). It must offer AgentCore Runtime with the X86_64
architecture and the model in MODEL_ID.
"""

import json
import os
import sys
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parent.parent
REGION = os.environ.get("AWS_REGION", "us-west-2")
NAME = "ratecalc-x86"
STACK_NAME = NAME
STATE_FILE = ROOT / f".state-{REGION}.json"
# A cross-region inference profile; FOUNDATION_MODEL_ID is the model behind it (for the IAM policy).
MODEL_ID = os.environ.get("MODEL_ID", "us.anthropic.claude-opus-5-5")
FOUNDATION_MODEL_ID = MODEL_ID.split(".", 1)[1]


def log(msg: str) -> None:
    print(f"\033[1;36m[{NAME}]\033[0m {msg}", file=sys.stderr, flush=True)


def die(msg: str):
    print(f"\033[1;31m[{NAME}]\033[0m {msg}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def client(service: str, read_timeout: int = 60):
    return boto3.client(
        service,
        region_name=REGION,
        config=Config(read_timeout=read_timeout, retries={"max_attempts": 3, "mode": "standard"}),
    )


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def stack_outputs() -> dict:
    cfn = client("cloudformation")
    try:
        stack = cfn.describe_stacks(StackName=STACK_NAME)["Stacks"][0]
    except cfn.exceptions.ClientError as e:
        if "does not exist" in str(e):
            return {}
        raise
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def architecture(runtime: dict) -> str:
    """The architecture a GetAgentRuntime response reports (no cpuConfigurations means ARM64)."""
    return (runtime.get("cpuConfigurations") or [{}])[0].get("architecture", "ARM64")
