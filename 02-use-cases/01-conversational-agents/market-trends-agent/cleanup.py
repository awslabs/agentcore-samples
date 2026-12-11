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
PRIMARY_RECORD = ".agent_arn"
RECORDS = ".agent_arns"
PENDING = ".market-trends-cleanup.json"
TRANSITIONAL = {"CREATING", "UPDATING", "DELETING"}
WAIT_ATTEMPTS = 120
WAIT_SECONDS = 5

EPILOG = """\
Execution role:
  This script never deletes the execution role. Earlier versions deleted
  MarketTrendsAgentRole by default; that default has changed. IAM roles are account-wide
  and deploy.py gives every --agent-name the same default role, so a runtime in another
  Region or checkout may still use it. Cleanup prints the role ARN; see the README Cleanup
  section to check for other users and delete it yourself.
  --skip-iam is deprecated and has no effect, because the role is always preserved.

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


def build_plan(session, arn):
    _, region, account, runtime_id = parse_arn(arn)
    runtime = read_runtime(session.client("bedrock-agentcore-control", region_name=region), runtime_id)
    plan = {"arn": arn, "package": None, "role_arn": None}
    if runtime is None:
        print(f"{arn} is already absent. Only its local record can be removed.")
        return plan
    if runtime["agentRuntimeArn"] != arn:
        raise ValueError(f"The runtime returned by AWS differs from {arn}.")
    plan["package"] = code_package(session.client("s3", region_name=region), runtime, account, region)
    plan["role_arn"] = runtime["roleArn"]
    return plan


def cleanup(session, root, *, dry_run):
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

    if not plans:
        plans = [build_plan(session, arn) for arn in arns]

    for plan in plans:
        print(f"Runtime: {plan['arn']}")
        package = plan["package"]
        if package:
            print(f"  Delete code package: s3://{package['Bucket']}/{package['Key']}")
        if plan["role_arn"]:
            print(f"  Preserve execution role: {plan['role_arn']}")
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
    forget(root, set(arns))
    pending.unlink(missing_ok=True)
    print("Market Trends runtime cleanup complete.")
    roles = sorted({plan["role_arn"] for plan in plans if plan["role_arn"]})
    if roles:
        print(
            f"Preserved execution role(s): {', '.join(roles)}. To remove one, follow "
            '"Delete the execution role" in the README Cleanup section.'
        )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--region", help="Deprecated and ignored: each runtime's Region comes from its recorded ARN")
    parser.add_argument("--dry-run", action="store_true", help="Preview the recorded targets")
    parser.add_argument(
        "--skip-iam", action="store_true", help="Deprecated no-op: the execution role is always preserved"
    )
    args = parser.parse_args(argv)
    if args.skip_iam:
        print("--skip-iam is deprecated and has no effect: cleanup.py always preserves the execution role.")
    if args.region:
        print("--region is deprecated and ignored: cleanup uses the Region in each recorded runtime ARN.")
    try:
        cleanup(boto3.Session(), ROOT, dry_run=args.dry_run)
    except (BotoCoreError, ClientError, OSError, ValueError, RuntimeError) as exc:
        print(f"Cleanup incomplete: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
