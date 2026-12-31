"""Delete everything this sample created (see cleanup.sh).

Usage:
    uv run cleanup.py [--keep-stack] [--dry-run]

Order: Runtime -> gateway targets -> gateway (+ log delivery) -> policies -> policy engine
-> artifact bucket -> CloudFormation stack (HealthLake, Cognito, Lambdas, DynamoDB, roles).
Resources are found by the IDs recorded in .env, so nothing outside this sample is touched.
"""

import argparse
import time

from botocore.exceptions import ClientError

from common import STACK_NAME, load_env, session

DRY = False


def step(label: str, fn, *args, **kwargs) -> None:
    print(f"{'[dry-run] would delete' if DRY else 'Deleting'} {label}")
    if DRY:
        return
    try:
        fn(*args, **kwargs)
    except ClientError as err:
        code = err.response["Error"]["Code"]
        if code in ("ResourceNotFoundException", "NoSuchBucket", "NotFoundException"):
            print(f"  already gone ({code})")
        else:
            raise


def wait_gone(get, label: str) -> None:
    for _ in range(60):
        try:
            get()
        except ClientError as err:
            if err.response["Error"]["Code"] == "ResourceNotFoundException":
                return
            raise
        time.sleep(5)
    print(f"  {label} still deleting; re-run cleanup later")


def main() -> None:
    global DRY
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep-stack", action="store_true", help="keep the CloudFormation stack (HealthLake etc.)")
    parser.add_argument("--dry-run", action="store_true", help="only print what would be deleted")
    args = parser.parse_args()
    DRY = args.dry_run
    env, sess = load_env(), session()
    ctrl = sess.client("bedrock-agentcore-control")

    if env.get("runtime_id"):
        step(f"runtime {env['runtime_id']}", ctrl.delete_agent_runtime, agentRuntimeId=env["runtime_id"])

    gateway_id = env.get("gateway_id")
    if gateway_id:
        try:
            targets = ctrl.list_gateway_targets(gatewayIdentifier=gateway_id).get("items", [])
        except ClientError:
            targets = []
        for target in targets:
            step(
                f"gateway target {target['name']}",
                ctrl.delete_gateway_target,
                gatewayIdentifier=gateway_id,
                targetId=target["targetId"],
            )
        if targets and not DRY:
            time.sleep(10)
        step(f"gateway {gateway_id}", ctrl.delete_gateway, gatewayIdentifier=gateway_id)
        if not DRY:
            wait_gone(lambda: ctrl.get_gateway(gatewayIdentifier=gateway_id), "gateway")
        logs = sess.client("logs")
        name = "healthcare-voice-gateway-logs"
        step("gateway log delivery source", logs.delete_delivery_source, name=name)
        step("gateway log delivery destination", logs.delete_delivery_destination, name=name + "-dest")

    engine_id = env.get("policy_engine_id")
    if engine_id:
        try:
            pages = ctrl.get_paginator("list_policies").paginate(policyEngineId=engine_id)
            policies = [p for page in pages for p in page.get("policies", [])]
        except ClientError:
            policies = []
        for policy in policies:
            step(f"policy {policy['name']}", ctrl.delete_policy, policyEngineId=engine_id, policyId=policy["policyId"])
        if policies and not DRY:
            time.sleep(15)
        step(f"policy engine {engine_id}", ctrl.delete_policy_engine, policyEngineId=engine_id)

    if args.keep_stack:
        print("Keeping CloudFormation stack (HealthLake keeps billing hourly until you delete it)")
        return

    bucket = env.get("artifact_bucket")
    if bucket:
        s3 = sess.resource("s3").Bucket(bucket)
        step(f"objects in s3://{bucket}", lambda: s3.object_versions.delete())
        step(f"bucket {bucket}", s3.delete)
    cfn = sess.client("cloudformation")
    step(f"stack {STACK_NAME} (HealthLake deletion takes ~15 min)", cfn.delete_stack, StackName=STACK_NAME)
    if not DRY:
        cfn.get_waiter("stack_delete_complete").wait(
            StackName=STACK_NAME, WaiterConfig={"Delay": 20, "MaxAttempts": 90}
        )
        print("Stack deleted. Remove .env when you are done.")


if __name__ == "__main__":
    main()
