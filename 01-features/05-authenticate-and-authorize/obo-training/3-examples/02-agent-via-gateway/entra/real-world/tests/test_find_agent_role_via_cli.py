"""Offline tests for the CLI role lookup in 04_grant_agent_iam_permissions.py.

- The lookup passes the runtime ARN's region to `runtime get`.
- The script stops before any IAM write when the role ARN's account differs
  from the boto3 caller account, and writes when they match.

A fake `agentcore` on PATH records its argv and answers `status --json` and
`runtime get`; boto3 clients are replaced with in-memory fakes. No AWS calls
are made. Run from real-world/:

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
ROLE_NAME = "AgentCore-oboTestAgent-ExecutionRole"
# A second placeholder account ID from the AWS documentation.
OTHER_ACCOUNT = "444455556666"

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
    # Checks sys.modules first: find_spec() raises on an earlier stub, which
    # has no __spec__, so it is only called for modules not yet imported.
    for name in ("boto3", "botocore", "botocore.exceptions", "dotenv"):
        top = name.split(".")[0]
        if name in sys.modules or (top not in sys.modules and importlib.util.find_spec(top) is not None):
            continue
        if top in sys.modules and not getattr(sys.modules[top], "_offline_test_stub", False):
            continue
        stub = types.ModuleType(name)
        stub._offline_test_stub = True
        stub.ClientError = Exception
        stub.load_dotenv = lambda *a, **k: None
        sys.modules[name] = stub
    spec = importlib.util.spec_from_file_location("grant_agent_iam_permissions", DEPLOY_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _setup_fake_cli(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """Put a fake `agentcore` on PATH and create a CLI project folder."""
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
    return project_dir, log


def test_runtime_get_receives_region_from_runtime_arn(tmp_path, monkeypatch):
    project_dir, log = _setup_fake_cli(tmp_path, monkeypatch)

    role_arn = _load_script().find_agent_role_via_cli(RUNTIME_NAME, project_dir)

    # The full ARN is kept so main() can check its account before writing.
    assert role_arn == ROLE_ARN
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    get_call = next(c for c in calls if c[:2] == ["runtime", "get"])
    assert get_call[get_call.index("--id") + 1] == "oboTestAgent-abc123"
    assert get_call[get_call.index("--region") + 1] == "eu-central-1"


class _FakeSts:
    def __init__(self, account: str):
        self.account = account

    def get_caller_identity(self):
        return {"Account": self.account}


class _FakeIam:
    def __init__(self):
        self.put_role_policy_calls: list[dict] = []

    def put_role_policy(self, **kwargs):
        self.put_role_policy_calls.append(kwargs)


def _run_main(tmp_path, monkeypatch, caller_account: str, iam: _FakeIam) -> None:
    """Run main() against the fake CLI with fake STS/IAM clients."""
    _setup_fake_cli(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_RUNTIME_NAME", RUNTIME_NAME)
    monkeypatch.setenv("AGENT_WORKLOAD_NAME", "obo-test-workload")
    monkeypatch.delenv("AGENT_EXECUTION_ROLE_NAME", raising=False)

    module = _load_script()
    clients = {"sts": _FakeSts(caller_account), "iam": iam}

    def fake_client(service, *args, **kwargs):
        if service not in clients:
            raise AssertionError(f"unexpected boto3 client: {service}")
        return clients[service]

    monkeypatch.setattr(module.boto3, "client", fake_client, raising=False)
    monkeypatch.setattr(module, "load_dotenv", lambda *a, **k: None)
    # main() derives real-world/ from __file__; point it at tmp_path so the
    # project folder is the fake one created above.
    monkeypatch.setattr(module, "__file__", str(tmp_path / "deploy" / DEPLOY_SCRIPT.name))
    module.main()


def test_account_mismatch_stops_before_iam_write(tmp_path, monkeypatch, capsys):
    iam = _FakeIam()
    try:
        _run_main(tmp_path, monkeypatch, OTHER_ACCOUNT, iam)
    except SystemExit as e:
        assert e.code == 1
    else:
        raise AssertionError("main() should exit on an account mismatch")

    assert iam.put_role_policy_calls == []
    err = capsys.readouterr().err
    assert "111122223333" in err
    assert OTHER_ACCOUNT in err
    assert "AWS_PROFILE" in err


def test_matching_account_writes_policy(tmp_path, monkeypatch):
    iam = _FakeIam()
    _run_main(tmp_path, monkeypatch, "111122223333", iam)

    assert len(iam.put_role_policy_calls) == 1
    call = iam.put_role_policy_calls[0]
    assert call["RoleName"] == ROLE_NAME
    assert "111122223333" in call["PolicyDocument"]
