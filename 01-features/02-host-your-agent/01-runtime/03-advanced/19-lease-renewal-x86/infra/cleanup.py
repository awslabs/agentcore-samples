"""Delete everything deploy.py created: runtimes -> bucket contents -> stack (with the ECR repository).
Dry run unless --yes.

    python infra/cleanup.py
    python infra/cleanup.py --yes
"""

import argparse
import time

from config import STACK_NAME, STATE_FILE, client, load_state, log, stack_outputs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--yes", action="store_true", help="actually delete")
    dry = not ap.parse_args().yes
    if dry:
        log("DRY RUN -- pass --yes to delete")
    state = load_state()
    ctl = client("bedrock-agentcore-control")
    for variant, rt in (state.get("runtimes") or {}).items():
        if dry:
            log(f"would delete runtime {rt['name']} ({variant})")
            continue
        try:
            ctl.delete_agent_runtime(agentRuntimeId=rt["id"])
        except ctl.exceptions.ResourceNotFoundException:
            pass
        while True:
            try:
                ctl.get_agent_runtime(agentRuntimeId=rt["id"])
            except ctl.exceptions.ResourceNotFoundException:
                break
            time.sleep(10)
        log(f"deleted runtime {rt['name']} ({variant})")

    bucket = stack_outputs().get("ArtifactBucketName")
    if bucket:
        s3 = client("s3")
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket)
        keys = [{"Key": o["Key"]} for p in pages for o in p.get("Contents", [])]
        if not dry:
            for i in range(0, len(keys), 1000):
                s3.delete_objects(Bucket=bucket, Delete={"Objects": keys[i : i + 1000], "Quiet": True})
        log(f"{'would empty' if dry else 'emptied'} s3://{bucket} ({len(keys)} objects)")

    cfn = client("cloudformation")
    try:
        cfn.describe_stacks(StackName=STACK_NAME)
    except cfn.exceptions.ClientError:
        log(f"stack {STACK_NAME}: not found")
        return 0
    if dry:
        log(f"would delete stack {STACK_NAME} (bucket, ECR repository with its images, execution role)")
        return 0
    cfn.delete_stack(StackName=STACK_NAME)
    cfn.get_waiter("stack_delete_complete").wait(StackName=STACK_NAME)
    log(f"deleted stack {STACK_NAME}")
    STATE_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
