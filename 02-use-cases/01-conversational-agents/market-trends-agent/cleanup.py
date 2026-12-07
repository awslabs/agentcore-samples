#!/usr/bin/env python3
"""Remove the Market Trends runtimes recorded by deploy.py and their code packages."""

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
PRIMARY_RECORD = ".agent_arn"
RECORDS = ".agent_arns"
PENDING = ".market-trends-cleanup.json"
TRANSITIONAL = {"CREATING", "UPDATING", "DELETING"}
WAIT_ATTEMPTS = 120
WAIT_SECONDS = 5

EPILOG = """\
Execution role:
  The execution role is preserved unless you pass --delete-role. Earlier versions of
  this script deleted MarketTrendsAgentRole by default; that default has changed.
  --delete-role refuses to remove a role that another runtime in the recorded Regions
  still uses (deploy.py gives every --agent-name the same default role).
  --skip-iam is deprecated and has no effect, because preserving the role is the default.

Order:
  Run optimization/optimize_agent.py --cleanup and the evaluator cleanup first. Their
  gateway, A/B test, and online evaluation use this runtime and its role.
"""


def read_runtime(control, runtime_id):
    try:
        return control.get_agent_runtime(agentRuntimeId=runtime_id)
    except control.exceptions.ResourceNotFoundException:
        return None


def parse_arn(arn):
    prefix, partition, service, region, account, resource = arn.split(":", 5)
    if (prefix, service) != ("arn", "bedrock-agentcore") or not resource.startswith("runtime/"):
        raise ValueError(f"Expected an AgentCore runtime ARN, found {arn}.")
    return partition, region, account, resource.removeprefix("runtime/")


def code_package(s3, runtime, account, region):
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
        metadata = s3.head_object(**target)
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


def other_role_users(session, regions, role_arn, exclude):
    """Return ARNs of runtimes outside `exclude` whose execution role is `role_arn`."""
    users = []
    for region in sorted(regions):
        control = session.client("bedrock-agentcore-control", region_name=region)
        for page in control.get_paginator("list_agent_runtimes").paginate():
            for summary in page["agentRuntimes"]:
                if summary["agentRuntimeArn"] in exclude:
                    continue
                runtime = read_runtime(control, summary["agentRuntimeId"])
                if runtime and runtime.get("roleArn") == role_arn:
                    users.append(runtime["agentRuntimeArn"])
    return users


def delete_runtime(control, runtime_id):
    """Delete the runtime, waiting through CREATING/UPDATING (ConflictException) and DELETING."""
    status = None
    for _ in range(WAIT_ATTEMPTS):
        runtime = read_runtime(control, runtime_id)
        if runtime is None:
            return
        status = runtime["status"]
        if status == "DELETE_FAILED":
            raise RuntimeError(f"Runtime deletion failed: {runtime.get('failureReason', runtime_id)}")
        if status not in TRANSITIONAL:
            try:
                control.delete_agent_runtime(agentRuntimeId=runtime_id)
            except control.exceptions.ResourceNotFoundException:
                return
            except control.exceptions.ConflictException:
                pass
        time.sleep(WAIT_SECONDS)
    raise TimeoutError(f"Runtime {runtime_id} is still {status}. Run cleanup again to finish.")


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
    print(f"Deleted execution role {role_arn}.")


def recorded_arns(root):
    arns = []
    for name in (PRIMARY_RECORD, RECORDS):
        path = root / name
        if path.exists():
            arns += [arn for arn in path.read_text().split() if arn not in arns]
    return arns


def forget(root, done):
    for name in (PRIMARY_RECORD, RECORDS):
        path = root / name
        if not path.exists():
            continue
        remaining = [arn for arn in path.read_text().split() if arn not in done]
        if remaining:
            path.write_text("\n".join(remaining) + "\n")
        else:
            path.unlink()


def save_plans(pending, plans):
    with NamedTemporaryFile("w", dir=pending.parent, delete=False) as temp:
        json.dump({"runtimes": plans}, temp)
    Path(temp.name).replace(pending)


def build_plan(session, arn, remove_role):
    _, region, account, runtime_id = parse_arn(arn)
    runtime = read_runtime(session.client("bedrock-agentcore-control", region_name=region), runtime_id)
    plan = {"arn": arn, "package": None, "role_arn": None, "role_id": None}
    if runtime is None:
        print(f"{arn} is already absent. Only its local record can be removed.")
        return plan
    if runtime["agentRuntimeArn"] != arn:
        raise ValueError(f"The runtime returned by AWS differs from {arn}.")
    plan["package"] = code_package(session.client("s3", region_name=region), runtime, account, region)
    plan["role_arn"] = runtime["roleArn"]
    if remove_role:
        refresh_role_id(session, plan, runtime)
    return plan


