"""
Cleanup all AWS resources created by the Claude Agent SDK evaluation sample.

Deletes:
  - AgentCore Runtime HRAssistant: `agentcore remove runtime --name HRAssistant`, then
    `agentcore deploy --yes` in the CLI project (other project resources are kept; the
    stack is deleted only when the project is left empty)
  - Custom evaluators
  - Online evaluation config
  - IAM role (AgentCoreOnlineEvaluationRole)
  - CloudWatch log groups

Usage:
    python cleanup.py [--region REGION] [--config PATH]

Safe to run multiple times (idempotent). If any step fails, local state files are kept,
the script lists what remains, and it exits nonzero so you can fix the cause and re-run it.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

_SCRIPT_DIR = Path(__file__).parent
_DEFAULT_CONFIG = _SCRIPT_DIR / "agent_config.json"

parser = argparse.ArgumentParser(description="Cleanup Claude Agent SDK evaluation resources")
parser.add_argument("--region", default=None, help="AWS region")
parser.add_argument("--config", default=str(_DEFAULT_CONFIG), help="Path to agent_config.json")
args = parser.parse_args()

_cfg = {}
_config_path = Path(args.config)
if _config_path.exists():
    _cfg = json.loads(_config_path.read_text())

REGION = args.region or _cfg.get("region", "us-east-1")
AGENT_ID = _cfg.get("agent_id", "")
PROJECT_DIR = _SCRIPT_DIR / _cfg["project_dir"] if _cfg.get("project_dir") else None
CW_LOG_GROUP = _cfg.get("cw_log_group", "")

print("=" * 60)
print("Cleanup — Claude Agent SDK Evaluation Resources")
print("=" * 60)
print(f"  Region: {REGION}")

cp_client = boto3.client("bedrock-agentcore-control", region_name=REGION)
iam_client = boto3.client("iam")
logs_client = boto3.client("logs", region_name=REGION)
RUNTIME_NAME = _cfg.get("agent_name", "HRAssistant")
_failures: list[str] = []


def _safe(fn, label):
    try:
        fn()
        print(f"  ✓ {label}")
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code in ("ResourceNotFoundException", "NoSuchEntity", "NotFoundException"):
            print(f"  - {label} (already deleted)")
        else:
            print(f"  ✗ {label}: {e}")
            _failures.append(label)
    except Exception as e:  # noqa: BLE001 - best-effort teardown, report and continue
        print(f"  ✗ {label}: {e}")
        _failures.append(label)


# 1. Delete online evaluation config
print("\n[1/5] Deleting online evaluation config ...")
_online_path = _SCRIPT_DIR / "results" / "online_eval_config.json"
if _online_path.exists():
    _online_cfg = json.loads(_online_path.read_text())
    config_id = _online_cfg.get("config_id", "")
    if config_id:
        _safe(
            lambda: cp_client.delete_online_evaluation_config(onlineEvaluationConfigId=config_id),
            f"Online config {config_id}",
        )
else:
    print("  - No online config found (skipping)")

# 2. Delete custom evaluators
print("\n[2/5] Deleting custom evaluators ...")
_results_path = _SCRIPT_DIR / "results" / "on_demand_results.json"
if _results_path.exists():
    _results = json.loads(_results_path.read_text())
    evaluator_id = _results.get("custom_evaluator_id", "")
    if evaluator_id:
        _safe(
            lambda: cp_client.delete_evaluator(evaluatorId=evaluator_id),
            f"Evaluator {evaluator_id}",
        )
else:
    print("  - No evaluator results found (skipping)")

# 3. Delete AgentCore Runtime
print("\n[3/5] Deleting AgentCore Runtime ...")
_spec_path = PROJECT_DIR / "agentcore" / "agentcore.json" if PROJECT_DIR else None


def _remove_runtime_with_cli() -> None:
    """Remove only this sample's Runtime from the CLI project, then deploy the change."""
    label = f"Runtime {RUNTIME_NAME} in project {PROJECT_DIR}"
    if shutil.which("agentcore") is None:
        print("  ✗ agentcore not found. Run: npm install -g @aws/agentcore@^1.3.0")
        _failures.append(label)
        return
    spec = json.loads(_spec_path.read_text())
    steps = []
    if any(rt.get("name") == RUNTIME_NAME for rt in spec.get("runtimes", [])):
        steps.append(["remove", "runtime", "--name", RUNTIME_NAME])
    others = [
        f"{key}: {item.get('name', '?') if isinstance(item, dict) else item}"
        for key, items in spec.items()
        if isinstance(items, list)
        for item in items
        if not (key == "runtimes" and isinstance(item, dict) and item.get("name") == RUNTIME_NAME)
    ]
    if others:
        print(f"  Keeping the project's other resources: {', '.join(others)}")
        print("  `agentcore deploy --yes` updates the stack without this Runtime.")
    else:
        print("  The project is left empty, so `agentcore deploy --yes` deletes its stack.")
    steps.append(["deploy", "--yes", "--region", REGION])
    for cli_args in steps:
        result = subprocess.run(["agentcore", *cli_args], cwd=str(PROJECT_DIR), check=False)
        if result.returncode != 0:
            print(f"  ✗ agentcore {' '.join(cli_args[:2])} failed in {PROJECT_DIR}")
            _failures.append(label)
            return
    print(f"  ✓ {label}")
    # Record the finished CLI step so a re-run after a later failure skips it: deploying the
    # emptied project again would fail because its stack is already gone.
    _cfg["cli_cleanup_done"] = True
    _config_path.write_text(json.dumps(_cfg, indent=2))


