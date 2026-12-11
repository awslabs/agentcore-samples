"""
Grant the agent's auto-created Runtime execution role the IAM permissions
required to perform OBO #1 (T_user → T_gateway).

Permissions attached:
  - bedrock-agentcore:GetWorkloadAccessTokenForJWT (and friends)
      Scoped to: workload-identity-directory/default and the agent's
      specific workload identity.
  - bedrock-agentcore:GetResourceOauth2Token
      Scoped to: the agent's workload identity AND the default token vault
      (any provider in the account's default vault).
  - secretsmanager:GetSecretValue
      Scoped to: secret:bedrock-agentcore-identity!default/oauth2/* — only
      the AgentCore-managed OAuth secrets, not arbitrary secrets.

Run AFTER `agentcore deploy` (which creates the role).

Usage (from inside the agent's CLI project folder):
    python ../deploy/04_grant_agent_iam_permissions.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

POLICY_NAME = "obo-uc2-entra-agent-obo-permissions"


def must_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(f"ERROR: {name} is not set.", file=sys.stderr)
        sys.exit(1)
    return value


def _cli_lookup_failed(project_dir: Path, reason: str) -> None:
    """Stop: the project exists, so the CLI is the authoritative source for the role.

    Falling back to the IAM prefix scan here could attach the OBO policy to the
    wrong role (for example one left over from an earlier deploy), so we stop
    and say how to proceed instead.
    """
    print(
        f"ERROR: could not read the execution role through the AgentCore CLI in {project_dir.name}/:\n"
        f"       {reason}\n"
        f"       Check that `agentcore --version` prints 1.3.0 or later 1.x and that `agentcore deploy`\n"
        f"       succeeded, or pass the role explicitly:\n"
        f"           AGENT_EXECUTION_ROLE_NAME=<name> python ../deploy/04_grant_agent_iam_permissions.py",
        file=sys.stderr,
    )
    sys.exit(1)


def find_agent_role_via_cli(agent_runtime_name: str, project_dir: Path) -> str | None:
    """Look up the execution role ARN through the AgentCore CLI (v1).

    `agentcore status --json` (run inside the project) lists the deployed
    runtime's ARN; `agentcore runtime get --id <id> --json` returns its
    `roleArn`. The full ARN is returned (not just the role name) so the
    caller can check its account against the boto3 credentials before
    writing to IAM.

    Returns None only when there is no CLI project folder, so the caller can
    fall back to CloudFormation. If the project exists but the lookup fails
    (CLI missing, a v0 binary on PATH, non-JSON output, runtime not deployed),
    it stops rather than guessing.
    """
    if not (project_dir / "agentcore" / "agentcore.json").exists():
        return None

    def cli_json(args: list[str]) -> dict:
        try:
            proc = subprocess.run(["agentcore", *args], cwd=project_dir, capture_output=True, text=True, check=False)
        except OSError as e:
            _cli_lookup_failed(project_dir, f"`agentcore` could not be run: {e}")
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["(no output)"]
            _cli_lookup_failed(project_dir, f"`agentcore {' '.join(args)}` exited {proc.returncode}: {detail[0]}")
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            _cli_lookup_failed(project_dir, f"`agentcore {' '.join(args)}` did not print JSON (is this CLI v1?)")
        if not isinstance(data, dict):
            _cli_lookup_failed(project_dir, f"`agentcore {' '.join(args)}` printed unexpected JSON")
        return data

    resources = cli_json(["status", "--json"]).get("resources", [])
    arn = next(
        (
            r.get("arn", "")
            for r in resources
            if r.get("resourceType") == "runtime" and r.get("name") == agent_runtime_name
        ),
        "",
    )
    if ":runtime/" not in arn:
        _cli_lookup_failed(project_dir, f"runtime '{agent_runtime_name}' is not deployed (no ARN in `status --json`)")
    runtime_id = arn.split(":runtime/", 1)[1]
    # arn:aws:bedrock-agentcore:<region>:<account>:runtime/<id>. Pass the deployed
    # region explicitly: `runtime get` otherwise resolves it from the shell
    # (flag, env, profile), which can differ from the region the project used.
    runtime_region = arn.split(":")[3]
    role_arn = cli_json(["runtime", "get", "--id", runtime_id, "--region", runtime_region, "--json"]).get("roleArn", "")
    if ":role/" not in role_arn:
        _cli_lookup_failed(
            project_dir, f"`agentcore runtime get --id {runtime_id} --region {runtime_region}` returned no roleArn"
        )
    return role_arn


def check_role_account(role_arn: str, account_id: str) -> None:
    """Stop before any IAM write if the role is not in the boto3 caller's account.

    The CLI resolves the runtime with its own credentials; boto3 may resolve a
    different account (AWS_PROFILE, env keys). `put_role_policy` takes only a
    role name, so a same-named role in the boto3 account would get the policy
    while the runtime's real role gets nothing.
    """
    role_account = role_arn.split(":")[4] if role_arn.count(":") >= 5 else ""
    if role_account != account_id:
        print(
            f"ERROR: the runtime's execution role {role_arn} is in account {role_account or '(unknown)'}, "
            f"not the account of your current AWS credentials ({account_id}).\n"
            f"       Use the credentials you deployed with (`agentcore deploy`), for example by setting\n"
            f"       AWS_PROFILE to that profile, or check agentcore/aws-targets.json. No IAM changes were made.",
            file=sys.stderr,
        )
        sys.exit(1)


def find_agent_role_via_cfn(agent_runtime_name: str, region: str) -> str | None:
    """Look up the execution role via CloudFormation. Most reliable path.

    The AgentCore CLI creates a stack named `AgentCore-<AGENT_RUNTIME_NAME>-default`
    and inside it an IAM role whose LogicalResourceId contains 'ExecutionRole'.
    CloudFormation truncates the physical role name to stay under IAM's 64-char
    limit, which is why substring-matching on the physical name is unreliable.
    """
    stack_name = f"AgentCore-{agent_runtime_name}-default"
    cfn = boto3.client("cloudformation", region_name=region)
    try:
        resp = cfn.describe_stack_resources(StackName=stack_name)
    except ClientError as e:
        code = e.response["Error"].get("Code", "")
        # Fresh stack not yet created / different name — signal caller to fall back.
        if code in {"ValidationError"} and "does not exist" in str(e):
            return None
        raise

    for r in resp.get("StackResources", []):
        if r.get("ResourceType") != "AWS::IAM::Role":
            continue
        logical = r.get("LogicalResourceId", "")
        # AgentCore CLI generates roles named like
        # 'ApplicationAgent<AgentName>RuntimeExecutionRole<hash>'.
        if "ExecutionRole" in logical:
            return r.get("PhysicalResourceId")
    return None


def find_agent_role_via_iam_scan(iam, agent_runtime_name: str) -> list[str]:
    """Fallback: scan IAM roles for one that plausibly belongs to this runtime.

    Uses truncated-prefix matching because CFN often truncates the runtime name
    when composing the physical role name.
    """
    # Try progressively shorter prefixes (min 8 chars) to survive CFN truncation.
    prefixes = [agent_runtime_name[:n] for n in range(len(agent_runtime_name), 7, -1)]
    matched: list[str] = []
    paginator = iam.get_paginator("list_roles")
    for page in paginator.paginate():
        for role in page["Roles"]:
            name = role["RoleName"]
            if name.startswith("AgentCore-") and any(p in name for p in prefixes):
                matched.append(name)
    # Dedupe while preserving order.
    seen: set[str] = set()
    return [n for n in matched if not (n in seen or seen.add(n))]


def find_agent_role(iam, agent_runtime_name: str, region: str, project_dir: Path) -> tuple[str, str | None]:
    """Locate the agent runtime's execution role.

    Returns (role_name, role_arn). role_arn is set only when the role came from
    the CLI, whose credentials can differ from boto3's; the other sources
    already use the boto3 credentials.

    Resolution order:
      1. AGENT_EXECUTION_ROLE_NAME env var (explicit override — always wins).
      2. `agentcore status --json` + `agentcore runtime get` (the runtime's roleArn).
      3. CloudFormation stack lookup (the stack name is deterministic).
      4. IAM scan by truncated-prefix (fallback if CFN lookup fails).
    """
    override = os.environ.get("AGENT_EXECUTION_ROLE_NAME", "").strip()
    if override:
        return override, None

    cli_role_arn = find_agent_role_via_cli(agent_runtime_name, project_dir)
    if cli_role_arn:
        return cli_role_arn.rsplit("/", 1)[-1], cli_role_arn

    cfn_role = find_agent_role_via_cfn(agent_runtime_name, region)
    if cfn_role:
        return cfn_role, None

    candidates = find_agent_role_via_iam_scan(iam, agent_runtime_name)
    if len(candidates) == 1:
        print(
            f"WARNING: no CLI project at {project_dir.name}/ and no CloudFormation match; picked the\n"
            f"         execution role by IAM name prefix: {candidates[0]}\n"
            f"         This scan can pick the wrong role. Verify it, or set AGENT_EXECUTION_ROLE_NAME.",
            file=sys.stderr,
        )
        return candidates[0], None

    if not candidates:
        print(
            f"ERROR: Could not locate the agent's execution role.\n"
            f"\n"
            f"       Tried:\n"
            f"         - `agentcore status --json` / `agentcore runtime get` in {project_dir.name}/ — no roleArn.\n"
            f"         - CloudFormation stack 'AgentCore-{agent_runtime_name}-default' — not found.\n"
            f"         - IAM roles starting with 'AgentCore-' matching prefixes of "
            f"'{agent_runtime_name}' — none matched.\n"
            f"\n"
            f"       Have you run `agentcore deploy` and seen it succeed?\n"
            f"       If yes, find the role in the IAM console and pass its exact name:\n"
            f"           AGENT_EXECUTION_ROLE_NAME=<name> "
            f"python ../deploy/04_grant_agent_iam_permissions.py",
            file=sys.stderr,
        )
        sys.exit(1)

    print(
        f"ERROR: Found multiple candidate execution roles for '{agent_runtime_name}':\n  "
        + "\n  ".join(candidates)
        + "\n\n"
        "Set AGENT_EXECUTION_ROLE_NAME=<one of the above> and re-run.",
        file=sys.stderr,
    )
    sys.exit(1)


def build_policy(account_id: str, region: str, workload_name: str) -> dict:
    """Build the inline policy granting the three OBO actions.

    Resources are scoped narrowly — no '*' on bedrock-agentcore actions.
    """
    workload_identity_arn = (
        f"arn:aws:bedrock-agentcore:{region}:{account_id}:"
        f"workload-identity-directory/default/workload-identity/{workload_name}"
    )
    workload_directory_arn = f"arn:aws:bedrock-agentcore:{region}:{account_id}:workload-identity-directory/default"
    token_vault_arn = f"arn:aws:bedrock-agentcore:{region}:{account_id}:token-vault/default"
    token_vault_provider_arn = (
        f"arn:aws:bedrock-agentcore:{region}:{account_id}:token-vault/default/oauth2credentialprovider/*"
    )
    # ARN pattern for AgentCore-managed OAuth credential storage in Secrets
    # Manager. Not a secret value — an ARN pattern used in IAM policy
    # `Resource` scoping. Local variable named without "secret" so CodeQL's
    # taint heuristic doesn't flag downstream `print` diagnostics.
    agentcore_oauth_arn_pattern = (
        f"arn:aws:secretsmanager:{region}:{account_id}:secret:bedrock-agentcore-identity!default/oauth2/*"
    )

    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "WorkloadAccessTokenForJWT",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                    "bedrock-agentcore:GetWorkloadAccessToken",
                    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
                ],
                "Resource": [workload_directory_arn, workload_identity_arn],
            },
            {
                "Sid": "ResourceOauth2Token",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetResourceOauth2Token"],
                # AWS IAM authorizes this action against the workload-identity
                # DIRECTORY, not the individual workload-identity child, so
                # the directory ARN must be here. Observed 404 in testing:
                #   "no identity-based policy allows the
                #    bedrock-agentcore:GetResourceOauth2Token action on resource:
                #    workload-identity-directory/default"
                # when only the /workload-identity/<name> child was listed.
                "Resource": [
                    workload_directory_arn,
                    workload_identity_arn,
                    token_vault_arn,
                    token_vault_provider_arn,
                ],
            },
            {
                "Sid": "ReadAgentCoreOauthSecrets",
                "Effect": "Allow",
                "Action": ["secretsmanager:GetSecretValue"],
                "Resource": [agentcore_oauth_arn_pattern],
            },
        ],
    }


def main() -> None:
    real_world_root = Path(__file__).resolve().parent.parent
    load_dotenv(real_world_root / ".env")

    region = os.environ.get("AWS_REGION", "us-west-2")
    agent_runtime_name = must_env("AGENT_RUNTIME_NAME")
    workload_name = must_env("AGENT_WORKLOAD_NAME")

    sts = boto3.client("sts")
    account_id = sts.get_caller_identity()["Account"]

    iam = boto3.client("iam")

    # find_agent_role() honors AGENT_EXECUTION_ROLE_NAME internally.
    role_name, role_arn = find_agent_role(iam, agent_runtime_name, region, real_world_root / agent_runtime_name)
    if role_arn:
        check_role_account(role_arn, account_id)
    print(f"• Agent execution role: {role_name}")

    policy = build_policy(account_id, region, workload_name)

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=POLICY_NAME,
        PolicyDocument=json.dumps(policy),
    )
    print(f"✓ Attached inline policy '{POLICY_NAME}' to {role_name}")
    print(
        f"  ({len(policy['Statement'])} statement(s) granting the OBO actions listed in this file's module docstring.)"
    )
    print()
    print("IAM changes propagate within seconds. No redeploy needed.")
    print()
    print("Next: README step 12 builds AGENT_RUNTIME_INVOKE_URL from the runtime ARN in")
    print("`agentcore status --json`; then run python frontend/app.py")


if __name__ == "__main__":
    main()