def refresh_role_id(session, plan, runtime):
    """Capture the role identity while the runtime still proves which role it used."""
    partition, _, account, _ = parse_arn(plan["arn"])
    role_arn = plan["role_arn"]
    if runtime is None:
        raise ValueError(
            f"--delete-role cannot verify {role_arn}: an earlier run without --delete-role already "
            "deleted its runtime. Rerun without --delete-role to finish, then delete that role "
            "yourself if nothing else uses it."
        )
    if runtime["roleArn"] != role_arn or not role_arn.startswith(f"arn:{partition}:iam::{account}:role/"):
        raise ValueError(f"Unexpected execution role {runtime['roleArn']}.")
    plan["role_id"] = execution_role_id(session.client("iam"), role_arn)


def cleanup(session, root, *, dry_run, remove_role):
    pending = root / PENDING
    arns = recorded_arns(root)
    plans = json.loads(pending.read_text())["runtimes"] if pending.exists() else []
    planned = [plan["arn"] for plan in plans]
    if plans and set(arns) - set(planned):
        raise ValueError(f"{PENDING} and the runtime records refer to different deployments.")
    arns = planned or arns
    if not arns:
        print("No recorded Market Trends runtime in this checkout.")
        return

    parsed = {arn: parse_arn(arn) for arn in arns}
    accounts = {account for _, _, account, _ in parsed.values()}
    caller = session.client("sts").get_caller_identity()["Account"]
    if accounts != {caller}:
        raise ValueError(f"Select the AWS account recorded in {', '.join(arns)}.")
    regions = {region for _, region, _, _ in parsed.values()}

    if plans:
        for plan in plans:
            if remove_role and plan["role_arn"] and not plan["role_id"]:
                _, region, _, runtime_id = parsed[plan["arn"]]
                control = session.client("bedrock-agentcore-control", region_name=region)
                refresh_role_id(session, plan, read_runtime(control, runtime_id))
    else:
        plans = [build_plan(session, arn, remove_role) for arn in arns]

    roles = {}
    for plan in plans:
        if remove_role and plan["role_id"]:
            roles[plan["role_arn"]] = plan["role_id"]
    for role_arn in roles:
        users = other_role_users(session, regions, role_arn, set(arns))
        if users:
            raise ValueError(
                f"--delete-role refused: {role_arn} is also used by {', '.join(users)}. "
                "Rerun without --delete-role to keep the role."
            )

    for plan in plans:
        print(f"Runtime: {plan['arn']}")
        package = plan["package"]
        if package:
            print(f"  Delete code package: s3://{package['Bucket']}/{package['Key']}")
        if plan["role_arn"]:
            action = "Delete" if plan["role_arn"] in roles else "Preserve"
            print(f"  {action} execution role: {plan['role_arn']}")
    if dry_run or input("Type 'yes' to confirm cleanup: ").strip().lower() != "yes":
        return

    # Keep exact targets for a retry after the runtime metadata disappears.
    save_plans(pending, plans)
    for plan in plans:
        _, region, _, runtime_id = parsed[plan["arn"]]
        delete_runtime(session.client("bedrock-agentcore-control", region_name=region), runtime_id)
        if plan["package"]:
            try:
                session.client("s3", region_name=region).delete_object(**plan["package"])
            except ClientError as exc:
                code = exc.response["Error"]["Code"]
                if code in {"412", "PreconditionFailed"}:
                    print("Preserved the replacement code package at the same S3 key.")
                elif code not in {"404", "NoSuchBucket", "NoSuchKey", "NoSuchVersion"}:
                    raise
    for role_arn, role_id in roles.items():
        users = other_role_users(session, regions, role_arn, set(arns))
        if users:
            print(f"Preserved {role_arn} because {', '.join(users)} now uses it.")
            continue
        delete_role(session.client("iam"), role_arn, role_id)
    forget(root, set(arns))
    pending.unlink(missing_ok=True)
    print("Market Trends runtime cleanup complete.")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--region", help="Deprecated and ignored: each runtime's Region comes from its recorded ARN")
    parser.add_argument("--dry-run", action="store_true", help="Preview the recorded targets")
    iam_options = parser.add_mutually_exclusive_group()
    iam_options.add_argument(
        "--delete-role",
        action="store_true",
        help="Also remove the execution role if no other runtime uses it (not the default)",
    )
    iam_options.add_argument(
        "--skip-iam", action="store_true", help="Deprecated no-op: the execution role is preserved by default"
    )
    args = parser.parse_args(argv)
    if args.skip_iam:
        print(
            "--skip-iam is deprecated and has no effect: the execution role is preserved unless you pass --delete-role."
        )
    if args.region:
        print("--region is deprecated and ignored: cleanup uses the Region in each recorded runtime ARN.")
    try:
        cleanup(boto3.Session(), ROOT, dry_run=args.dry_run, remove_role=args.delete_role)
    except (BotoCoreError, ClientError, OSError, ValueError, RuntimeError) as exc:
        print(f"Cleanup incomplete: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
