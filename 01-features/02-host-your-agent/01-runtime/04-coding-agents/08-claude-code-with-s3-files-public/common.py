"""Configuration and clients shared by the sample scripts.

Values come from the environment first, then from envvars.config (written by setup.sh).
"""

from __future__ import annotations

import json
import os
import sys

import boto3
from botocore.config import Config

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, "envvars.config")
RUNTIME_FILE = os.path.join(HERE, "runtime_config.json")


def _read_env_file() -> dict:
    values = {}
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if line and "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    values[key] = value.strip().strip('"').strip("'")
    return values


_FILE = _read_env_file()


def cfg(key: str, default: str | None = None) -> str | None:
    return os.environ.get(key) or _FILE.get(key) or default


REGION = cfg("AGENTCORE_REGION", "us-east-1")


def session() -> boto3.Session:
    return boto3.Session(region_name=REGION)


def control():
    return session().client("bedrock-agentcore-control")


def data(read_timeout: int = 900):
    return session().client("bedrock-agentcore", config=Config(read_timeout=read_timeout))


def load_runtime(required: bool = True) -> dict:
    try:
        with open(RUNTIME_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        if required:
            sys.exit("Error: runtime_config.json not found. Run deploy.py first.")
        return {}


def save_runtime(values: dict) -> None:
    with open(RUNTIME_FILE, "w") as f:
        json.dump(values, f, indent=2)
