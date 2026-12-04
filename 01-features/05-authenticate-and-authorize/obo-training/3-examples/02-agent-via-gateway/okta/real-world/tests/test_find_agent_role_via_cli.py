"""Offline test: the CLI role lookup passes the runtime ARN's region to `runtime get`.

A fake `agentcore` on PATH records its argv and answers `status --json` and
`runtime get`. No AWS calls are made. Run from real-world/:

    python -m pytest tests/
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import types
from pathlib import Path

DEPLOY_SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "04_grant_agent_iam_permissions.py"
RUNTIME_NAME = "oboTestAgent"
# Placeholder account ID from the AWS documentation.
RUNTIME_ARN = "arn:aws:bedrock-agentcore:eu-central-1:111122223333:runtime/oboTestAgent-abc123"
ROLE_ARN = "arn:aws:iam::111122223333:role/AgentCore-oboTestAgent-ExecutionRole"

FAKE_AGENTCORE = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_AGENTCORE_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[:2] == ["status", "--json"]:
    print(json.dumps({"resources": [
        {"resourceType": "runtime", "name": os.environ["FAKE_RUNTIME_NAME"], "arn": os.environ["FAKE_RUNTIME_ARN"]}
    ]}))
elif args[:2] == ["runtime", "get"]:
    region = args[args.index("--region") + 1] if "--region" in args else os.environ.get("AWS_REGION", "")
    if region != os.environ["FAKE_RUNTIME_ARN"].split(":")[3]:
        print("ResourceNotFoundException: runtime not found in " + region, file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"roleArn": os.environ["FAKE_ROLE_ARN"]}))
else:
    sys.exit(2)
"""


def _load_script():
    # The script imports boto3 and dotenv at module level; stub them if this
    # environment does not have them, since the CLI path never touches AWS.
    for name in ("boto3", "botocore", "botocore.exceptions", "dotenv"):
        if importlib.util.find_spec(name.split(".")[0]) is None:
            stub = types.ModuleType(name)
            stub.ClientError = Exception
            stub.load_dotenv = lambda *a, **k: None
            sys.modules[name] = stub
    spec = importlib.util.spec_from_file_location("grant_agent_iam_permissions", DEPLOY_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runtime_get_receives_region_from_runtime_arn(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "agentcore"
    fake.write_text(FAKE_AGENTCORE)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)

    project_dir = tmp_path / RUNTIME_NAME
    (project_dir / "agentcore").mkdir(parents=True)
    (project_dir / "agentcore" / "agentcore.json").write_text("{}")

    log = tmp_path / "argv.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_AGENTCORE_LOG", str(log))
    monkeypatch.setenv("FAKE_RUNTIME_NAME", RUNTIME_NAME)
    monkeypatch.setenv("FAKE_RUNTIME_ARN", RUNTIME_ARN)
    monkeypatch.setenv("FAKE_ROLE_ARN", ROLE_ARN)
    # A shell default that differs from the deployed region.
    monkeypatch.setenv("AWS_REGION", "us-west-2")

    role = _load_script().find_agent_role_via_cli(RUNTIME_NAME, project_dir)

    assert role == "AgentCore-oboTestAgent-ExecutionRole"
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    get_call = next(c for c in calls if c[:2] == ["runtime", "get"])
    assert get_call[get_call.index("--id") + 1] == "oboTestAgent-abc123"
    assert get_call[get_call.index("--region") + 1] == "eu-central-1"
