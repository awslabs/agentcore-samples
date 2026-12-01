"""Tests for the CLI-project cleanup in the claude-agent-sdk and google-adk samples.

Each cleanup.py runs as a subprocess from a temporary copy (so real results/ files are never
touched), with a stub `agentcore` on PATH and a stub `boto3` that makes no AWS calls.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_SUPPORTED_FRAMEWORKS_DIR = Path(__file__).parents[1]
_FRAMEWORKS = ("claude-agent-sdk", "google-adk")

_STUB_AGENTCORE = """#!{python}
import json, os, sys
from pathlib import Path
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == os.environ.get("STUB_FAIL"):
    sys.exit(1)
if sys.argv[1:3] == ["remove", "runtime"]:
    spec_path = Path("agentcore/agentcore.json")
    spec = json.loads(spec_path.read_text())
    name = sys.argv[sys.argv.index("--name") + 1]
    spec["runtimes"] = [rt for rt in spec["runtimes"] if rt["name"] != name]
    spec_path.write_text(json.dumps(spec))
"""

_STUB_BOTO3 = """
import os


class _Client:
    def __getattr__(self, name):
        if name == os.environ.get("STUB_BOTO3_FAIL"):
            raise RuntimeError(f"stub failure in {name}")
        return lambda *args, **kwargs: {}


def client(*args, **kwargs):
    return _Client()
"""


def _runtime(name: str) -> dict[str, str]:
    return {"name": name, "build": "CodeZip", "entrypoint": "main.py"}


def _run(
    framework: str,
    tmp_path: Path,
    runtimes: list[dict[str, str]],
    fail: str = "",
    cli: bool = True,
    boto3_fail: str = "",
    rerun: bool = False,
):
    sample = tmp_path / "sample"
    project = sample / "Proj"
    config = sample / "agent_config.json"
    log = tmp_path / "agentcore.log"
    if rerun:
        log.unlink(missing_ok=True)
        return _exec(tmp_path, sample, project, config, log, fail, boto3_fail)
    sample.mkdir()
    shutil.copy(_SUPPORTED_FRAMEWORKS_DIR / framework / "cleanup.py", sample / "cleanup.py")
    (project / "agentcore").mkdir(parents=True)
    (project / "agentcore" / "agentcore.json").write_text(
        json.dumps({"name": "Proj", "version": 2, "runtimes": runtimes, "memories": []})
    )
    config.write_text(
        json.dumps(
            {
                "agent_id": "HRAssistant-abc",
                "agent_name": "HRAssistant",
                "project_dir": "Proj",
                "cw_log_group": "/aws/bedrock-agentcore/runtimes/HRAssistant-abc-DEFAULT",
                "region": "us-east-1",
            }
        )
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if cli:
        stub = bin_dir / "agentcore"
        stub.write_text(_STUB_AGENTCORE.format(python=sys.executable))
        stub.chmod(0o755)
    fake_site = tmp_path / "site"
    fake_site.mkdir()
    (fake_site / "boto3.py").write_text(_STUB_BOTO3)
    return _exec(tmp_path, sample, project, config, log, fail, boto3_fail)


def _exec(tmp_path: Path, sample: Path, project: Path, config: Path, log: Path, fail: str, boto3_fail: str):
    bin_dir = tmp_path / "bin"
    # Drop any real agentcore from PATH so only the stub (or nothing) is found.
    path = [p for p in os.environ["PATH"].split(os.pathsep) if not (Path(p) / "agentcore").exists()]
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("AWS_")},
        "PATH": os.pathsep.join([str(bin_dir), *path]),
        "PYTHONPATH": str(tmp_path / "site"),
        "STUB_LOG": str(log),
        "STUB_FAIL": fail,
        "STUB_BOTO3_FAIL": boto3_fail,
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    result = subprocess.run(
        [sys.executable, str(sample / "cleanup.py")],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    spec = json.loads((project / "agentcore" / "agentcore.json").read_text())
    return result, calls, spec, config


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_cleanup_removes_only_this_samples_runtime(framework: str, tmp_path: Path) -> None:
    result, calls, spec, config = _run(framework, tmp_path, [_runtime("HRAssistant"), _runtime("OtherAgent")])

    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == [
        ["remove", "runtime", "--name", "HRAssistant"],
        ["deploy", "--yes", "--region", "us-east-1"],
    ]
    assert [rt["name"] for rt in spec["runtimes"]] == ["OtherAgent"]
    assert "Keeping the project's other resources: runtimes: OtherAgent" in result.stdout
    assert "deletes its stack" not in result.stdout
    assert not config.exists()
    assert "Cleanup complete." in result.stdout


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_cleanup_says_stack_is_deleted_only_when_project_is_left_empty(framework: str, tmp_path: Path) -> None:
    result, calls, spec, _ = _run(framework, tmp_path, [_runtime("HRAssistant")])

    assert result.returncode == 0, result.stdout + result.stderr
    assert calls[0] == ["remove", "runtime", "--name", "HRAssistant"]
    assert spec["runtimes"] == []
    assert "deploy --yes` deletes its stack" in result.stdout


@pytest.mark.parametrize("framework", _FRAMEWORKS)
@pytest.mark.parametrize("failing_command", ["remove", "deploy"])
def test_cli_failure_keeps_state_and_exits_nonzero(framework: str, failing_command: str, tmp_path: Path) -> None:
    result, _, _, config = _run(framework, tmp_path, [_runtime("HRAssistant")], fail=failing_command)

    assert result.returncode == 1
    assert config.exists()
    assert "Cleanup INCOMPLETE" in result.stdout
    assert "Runtime HRAssistant in project" in result.stdout
    assert "re-run: python cleanup.py" in result.stdout
    assert "Cleanup complete." not in result.stdout


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_missing_cli_keeps_state_and_exits_nonzero(framework: str, tmp_path: Path) -> None:
    result, calls, spec, config = _run(framework, tmp_path, [_runtime("HRAssistant")], cli=False)

    assert result.returncode == 1
    assert calls == []
    assert [rt["name"] for rt in spec["runtimes"]] == ["HRAssistant"]
    assert "agentcore not found" in result.stdout
    assert config.exists()
    assert "Cleanup INCOMPLETE" in result.stdout
    assert "Cleanup complete." not in result.stdout


@pytest.mark.parametrize("framework", _FRAMEWORKS)
def test_retry_after_later_failure_skips_finished_cli_step(framework: str, tmp_path: Path) -> None:
    # Run 1: the CLI step succeeds, then the IAM step fails.
    result, calls, spec, config = _run(framework, tmp_path, [_runtime("HRAssistant")], boto3_fail="delete_role_policy")

    assert result.returncode == 1
    assert calls == [
        ["remove", "runtime", "--name", "HRAssistant"],
        ["deploy", "--yes", "--region", "us-east-1"],
    ]
    assert spec["runtimes"] == []
    assert json.loads(config.read_text())["cli_cleanup_done"] is True
    assert "IAM role AgentCoreOnlineEvaluationRole" in result.stdout.split("Still present")[1]
    assert "Runtime HRAssistant in project" not in result.stdout.split("Still present")[1]

    # Run 2: the CLI is not called again (deploying the empty project would fail), and cleanup completes.
    result, calls, _, config = _run(framework, tmp_path, [], rerun=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == []
    assert "removed by an earlier run" in result.stdout
    assert not config.exists()
    assert "Cleanup complete." in result.stdout
