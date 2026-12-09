"""
Post-deploy script: Attaches IAM permissions for outbound credential retrieval,
KMS access for the token vault, and registers OAuth2 callback URLs for 3LO flows.

JWT inbound auth is now handled natively by the CLI via agentcore.json.

Run this once after 'agentcore deploy'.

It acts only on logical runtime MyAgent in project M2MAuthDemo (override with
--project/--runtime or AGENTCORE_PROJECT/AGENTCORE_RUNTIME) and exits before any
IAM write unless exactly one deployed runtime matches.

Usage:
    python configure_inbound_auth.py [--project M2MAuthDemo] [--runtime MyAgent]
"""

import argparse
import json
import os
import sys

import boto3
from agentcore_project import DEFAULT_PROJECT, DEFAULT_RUNTIME, RuntimeSelectionError, get_runtime_arn


def get_runtime_id(project_name: str, runtime_name: str) -> str:
    """Return the ID (last ARN segment) of the named deployed runtime, or exit before any IAM write."""
    try:
        return get_runtime_arn(project_name, runtime_name).rsplit("/", 1)[-1]
    except RuntimeSelectionError as e:
        print(f"ERROR: {e}\nNo IAM policies or callback URLs were changed.")
        sys.exit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=DEFAULT_PROJECT, help=f"CLI project name (default: {DEFAULT_PROJECT})")
    parser.add_argument("--runtime", default=DEFAULT_RUNTIME, help=f"logical runtime name (default: {DEFAULT_RUNTIME})")
    args = parser.parse_args(argv)

    try:
        with open("cognito_config.json") as f:
            config = json.load(f)
    except FileNotFoundError:
        print("ERROR: cognito_config.json not found. Run 'python setup_cognito.py' first.")
        sys.exit(1)

    runtime_id = get_runtime_id(args.project, args.runtime)
    print(f"Configuring post-deploy permissions on runtime: {runtime_id}")

    ctrl = boto3.client("bedrock-agentcore-control", region_name=config["region"])

    # Fetch current runtime config to extract role ARN
    current = ctrl.get_agent_runtime(agentRuntimeId=runtime_id)

    # Attach IAM policy for AgentCore Identity outbound credential retrieval
    region = config["region"]
    account = boto3.client("sts").get_caller_identity()["Account"]
    role_name = current["roleArn"].split("/")[-1]
    iam = boto3.client("iam")
    print(f"\nAttaching IAM policy to role: {role_name}")
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="AgentCoreIdentityOutbound",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": [
                            "bedrock-agentcore:GetResourceApiKey",
                            "bedrock-agentcore:GetResourceOauth2Token",
                        ],
                        "Resource": "*",
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["secretsmanager:GetSecretValue"],
                        "Resource": f"arn:aws:secretsmanager:{region}:{account}:secret:bedrock-agentcore*",
                    },
                ],
            }
        ),
    )
    print("IAM policy attached.")

    # Attach KMS policy so the runtime can use the token vault CMK for USER_FEDERATION flows
    tv = boto3.client("bedrock-agentcore-control", region_name=region).get_token_vault(tokenVaultId="default")
    kms_key_arn = tv.get("kmsConfiguration", {}).get("kmsKeyArn", "")
    if kms_key_arn:
        print(f"Attaching KMS policy for token vault key: {kms_key_arn}")
        iam.put_role_policy(
            RoleName=role_name,
            PolicyName="AgentCoreKMSAccess",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": [
                                "kms:Decrypt",
                                "kms:GenerateDataKey",
                                "kms:DescribeKey",
                            ],
                            "Resource": kms_key_arn,
                        }
                    ],
                }
            ),
        )
        print("KMS policy attached.")

    # Register allowed callback URLs in the workload identity
    # Required for USER_FEDERATION (3LO) flows
    callback_url = os.environ.get("CALLBACK_URL", "http://localhost:9090/oauth2/callback")
    print(f"\nRegistering callback URL in workload identity: {callback_url}")
    ctrl.update_workload_identity(
        name=runtime_id,
        allowedResourceOauth2ReturnUrls=[callback_url],
    )
    print("Callback URL registered.")
    print("\nWait ~30s for changes to propagate, then run: python invoke.py")


if __name__ == "__main__":
    main()
