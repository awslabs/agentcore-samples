"""Create or update the Claude Code Runtime: V2, PUBLIC network mode, S3 Files, warmup hook.

Run setup.sh first, then:
    python deploy.py

The first run creates the IAM execution role and the Runtime. Later runs (for example
after setup.sh pushed a new image) update the same Runtime. An update replaces the
whole configuration, so every field below is sent every time.
"""

from __future__ import annotations

import json
import sys
import time

import botocore
from common import REGION, cfg, control, load_runtime, save_runtime, session

MOUNT_PATH = "/mnt/s3files"
WARMUP_HOOK = {"build": {"warmup": {"action": {"httpPost": {"path": "/warmup", "port": 8080}}}}}
READY_TIMEOUT_S = 1200
MIN_BOTOCORE = (1, 44, 15)

ECR_URI = cfg("AGENTCORE_ECR_URI")
ECR_REPO = cfg("AGENTCORE_ECR_REPO", "agentcore-claude-code-public")
AGENT_NAME = cfg("AGENTCORE_AGENT_NAME")
AP_ARN = cfg("AGENTCORE_S3FILES_AP_ARN")
MODEL = cfg("AGENTCORE_CLAUDE_MODEL", "global.anthropic.claude-sonnet-5-5")


def check_sdk() -> None:
    """This sample needs boto3/botocore 1.44.15 or newer."""
    version = tuple(int(part) for part in botocore.__version__.split(".")[:3])
    if version < MIN_BOTOCORE:
        sys.exit(f"Error: botocore {botocore.__version__} is too old. Run: pip install --upgrade 'boto3>=1.44.15'")


check_sdk()
if not (ECR_URI and AGENT_NAME and AP_ARN):
    sys.exit("Error: image, agent name or access point missing. Run setup.sh first.")

ACCOUNT_ID = session().client("sts").get_caller_identity()["Account"]
FS_ARN = AP_ARN.rsplit("/access-point/", 1)[0]
ROLE_NAME = f"agentcore-{AGENT_NAME}-role"


# ── IAM execution role ───────────────────────────────────────────────────────


def trust_policy() -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": ACCOUNT_ID},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT_ID}:*"},
                },
            }
        ],
    }


