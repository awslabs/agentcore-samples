"""
Deploy the Claude Agent SDK HR Assistant to AgentCore Runtime with the AgentCore CLI v1.

Creates (in ./<name>/, an AgentCore CLI project):
  - an AgentCore Runtime named HRAssistant (CodeZip, Python), deployed by `agentcore deploy`
    with OpenTelemetry instrumentation on (spans for evaluation)

Outputs:
  - agent_config.json (agent_id, agent_arn, cw_log_group, region)

Usage:
    python deploy.py [--region REGION] [--name PROJECT_NAME]

Prerequisites:
    - AWS credentials configured (aws configure)
    - AgentCore CLI 1.3.0 or a later 1.x release (npm install -g @aws/agentcore@^1.3.0)
    - uv (the CLI packages the Python dependencies with uv)
    - Bedrock model access enabled for: us.anthropic.claude-sonnet-4-5-20250929-v1:0
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).parent
_CONFIG_PATH = _SCRIPT_DIR / "agent_config.json"
_SHARED_DIR = _SCRIPT_DIR.parent / "shared"

RUNTIME_NAME = "HRAssistant"
FRAMEWORK = "claude-agent-sdk"
# Runtime dependencies (requirements.txt also lists the local evaluation tooling).
DEPENDENCIES = [
    # 0.1.8 is the first release whose wheels bundle the Claude Code CLI the SDK runs; the
    # Runtime has no separately installed `claude` binary.
    "claude-agent-sdk>=0.1.8",
    # claude-agent-sdk 0.1.8 fails to import with mcp 2.x; current releases accept mcp>=1.23,<3.
    "mcp<2",
    "openinference-instrumentation-claude-agent-sdk>=0.1.3",
    "bedrock-agentcore>=0.1.0",
    "boto3>=1.34.0",
    "aws-opentelemetry-distro~=0.21.0",
]
# The Claude Agent SDK reaches Claude through Amazon Bedrock.
ENVIRONMENT = {"CLAUDE_CODE_USE_BEDROCK": "1"}

parser = argparse.ArgumentParser(description="Deploy Claude Agent SDK HR Assistant to AgentCore")
parser.add_argument("--region", default="us-east-1", help="AWS region")
parser.add_argument(
    "--name",
    default="HRClaudeSdk",
    help="AgentCore CLI project name (a letter, then letters or digits; max 23)",
)
args = parser.parse_args()

REGION = args.region
PROJECT_NAME = args.name
if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,22}", PROJECT_NAME):
    sys.exit("ERROR: --name must start with a letter and contain only letters and digits (max 23)")
PROJECT_DIR = _SCRIPT_DIR / PROJECT_NAME
SPEC_PATH = PROJECT_DIR / "agentcore" / "agentcore.json"
CODE_DIR = PROJECT_DIR / "app" / RUNTIME_NAME


def agentcore(*cli_args: str, cwd: Path, capture: bool = False) -> str:
    """Run the AgentCore CLI with an argument list (no shell)."""
    if shutil.which("agentcore") is None:
        sys.exit("ERROR: agentcore not found. Run: npm install -g @aws/agentcore@^1.3.0")
    result = subprocess.run(
        ["agentcore", *cli_args],
        cwd=str(cwd),
        capture_output=capture,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        command = " ".join(arg for arg in cli_args[:2] if not arg.startswith("-"))
        detail = f":\n{result.stderr}" if capture else ""
        sys.exit(f"ERROR: agentcore {command} failed{detail}")
    return result.stdout if capture else ""


def write_pyproject() -> None:
    deps = "\n".join(f'    "{dep}",' for dep in DEPENDENCIES)
    (CODE_DIR / "pyproject.toml").write_text(
        f"""[project]
name = "hr-assistant-{FRAMEWORK}"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
{deps}
]

[tool.agentcore]
entrypoint = "main.py"
"""
    )


print("=" * 60)
print("Deploying Claude Agent SDK HR Assistant to AgentCore")
print("=" * 60)
print(f"  Region : {REGION}")
print(f"  Project: {PROJECT_DIR}")

# --- Step 1: Create the AgentCore CLI project and Runtime ---
print("\n[1/3] Preparing the AgentCore CLI project ...")
if not SPEC_PATH.exists():
    agentcore("create", "--name", PROJECT_NAME, "--skip-git", cwd=_SCRIPT_DIR)
spec = json.loads(SPEC_PATH.read_text())
# cleanup.py removes this sample's Runtime from the project, so only reuse a project that
# holds nothing but that Runtime; never adopt a project with other resources.
other = [
    f"{key}: {item.get('name', '?') if isinstance(item, dict) else item}"
    for key, items in spec.items()
    if isinstance(items, list)
    for item in items
    if not (key == "runtimes" and isinstance(item, dict) and item.get("name") == RUNTIME_NAME)
]
if other:
    sys.exit(
        f"ERROR: {PROJECT_DIR} is an AgentCore CLI project with resources this sample did not "
        f"create ({', '.join(other)}).\n"
        "Refusing to reuse it. Pass a different --name, or move that directory away."
    )
if not any(rt.get("name") == RUNTIME_NAME for rt in spec.get("runtimes", [])):
    add_runtime = ["add", "runtime", "--name", RUNTIME_NAME, "--language", "python"]
    if ENVIRONMENT:
        add_runtime += ["--environment-variables", json.dumps(ENVIRONMENT)]
    agentcore(*add_runtime, cwd=PROJECT_DIR)

# Copy the agent code; it imports shared.mock_data from its own directory.
CODE_DIR.mkdir(parents=True, exist_ok=True)
shutil.copyfile(_SCRIPT_DIR / "agent.py", CODE_DIR / "main.py")
shutil.copytree(_SHARED_DIR, CODE_DIR / "shared", dirs_exist_ok=True)
write_pyproject()

# --- Step 2: Deploy ---
print("\n[2/3] Deploying with `agentcore deploy` ...")
agentcore("deploy", "--region", REGION, cwd=PROJECT_DIR)
print("  Deploy successful.")

# --- Step 3: Read the deployed Runtime ---
print("\n[3/3] Retrieving runtime details ...")
status = json.loads(agentcore("status", "--json", "--region", REGION, cwd=PROJECT_DIR, capture=True))
AGENT_ARN = next(
    (
        r["arn"]
        for r in status["resources"]
        if r["resourceType"] == "runtime" and r["name"] == RUNTIME_NAME and "arn" in r
    ),
    None,
)
if not AGENT_ARN:
    sys.exit(f"ERROR: Runtime '{RUNTIME_NAME}' not found in `agentcore status` after deploy.")
AGENT_ID = AGENT_ARN.rsplit("/", 1)[-1]
print(f"  Agent ID : {AGENT_ID}")
print(f"  Agent ARN: {AGENT_ARN}")

CW_LOG_GROUP = f"/aws/bedrock-agentcore/runtimes/{AGENT_ID}-DEFAULT"

# --- Save config ---
config = {
    "agent_id": AGENT_ID,
    "agent_arn": AGENT_ARN,
    "agent_name": RUNTIME_NAME,
    "project_dir": PROJECT_NAME,
    "cw_log_group": CW_LOG_GROUP,
    "region": REGION,
    "framework": FRAMEWORK,
}

_CONFIG_PATH.write_text(json.dumps(config, indent=2))
print(f"\n  Config saved: {_CONFIG_PATH}")

print("\n" + "=" * 60)
print("Deployment complete!")
print("=" * 60)
print(f"  Next: python evaluate.py --region {REGION}")
