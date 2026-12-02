"""
Grant the deployed agent's execution role the IAM permissions it needs for OBO.

The AgentCore CLI auto-creates an IAM execution role when you run `agentcore deploy`.
That role gets the baseline permissions for Runtime, but NOT the permissions needed
to call AgentCore Identity APIs or read the credential-provider secret. This script
adds them as an inline policy on the auto-created role.

Permissions added:
  - bedrock-agentcore:GetWorkloadAccessToken{,ForJWT,ForUserId}
    on the workload identity directory + the specific workload for this agent.
  - bedrock-agentcore:GetResourceOauth2Token
    on the token vault and credential providers.
  - secretsmanager:GetSecretValue
    on the AgentCore Identity-managed OAuth2 credential secrets.

Idempotent. Run whenever the agent is (re)deployed. The script discovers the
role with the AgentCore CLI: `agentcore status --json` gives the runtime ARN, and
`agentcore runtime get --id <runtime-id> --json` gives its `roleArn`.

Run from inside the CLI project folder (e.g., real-world/<AGENT_RUNTIME_NAME>/):
    python ../deploy/03_grant_agent_iam_permissions.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import boto3
from dotenv import load_dotenv

INLINE_POLICY_NAME = "AgentCoreObo"


def must_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(f"ERROR: {name} is not set.", file=sys.stderr)
        sys.exit(1)
    return value


def _agentcore_json(project_dir: Path, *args: str) -> dict:
    """Run `agentcore <args> --json` inside the CLI project and parse its output."""
    cmd = ["agentcore", *args, "--json"]
    try:
        result = subprocess.run(cmd, cwd=project_dir, capture_output=True, text=True, check=False, timeout=120)
    except FileNotFoundError:
        print("ERROR: `agentcore` CLI not found on PATH (README step 3).", file=sys.stderr)
        sys.exit(1)
    except subprocess.TimeoutExpired:
        print(f"ERROR: `{' '.join(cmd)}` timed out after 120s.", file=sys.stderr)
        sys.exit(1)
    if result.returncode != 0:
        print(f"ERROR: `{' '.join(cmd)}` failed:\n{result.stderr or result.stdout}", file=sys.stderr)
        sys.exit(1)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"ERROR: `{' '.join(cmd)}` did not print JSON:\n{result.stdout}", file=sys.stderr)
        sys.exit(1)


def _find_agent_execution_role(project_dir: Path, agent_runtime_name: str, region: str) -> str:
    """Find the ARN of the IAM execution role the CLI created for the agent.

    `agentcore status --json` lists the project's deployed resources; the
    runtime's ARN ends in `runtime/<runtime-id>`. `agentcore runtime get`
    returns that runtime's `roleArn`.
    """
    if not (project_dir / "agentcore" / "agentcore.json").exists():
        print(
            f"ERROR: {project_dir}/agentcore/agentcore.json does not exist. "
            f"Create and deploy the project first (README steps 5-9).",
            file=sys.stderr,
        )
        sys.exit(1)

    status = _agentcore_json(project_dir, "status")
    runtimes = [r for r in status.get("resources", []) if r.get("resourceType") == "runtime" and r.get("arn")]
    runtime = next((r for r in runtimes if r.get("name") == agent_runtime_name), None)
    if runtime is None:
        print(
            f"ERROR: `agentcore status` shows no deployed runtime named '{agent_runtime_name}'.\n"
            f"Has the agent been deployed? Run `agentcore deploy` first (README step 9).",
            file=sys.stderr,
        )
        sys.exit(1)

    runtime_id = runtime["arn"].rsplit("/", 1)[-1]
    details = _agentcore_json(
        project_dir, "runtime", "get", "--id", runtime_id, "--region", status.get("region") or region
    )
    role_arn = details.get("roleArn")
    if not role_arn:
        print(f"ERROR: `agentcore runtime get --id {runtime_id}` returned no roleArn.", file=sys.stderr)
        sys.exit(1)
    return role_arn


def _build_policy(region: str, account_id: str, workload_name: str) -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AllowWorkloadAccessTokens",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:GetWorkloadAccessToken",
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
                ],
                "Resource": [
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:workload-identity-directory/default/workload-identity/{workload_name}",
                ],
            },
            {
                "Sid": "AllowResourceOauth2Token",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetResourceOauth2Token"],
                "Resource": [
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:workload-identity-directory/default/workload-identity/{workload_name}",
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:token-vault/default",
                    f"arn:aws:bedrock-agentcore:{region}:{account_id}:token-vault/default/oauth2credentialprovider/*",
                ],
            },
            {
                "Sid": "AllowAgentCoreSecrets",
                "Effect": "Allow",
                "Action": ["secretsmanager:GetSecretValue"],
                "Resource": f"arn:aws:secretsmanager:{region}:{account_id}:secret:bedrock-agentcore-identity!default/oauth2/*",
            },
        ],
    }


def main() -> None:
    example_root = Path(__file__).resolve().parent.parent
    load_dotenv(example_root / ".env", override=True)

    region = os.environ.get("AWS_REGION", "us-west-2")
    workload_name = must_env("WORKLOAD_NAME")
    agent_runtime_name = must_env("AGENT_RUNTIME_NAME")

    sts = boto3.client("sts", region_name=region)
    iam = boto3.client("iam", region_name=region)

    account_id = sts.get_caller_identity()["Account"]
    print(f"Account:  {account_id}")
    print(f"Region:   {region}")
    print(f"Workload: {workload_name}")

    role_arn = _find_agent_execution_role(example_root / agent_runtime_name, agent_runtime_name, region)
    role_account = role_arn.split(":")[4] if role_arn.count(":") >= 5 else ""
    if role_account != account_id:
        print(
            f"ERROR: the runtime's execution role {role_arn} is not in the account of your current "
            f"AWS credentials ({account_id}).\n"
            f"Use the credentials you deployed with (`agentcore deploy`), or check agentcore/aws-targets.json.",
            file=sys.stderr,
        )
        sys.exit(1)
    role_name = role_arn.rsplit("/", 1)[-1]
    print(f"Role:     {role_name}")
    print()

    policy = _build_policy(region, account_id, workload_name)

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=INLINE_POLICY_NAME,
        PolicyDocument=json.dumps(policy),
    )
    print(f"✓ Attached inline policy '{INLINE_POLICY_NAME}' to role '{role_name}'.")
    print()
    print("Permissions now granted:")
    for stmt in policy["Statement"]:
        print(
            f"  - {stmt['Sid']}: {', '.join(stmt['Action'] if isinstance(stmt['Action'], list) else [stmt['Action']])}"
        )
    print()
    print("IAM changes take effect within seconds. Retry the frontend flow.")


if __name__ == "__main__":
    main()
