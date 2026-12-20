"""
Deploy the Travel Agent with AgentCore Observability to AgentCore Runtime.

This agent demonstrates built-in CloudWatch GenAI Observability using the
AWS Distro for OpenTelemetry (ADOT). When deployed to AgentCore Runtime,
spans are automatically captured and sent to CloudWatch.

Steps:
1. Create an IAM execution role with AgentCore + CloudWatch permissions
2. Install arm64 dependencies with uv, zip with agent code, upload to S3
3. Create an AgentCore Runtime with codeConfiguration
4. Wait for READY, create endpoint, save config to runtime_config.json

Prerequisites:
    - uv installed (https://docs.astral.sh/uv/getting-started/installation/)
    - AWS CLI configured with credentials
    - CloudWatch Transaction Search enabled (see 05-infrastructure-as-code/01-enable-transaction-search/)

Usage:
    python deploy.py
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

import boto3
from boto3.session import Session

# ── Configuration ──────────────────────────────────────────────────────────────

AGENT_NAME = f"travel_obs_{int(time.time()) % 100000}"
PROTOCOL = "HTTP"
PYTHON_RUNTIME = "PYTHON_3_13"
ENTRY_POINT = "travel_agent.py"
AGENT_FILES = ["utils/travel_agent.py", "utils/provenance.py"]

# ── AWS Setup ──────────────────────────────────────────────────────────────────

session = Session()
REGION = session.region_name
ACCOUNT_ID = session.client("sts").get_caller_identity()["Account"]
S3_BUCKET = f"agentcore-code-{ACCOUNT_ID}-{REGION}"
S3_PREFIX = f"{AGENT_NAME}/code.zip"

print(f"Region:  {REGION}")
print(f"Account: {ACCOUNT_ID}")
print(f"Agent:   {AGENT_NAME}")


# ── Step 1: Create IAM Execution Role ─────────────────────────────────────────


def create_execution_role() -> str:
    iam = boto3.client("iam", region_name=REGION)
    role_name = f"agentcore-{AGENT_NAME}-role"

    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT_ID}},
            }
        ],
    }

    inline_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["logs:DescribeLogStreams", "logs:CreateLogGroup"],
                "Resource": [f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:/aws/bedrock-agentcore/runtimes/*"],
            },
            {
                "Effect": "Allow",
                "Action": ["logs:DescribeLogGroups"],
                "Resource": [f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:*"],
            },
            {
                "Effect": "Allow",
                "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                "Resource": [
                    f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"
                ],
            },
            {
                "Effect": "Allow",
                "Action": ["logs:PutLogEvents"],
                "Resource": [f"arn:aws:logs:{REGION}:{ACCOUNT_ID}:log-group:aws/spans:*"],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "xray:PutTraceSegments",
                    "xray:PutTelemetryRecords",
                    "xray:GetSamplingRules",
                    "xray:GetSamplingTargets",
                ],
                "Resource": ["*"],
            },
            {
                "Effect": "Allow",
                "Action": "cloudwatch:PutMetricData",
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
            },
            {
                "Sid": "BedrockModelInvocation",
                "Effect": "Allow",
                "Action": [
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                ],
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:{REGION}:{ACCOUNT_ID}:*",
                ],
            },
        ],
    }

    try:
        resp = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description=f"Execution role for {AGENT_NAME} (observability demo)",
        )
        role_arn = resp["Role"]["Arn"]
        print(f"\nCreated IAM role: {role_arn}")
    except iam.exceptions.EntityAlreadyExistsException:
        role_arn = f"arn:aws:iam::{ACCOUNT_ID}:role/{role_name}"
        print(f"\nIAM role exists: {role_arn}")

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"{AGENT_NAME}-policy",
        PolicyDocument=json.dumps(inline_policy),
    )
    print("  Waiting 10s for IAM propagation...")
    time.sleep(10)
    return role_arn


# ── Step 2: Build and Upload ───────────────────────────────────────────────────


def build_and_upload_package():
    s3 = boto3.client("s3", region_name=REGION)
    pkg_dir = "deployment_package"
    zip_file = "deployment_package.zip"

    try:
        if REGION == "us-east-1":
            s3.create_bucket(Bucket=S3_BUCKET)
        else:
            s3.create_bucket(
                Bucket=S3_BUCKET,
                CreateBucketConfiguration={"LocationConstraint": REGION},
            )
        print(f"\nCreated S3 bucket: {S3_BUCKET}")
    except (s3.exceptions.BucketAlreadyOwnedByYou, s3.exceptions.BucketAlreadyExists):
        print(f"\nS3 bucket exists: {S3_BUCKET}")

    if os.path.isdir(pkg_dir):
        shutil.rmtree(pkg_dir)
    if os.path.exists(zip_file):
        os.remove(zip_file)

    print("\n  Installing arm64 dependencies with uv...")
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python-platform",
            "aarch64-manylinux2014",
            "--python-version",
            "3.13",
            "--target",
            pkg_dir,
            "--only-binary",
            ":all:",
            "-r",
            "requirements.txt",
        ],
        check=True,
    )

    print("  Creating deployment zip...")
    subprocess.run(
        ["zip", "-r", f"../{zip_file}", "."],
        cwd=pkg_dir,
        check=True,
        capture_output=True,
    )
    for src_file in AGENT_FILES:
        subprocess.run(["zip", zip_file, "-j", src_file], check=True, capture_output=True)

    zip_size = os.path.getsize(zip_file) / (1024 * 1024)
    print(f"  Package: {zip_file} ({zip_size:.1f} MB)")

    print(f"  Uploading to s3://{S3_BUCKET}/{S3_PREFIX}...")
    s3.upload_file(zip_file, S3_BUCKET, S3_PREFIX)
    print("  Uploaded")

    shutil.rmtree(pkg_dir)
    os.remove(zip_file)


# ── Step 3: Create Runtime ─────────────────────────────────────────────────────


def create_runtime(role_arn: str, *, enable_public_mcp_search: bool = False) -> dict:
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)

    env_vars = {}
    if enable_public_mcp_search:
        env_vars["ENABLE_PUBLIC_MCP_SEARCH"] = "1"
        print("  Public MCP search opted in (queries leave AWS for the configured MCP server).")

    print(f"\n  Creating AgentCore Runtime '{AGENT_NAME}'...")
    create_kwargs = {
        "agentRuntimeName": AGENT_NAME,
        "agentRuntimeArtifact": {
            "codeConfiguration": {
                "code": {"s3": {"bucket": S3_BUCKET, "prefix": S3_PREFIX}},
                "runtime": PYTHON_RUNTIME,
                "entryPoint": [ENTRY_POINT],
            }
        },
        "roleArn": role_arn,
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": PROTOCOL},
        "description": "Travel agent with CloudWatch GenAI Observability",
    }
    if env_vars:
        create_kwargs["environmentVariables"] = env_vars
    response = control.create_agent_runtime(**create_kwargs)

    runtime_id = response["agentRuntimeId"]
    runtime_arn = response["agentRuntimeArn"]
    print(f"  Runtime created: {runtime_id}")

    print("  Waiting for runtime to be ready...")
    while True:
        status_resp = control.get_agent_runtime(agentRuntimeId=runtime_id)
        status = status_resp["status"]
        print(f"    Status: {status}")
        if status == "READY":
            break
        if status in ("CREATE_FAILED", "UPDATE_FAILED"):
            print(f"  Failed: {status_resp.get('failureReason', 'Unknown')}")
            sys.exit(1)
        time.sleep(15)

    return {"runtime_id": runtime_id, "runtime_arn": runtime_arn}


# ── Step 4: Create Endpoint ────────────────────────────────────────────────────


def create_endpoint(runtime_id: str) -> dict:
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)

    print("\n  Creating endpoint 'default'...")
    control.create_agent_runtime_endpoint(agentRuntimeId=runtime_id, name="default")

    print("  Waiting for endpoint to be ready...")
    while True:
        eps = control.list_agent_runtime_endpoints(agentRuntimeId=runtime_id)
        for ep in eps.get("runtimeEndpoints", []):
            if ep["name"] == "default":
                status = ep["status"]
                print(f"    Status: {status}")
                if status == "READY":
                    return ep
                if status in ("CREATE_FAILED", "UPDATE_FAILED"):
                    print("  Endpoint creation failed")
                    sys.exit(1)
        time.sleep(15)


# ── Main ───────────────────────────────────────────────────────────────────────


def parse_args():
    parser = argparse.ArgumentParser(description="Deploy the Strands observability travel agent.")
    parser.add_argument(
        "--enable-public-mcp-search",
        action="store_true",
        help="Opt in to Parallel's public MCP search endpoint (queries leave AWS when enabled).",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    print("=" * 60)
    print("Deploying Travel Agent with CloudWatch Observability")
    print("=" * 60)

    role_arn = create_execution_role()
    build_and_upload_package()
    runtime = create_runtime(role_arn, enable_public_mcp_search=args.enable_public_mcp_search)
    create_endpoint(runtime["runtime_id"])

    config = {
        "agent_name": AGENT_NAME,
        "runtime_id": runtime["runtime_id"],
        "runtime_arn": runtime["runtime_arn"],
        "region": REGION,
        "role_name": f"agentcore-{AGENT_NAME}-role",
        "s3_bucket": S3_BUCKET,
        "s3_prefix": S3_PREFIX,
    }
    with open("runtime_config.json", "w") as f:
        json.dump(config, f, indent=2)

    print("\n" + "=" * 60)
    print("Deployment complete!")
    print(f"  Runtime ARN: {runtime['runtime_arn']}")
    print("  Config:      runtime_config.json")
    print("\n  Next steps:")
    print("    python invoke.py")
    print("    Open CloudWatch > GenAI Observability > Bedrock AgentCore")
    print("=" * 60)


if __name__ == "__main__":
    main()