if _cfg.get("cli_cleanup_done"):
    print(f"  - Runtime {RUNTIME_NAME} in project {PROJECT_DIR} (removed by an earlier run)")
elif _spec_path and _spec_path.exists():
    _remove_runtime_with_cli()
elif PROJECT_DIR:
    # deploy.py deployed the Runtime with the CLI; deleting it directly would orphan the stack.
    print(f"  ✗ AgentCore CLI project not found at {PROJECT_DIR}; cannot remove its stack.")
    _failures.append(f"Runtime {RUNTIME_NAME} (stack of project {PROJECT_DIR.name})")
elif AGENT_ID:
    _safe(
        lambda: cp_client.delete_agent_runtime(agentRuntimeId=AGENT_ID),
        f"Runtime {AGENT_ID}",
    )
else:
    print("  - No agent ID found (skipping)")

# 4. Delete IAM role
print("\n[4/5] Deleting IAM role ...")
ROLE_NAME = "AgentCoreOnlineEvaluationRole"


def _delete_role():
    iam_client.delete_role_policy(RoleName=ROLE_NAME, PolicyName="AgentCoreOnlineEvalPolicy")
    iam_client.delete_role(RoleName=ROLE_NAME)


_safe(_delete_role, f"IAM role {ROLE_NAME}")

# 5. Delete CloudWatch log groups
print("\n[5/5] Deleting CloudWatch log groups ...")
if CW_LOG_GROUP:
    _safe(lambda: logs_client.delete_log_group(logGroupName=CW_LOG_GROUP), CW_LOG_GROUP)

# Also clean evaluation results log group
if _online_path.exists():
    _online_cfg = json.loads(_online_path.read_text())
    results_lg = _online_cfg.get("results_log_group", "")
    if results_lg:
        _safe(lambda: logs_client.delete_log_group(logGroupName=results_lg), results_lg)

if _failures:
    print("\n" + "=" * 60)
    print("Cleanup INCOMPLETE. Still present (or not confirmed deleted):")
    for item in _failures:
        print(f"  - {item}")
    print(
        "Local state files were kept: "
        + ", ".join(str(f) for f in [_config_path, _results_path, _online_path] if f.exists())
    )
    print("Fix the errors above, then re-run: python cleanup.py" + (f" --region {REGION}" if args.region else ""))
    print("=" * 60)
    sys.exit(1)

# Clean local files
print("\n  Removing local config files ...")
for f in [_config_path, _results_path, _online_path]:
    if f.exists():
        f.unlink()
        print(f"    Deleted {f.name}")

print("\n" + "=" * 60)
print("Cleanup complete.")
print("=" * 60)
