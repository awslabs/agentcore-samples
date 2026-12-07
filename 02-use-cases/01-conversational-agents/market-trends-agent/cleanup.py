#!/usr/bin/env python3
"""Remove the Market Trends runtime recorded by deploy.py and its code package."""

import argparse
import json
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).resolve().parent
POLICY_NAME = "MarketTrendsAgentComprehensivePolicy"


def read_runtime(control, runtime_id):
    try:
        return control.get_agent_runtime(agentRuntimeId=runtime_id)
    except control.exceptions.ResourceNotFoundException:
        return None


def code_package(session, runtime, account, region):
    """Only the specific CodeZip object written by deploy.py belongs to this runtime."""
    location = runtime.get("agentRuntimeArtifact", {}).get("codeConfiguration", {}).get("code", {}).get("s3", {})
    bucket = f"agentcore-market-trends-{account}-{region}"
    key = f"{runtime['agentRuntimeName']}/market_trends_agent.zip"
    if (location.get("bucket"), location.get("prefix")) != (bucket, key):
        return None
    target = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": account}
    if location.get("versionId"):
        target["VersionId"] = location["versionId"]
    try:
        metadata = session.client("s3").head_object(**target)
    except ClientError as exc:
        if exc.response["Error"]["Code"] in {"404", "NoSuchKey", "NoSuchVersion", "NoSuchBucket"}:
            return None
        raise
    if metadata.get("VersionId"):
        target["VersionId"] = metadata["VersionId"]
    return {**target, "IfMatch": metadata["ETag"]}


def execution_role_id(iam, role_arn):
    try:
        role = iam.get_role(RoleName=role_arn.rsplit("/", 1)[1])["Role"]
    except iam.exceptions.NoSuchEntityException:
        return None
    if role["Arn"] != role_arn:
        raise ValueError(f"Execution role differs from {role_arn}.")
    return role["RoleId"]


def delete_runtime(control, runtime_id):
    runtime = read_runtime(control, runtime_id)
    if runtime is None:
        return
    if runtime["status"] != "DELETING":
        try:
            control.delete_agent_runtime(agentRuntimeId=runtime_id)
        except control.exceptions.ResourceNotFoundException:
            return
    for _ in range(60):
        runtime = read_runtime(control, runtime_id)
        if runtime is None:
            return
        if runtime["status"] == "DELETE_FAILED":
            raise RuntimeError(f"Runtime deletion failed: {runtime.get('failureReason', runtime_id)}")
        time.sleep(5)
    raise TimeoutError("Runtime is still deleting. Run cleanup again to finish.")


def delete_role(iam, role_arn, role_id):
    name = role_arn.rsplit("/", 1)[1]
    current_id = execution_role_id(iam, role_arn)
    if current_id is None:
        return
    if current_id != role_id:
        print(f"Preserved replacement role at {role_arn}.")
        return
    inline = iam.list_role_policies(RoleName=name)
    if (
        inline["IsTruncated"]
        or set(inline["PolicyNames"]) - {POLICY_NAME}
        or iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"]
        or iam.list_instance_profiles_for_role(RoleName=name)["InstanceProfiles"]
    ):
        print(f"Preserved role {role_arn} and its policies because it has additional attachments.")
        return
    try:
        iam.delete_role_policy(RoleName=name, PolicyName=POLICY_NAME)
    except iam.exceptions.NoSuchEntityException:
        pass
    iam.delete_role(RoleName=name)


def cleanup(session, root, *, dry_run, remove_role):
    arn_file = root / ".agent_arn"
    pending = root / ".market-trends-cleanup.json"
    if not arn_file.exists() and not pending.exists():
        print("No recorded Market Trends runtime in this checkout.")
        return

    plan = json.loads(pending.read_text()) if pending.exists() else None
    arn = arn_file.read_text().strip() if arn_file.exists() else plan["arn"]
    if plan and plan["arn"] != arn:
        raise ValueError("The saved cleanup and .agent_arn refer to different deployments.")
    prefix, partition, service, region, account, resource = arn.split(":", 5)
    if (prefix, service) != ("arn", "bedrock-agentcore") or not resource.startswith("runtime/"):
        raise ValueError(f"Expected an AgentCore runtime ARN in {arn_file}.")
    if region != session.region_name or account != session.client("sts").get_caller_identity()["Account"]:
        raise ValueError(f"Select the AWS account {account} and Region {region} recorded in {arn}.")
    runtime_id = resource.removeprefix("runtime/")
    control = session.client("bedrock-agentcore-control")

    if plan is None:
        runtime = read_runtime(control, runtime_id)
        plan = {"arn": arn, "package": None, "role_arn": None, "role_id": None}
        if runtime:
            if runtime["agentRuntimeArn"] != arn:
                raise ValueError("The runtime returned by AWS differs from .agent_arn.")
            plan["package"] = code_package(session, runtime, account, region)
            plan["role_arn"] = runtime["roleArn"]
            if remove_role:
                if not plan["role_arn"].startswith(f"arn:{partition}:iam::{account}:role/"):
                    raise ValueError(f"Unexpected execution role {plan['role_arn']}.")
                plan["role_id"] = execution_role_id(session.client("iam"), plan["role_arn"])
        else:
            print("The recorded runtime is already absent. Only its local record can be removed.")

    print(f"Runtime: {arn}")
    package = plan["package"]
    if package:
        print(f"Delete code package: s3://{package['Bucket']}/{package['Key']}")
    role_arn = plan["role_arn"]
    if role_arn:
        action = "Delete" if remove_role and plan["role_id"] else "Preserve"
        print(f"{action} execution role: {role_arn}")
    if dry_run or input("Type 'yes' to confirm cleanup: ").strip().lower() != "yes":
        return

    # Keep exact targets for a retry after the runtime metadata disappears.
    if not pending.exists():
        with NamedTemporaryFile("w", dir=root, delete=False) as temp:
            json.dump(plan, temp)
        Path(temp.name).replace(pending)
    delete_runtime(control, runtime_id)
    if package:
        try:
            session.client("s3").delete_object(**package)
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            if code in {"412", "PreconditionFailed"}:
                print("Preserved the replacement code package at the same S3 key.")
            elif code not in {"404", "NoSuchBucket", "NoSuchKey", "NoSuchVersion"}:
                raise
    if remove_role and plan["role_id"]:
        delete_role(session.client("iam"), role_arn, plan["role_id"])
    if arn_file.exists() and arn_file.read_text().strip() == arn:
        arn_file.unlink()
    pending.unlink(missing_ok=True)
    print("Market Trends runtime cleanup complete.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", help="AWS Region (defaults to the configured Region or us-east-1)")
    parser.add_argument("--dry-run", action="store_true", help="Preview the recorded targets")
    iam_options = parser.add_mutually_exclusive_group()
    iam_options.add_argument("--delete-role", action="store_true", help="Also remove the dedicated runtime role")
    iam_options.add_argument("--skip-iam", action="store_true", help="Preserve the execution role (the default)")
    args = parser.parse_args()
    region = args.region or boto3.Session().region_name or "us-east-1"
    try:
        cleanup(boto3.Session(region_name=region), ROOT, dry_run=args.dry_run, remove_role=args.delete_role)
    except (BotoCoreError, ClientError, OSError, ValueError, RuntimeError) as exc:
        print(f"Cleanup incomplete: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
