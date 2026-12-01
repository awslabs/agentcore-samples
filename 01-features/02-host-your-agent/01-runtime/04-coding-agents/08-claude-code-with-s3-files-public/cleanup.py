"""Delete what setup.sh and deploy.py created, except the S3 bucket and the ECR repository.

Usage:
    python cleanup.py
"""
from __future__ import annotations

import os
import time

from common import ENV_FILE, RUNTIME_FILE, cfg, control, load_runtime, session


def delete_runtime(runtime_id: str) -> None:
    ctl = control()
    try:
        ctl.delete_agent_runtime(agentRuntimeId=runtime_id)
        print(f"Deleting Runtime {runtime_id}...")
    except ctl.exceptions.ResourceNotFoundException:
        print(f"Runtime not found: {runtime_id}")
        return
    for _ in range(40):
        try:
            ctl.get_agent_runtime(agentRuntimeId=runtime_id)
        except ctl.exceptions.ResourceNotFoundException:
            print("  Runtime deleted")
            return
        time.sleep(15)
    print("  Warning: Runtime still deleting; continuing")


def delete_role(role_name: str) -> None:
    iam = session().client("iam")
    try:
        for name in iam.list_role_policies(RoleName=role_name)["PolicyNames"]:
            iam.delete_role_policy(RoleName=role_name, PolicyName=name)
        iam.delete_role(RoleName=role_name)
        print(f"Deleted IAM role {role_name}")
    except iam.exceptions.NoSuchEntityException:
        print(f"IAM role not found: {role_name}")


def delete_stack(stack_name: str) -> None:
    cfn = session().client("cloudformation")
    print(f"Deleting stack {stack_name} (S3 Files file system and access point)...")
    cfn.delete_stack(StackName=stack_name)
    cfn.get_waiter("stack_delete_complete").wait(
        StackName=stack_name, WaiterConfig={"Delay": 15, "MaxAttempts": 40})
    print("  Stack deleted")


def main() -> None:
    runtime = load_runtime(required=False)
    if runtime.get("runtime_id"):
        delete_runtime(runtime["runtime_id"])
    # deploy.py creates the role before the Runtime, so derive its name even when
    # the Runtime was never created.
    agent_name = runtime.get("agent_name") or cfg("AGENTCORE_AGENT_NAME")
    role_name = runtime.get("role_name") or (agent_name and f"agentcore-{agent_name}-role")
    if role_name:
        delete_role(role_name)

    stack = cfg("AGENTCORE_STACK_NAME")
    if stack:
        delete_stack(stack)

    for path in (RUNTIME_FILE, ENV_FILE):
        if os.path.exists(path):
            os.remove(path)

    print(f"\nDone. Kept s3://{cfg('AGENTCORE_BUCKET', '<bucket>')} and the ECR repository.")


if __name__ == "__main__":
    main()