def permissions_policy() -> dict:
    log_group = f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:/aws/bedrock-agentcore/runtimes/*"
    return {
        "Version": "2012-10-17",
        "Statement": [
            # PUBLIC mount: no mount-target actions. The Runtime opens a mount session
            # on the regional public endpoint and mounts over TLS.
            {
                "Sid": "S3FilesDescribeAccessPoint",
                "Effect": "Allow",
                "Action": ["s3files:GetAccessPoint"],
                "Resource": AP_ARN,
            },
            {
                "Sid": "S3FilesCreateMountSession",
                "Effect": "Allow",
                "Action": ["s3files:CreateMountSession"],
                "Resource": FS_ARN,
            },
            {
                # Mount and write only through the configured access point, which
                # enforces its POSIX user and root directory.
                "Sid": "S3FilesMountThroughAccessPoint",
                "Effect": "Allow",
                "Action": [
                    "s3files:ClientMount",
                    "s3files:ClientWrite",
                    "s3files-endpoint:ClientMount",
                    "s3files-endpoint:ClientWrite",
                ],
                "Resource": FS_ARN,
                "Condition": {"ArnEquals": {"s3files:AccessPointArn": AP_ARN}},
            },
            {
                "Sid": "BedrockModelInvocation",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                # Claude models only, directly or through cross-Region inference profiles.
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/anthropic.*",
                    f"arn:aws:bedrock:*:{ACCOUNT_ID}:inference-profile/*anthropic.*",
                ],
            },
            {
                "Sid": "ECRToken",
                "Effect": "Allow",
                "Action": ["ecr:GetAuthorizationToken"],
                "Resource": "*",
            },
            {
                "Sid": "ECRImage",
                "Effect": "Allow",
                "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
                "Resource": f"arn:aws:ecr:{REGION}:{ACCOUNT_ID}:repository/{ECR_REPO}",
            },
            {
                "Sid": "Logs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:DescribeLogStreams",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": [log_group, f"{log_group}:log-stream:*"],
            },
            {
                "Sid": "LogGroups",
                "Effect": "Allow",
                "Action": ["logs:DescribeLogGroups"],
                "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:*",
            },
        ],
    }


def ensure_role() -> str:
    iam = session().client("iam")
    try:
        role_arn = iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy()),
            Description=f"Execution role for {AGENT_NAME}",
        )["Role"]["Arn"]
        print(f"Created IAM role: {role_arn}")
        created = True
    except iam.exceptions.EntityAlreadyExistsException:
        role_arn = f"arn:aws:iam::{ACCOUNT_ID}:role/{ROLE_NAME}"
        print(f"IAM role exists: {role_arn}")
        iam.update_assume_role_policy(RoleName=ROLE_NAME, PolicyDocument=json.dumps(trust_policy()))
        created = False

    iam.put_role_policy(
        RoleName=ROLE_NAME, PolicyName=f"{AGENT_NAME}-policy", PolicyDocument=json.dumps(permissions_policy())
    )
    print("Waiting for IAM propagation...")
    time.sleep(15 if created else 10)
    return role_arn


# ── Runtime ──────────────────────────────────────────────────────────────────


def runtime_config(role_arn: str) -> dict:
    return {
        "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": ECR_URI}},
        "roleArn": role_arn,
        "platformVersion": "V2",
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "filesystemConfigurations": [
            {"s3FilesAccessPoint": {"accessPointArn": AP_ARN, "mountPath": MOUNT_PATH}},
        ],
        "hooksConfiguration": WARMUP_HOOK,
        "environmentVariables": {"WARMUP_MODE": "pin", "CLAUDE_MODEL": MODEL},
        "description": "Claude Code with shared skills on S3 Files (PUBLIC network mode)",
    }


def wait_ready(ctl, runtime_id: str) -> dict:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        rt = ctl.get_agent_runtime(agentRuntimeId=runtime_id)
        print(f"  Status: {rt['status']}")
        if rt["status"] == "READY":
            return rt
        if rt["status"].endswith("FAILED"):
            sys.exit(f"Failed: {rt.get('failureReason', 'unknown reason')}")
        time.sleep(15)
    sys.exit(f"Timed out after {READY_TIMEOUT_S}s waiting for READY")


def main() -> None:
    print("=" * 60)
    print(f"Agent:     {AGENT_NAME}  ({REGION})")
    print(f"Image:     {ECR_URI}")
    print(f"S3 Files:  {AP_ARN}")
    print(f"Mount:     {MOUNT_PATH}   network: PUBLIC   platform: V2   warmup: pin")
    print("=" * 60)

    role_arn = ensure_role()
    ctl = control()
    params = runtime_config(role_arn)
    existing = load_runtime(required=False)

    if existing.get("runtime_id"):
        runtime_id = existing["runtime_id"]
        print(f"\nUpdating Runtime {runtime_id}...")
        resp = ctl.update_agent_runtime(agentRuntimeId=runtime_id, **params)
    else:
        print(f"\nCreating Runtime {AGENT_NAME}...")
        resp = ctl.create_agent_runtime(agentRuntimeName=AGENT_NAME, **params)
        runtime_id = resp["agentRuntimeId"]

    rt = wait_ready(ctl, runtime_id)
    save_runtime(
        {
            "agent_name": AGENT_NAME,
            "runtime_id": runtime_id,
            "runtime_arn": resp["agentRuntimeArn"],
            "role_name": ROLE_NAME,
            "region": REGION,
            "ecr_uri": ECR_URI,
            "platform_version": rt.get("platformVersion"),
            "s3files_access_point_arn": AP_ARN,
            "s3files_mount_path": MOUNT_PATH,
        }
    )

    print("\nReady. Saved runtime_config.json")
    print('  Next: python invoke.py "what skills do you have?"')


if __name__ == "__main__":
    main()
