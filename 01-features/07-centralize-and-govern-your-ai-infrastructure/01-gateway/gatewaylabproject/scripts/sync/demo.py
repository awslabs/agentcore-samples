"""Demo: MCP target synchronization through AgentCore Gateway.

Subcommands:
    list-tools             List tools through the gateway
    explicit-sync          Call SynchronizeGatewayTargets, then list tools
    implicit-sync          Call UpdateGatewayTarget (new description) on the DEFAULT target
    create-dynamic-target  Copy the DEFAULT target as a listingMode=DYNAMIC target
    delete-dynamic-target  Delete the DYNAMIC target (run before removing the gateway)
    list-all               List all tools across both DEFAULT and DYNAMIC targets

The list commands require GATEWAY_URL and COGNITO_STACK_NAME; the sync and
target commands require GATEWAY_ID and TARGET_ID. Set them as environment
variables or in a .env file written by the deployment steps.

The AgentCore CLI project schema has no target description or listingMode, so
implicit-sync and the DYNAMIC target use the control-plane API directly. The
DYNAMIC target is not part of the CLI project: delete it with
delete-dynamic-target before `agentcore remove gateway` and `agentcore deploy`.

Usage:
    uv run python scripts/sync/demo.py list-tools
    uv run python scripts/sync/demo.py explicit-sync
    uv run python scripts/sync/demo.py implicit-sync
    uv run python scripts/sync/demo.py create-dynamic-target
    uv run python scripts/sync/demo.py list-all
    uv run python scripts/sync/demo.py delete-dynamic-target
"""

import argparse
import copy
import json
import os
import sys
import time

import boto3
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from gateway_mcp_client import GatewayMCPClient


def load_env():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key, value)


def get_required_env(key):
    val = os.environ.get(key)
    if not val:
        print(f"ERROR: {key} not set. Export it or add to the script .env")
        sys.exit(1)
    return val


def get_token(token_endpoint, client_id, client_secret, scope):
    response = requests.post(
        token_endpoint,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
        },
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def make_client(gateway_url, token_fn):
    import uuid

    return GatewayMCPClient(gateway_url, token_fn, session_id=str(uuid.uuid4()))


def cmd_list_tools(gateway_url, token_fn):
    mcp = make_client(gateway_url, token_fn)
    print(json.dumps(mcp.list_tools(), indent=2))


def cmd_explicit_sync(gateway_url, token_fn):
    gateway_id = get_required_env("GATEWAY_ID")
    target_id = get_required_env("TARGET_ID")
    region = boto3.Session().region_name

    print("--- tools/list BEFORE sync (should be stale) ---")
    mcp = make_client(gateway_url, token_fn)
    print(json.dumps(mcp.list_tools(), indent=2))

    print("\n--- Calling SynchronizeGatewayTargets ---")
    client = boto3.client("bedrock-agentcore-control", region_name=region)
    response = client.synchronize_gateway_targets(
        gatewayIdentifier=gateway_id,
        targetIdList=[target_id],
    )
    print(json.dumps(str(response), indent=2))

    print("\nWaiting 10 seconds for sync to complete...")
    time.sleep(10)

    print("\n--- tools/list AFTER sync (should include new tool) ---")
    mcp = make_client(gateway_url, token_fn)
    print(json.dumps(mcp.list_tools(), indent=2))


DYNAMIC_TARGET_NAME = "sync-mcp-server-target-dynamic"
IMPLICIT_SYNC_DESCRIPTION = "Sync MCP Server target - with deleteOrder"


def control_client():
    return boto3.client(
        "bedrock-agentcore-control", region_name=boto3.Session().region_name
    )


def wait_for_target(client, gateway_id, target_id, timeout=300, updated_after=None):
    """Poll until the target is READY; exit on a failed status or timeout.

    With ``updated_after`` (the target's ``updatedAt`` before an update call),
    READY only counts once ``updatedAt`` has changed, so a READY status read
    before the update starts is not mistaken for the finished update.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        target = client.get_gateway_target(
            gatewayIdentifier=gateway_id, targetId=target_id
        )
        status = target["status"]
        updated = updated_after is None or target["updatedAt"] != updated_after
        if status == "READY" and updated:
            return target
        if status in ("FAILED", "UPDATE_UNSUCCESSFUL", "SYNCHRONIZE_UNSUCCESSFUL"):
            print(
                f"ERROR: target {target_id} is {status}: {target.get('statusReasons')}"
            )
            sys.exit(1)
        time.sleep(5)
    print(f"ERROR: target {target_id} not READY after {timeout}s")
    sys.exit(1)


def find_target_id(client, gateway_id, name):
    paginator = client.get_paginator("list_gateway_targets")
    for page in paginator.paginate(gatewayIdentifier=gateway_id):
        for item in page["items"]:
            if item["name"] == name:
                return item["targetId"]
    return None


def cmd_implicit_sync():
    """UpdateGatewayTarget re-reads the upstream catalog as a side effect."""
    gateway_id = get_required_env("GATEWAY_ID")
    target_id = get_required_env("TARGET_ID")
    client = control_client()
    target = client.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id)
    update = {
        "gatewayIdentifier": gateway_id,
        "targetId": target_id,
        "name": target["name"],
        "description": IMPLICIT_SYNC_DESCRIPTION,
        "targetConfiguration": target["targetConfiguration"],
        "credentialProviderConfigurations": target["credentialProviderConfigurations"],
    }
    if target.get("metadataConfiguration"):
        update["metadataConfiguration"] = target["metadataConfiguration"]
    print(f"--- Calling UpdateGatewayTarget on {target['name']} ---")
    client.update_gateway_target(**update)
    wait_for_target(client, gateway_id, target_id, updated_after=target["updatedAt"])
    print("Target updated; the gateway re-read the MCP server catalog.")


TRANSITIONAL_STATUSES = (
    "CREATING",
    "UPDATING",
    "SYNCHRONIZING",
    "CREATE_PENDING_AUTH",
    "UPDATE_PENDING_AUTH",
    "SYNCHRONIZE_PENDING_AUTH",
)


def settle_target(client, gateway_id, target_id, timeout=300):
    """Wait while the target is in a transitional status; return it (None if gone)."""
    deadline = time.time() + timeout
    while True:
        try:
            target = client.get_gateway_target(
                gatewayIdentifier=gateway_id, targetId=target_id
            )
        except client.exceptions.ResourceNotFoundException:
            return None
        if target["status"] not in TRANSITIONAL_STATUSES or time.time() >= deadline:
            return target
        time.sleep(5)


def dynamic_target_problem(target, source):
    """Why an existing DYNAMIC target can't be reused for source, or None if it can."""
    if target["status"] != "READY":
        return f"status is {target['status']}"
    have = target.get("targetConfiguration", {}).get("mcp", {}).get("mcpServer", {})
    want = source["targetConfiguration"]["mcp"]["mcpServer"]
    if have.get("listingMode") != "DYNAMIC":
        return f"listingMode is {have.get('listingMode', 'DEFAULT')}"
    if have.get("endpoint") != want.get("endpoint"):
        return "endpoint differs from the DEFAULT target"
    if target.get("credentialProviderConfigurations") != source.get(
        "credentialProviderConfigurations"
    ):
        return "credential provider differs from the DEFAULT target"
    return None


def delete_target_and_wait(client, gateway_id, target_id, name):
    client.delete_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id)
    for _ in range(60):
        if not find_target_id(client, gateway_id, name):
            print(f"Deleted {name}: {target_id}")
            return
        time.sleep(5)
    print(f"ERROR: {name} still present after 300s")
    sys.exit(1)


def cmd_create_dynamic_target():
    """Create a second target for the same MCP server with listingMode=DYNAMIC."""
    gateway_id = get_required_env("GATEWAY_ID")
    target_id = get_required_env("TARGET_ID")
    client = control_client()
    source = client.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id)
    existing = find_target_id(client, gateway_id, DYNAMIC_TARGET_NAME)
    if existing:
        # A rerun after a partial run may find a target that is still creating,
        # failed, or points at an older MCP server URL: reuse it only if it
        # matches, otherwise replace it.
        target = settle_target(client, gateway_id, existing)
        problem = (
            "it disappeared"
            if target is None
            else dynamic_target_problem(target, source)
        )
        if problem is None:
            print(f"Reusing existing target {DYNAMIC_TARGET_NAME}: {existing}")
            return
        print(f"--- Replacing existing {DYNAMIC_TARGET_NAME} ({problem}) ---")
        if target is not None:
            delete_target_and_wait(client, gateway_id, existing, DYNAMIC_TARGET_NAME)
    config = copy.deepcopy(source["targetConfiguration"])
    config["mcp"]["mcpServer"]["listingMode"] = "DYNAMIC"
    print(f"--- Creating {DYNAMIC_TARGET_NAME} (listingMode=DYNAMIC) ---")
    response = client.create_gateway_target(
        gatewayIdentifier=gateway_id,
        name=DYNAMIC_TARGET_NAME,
        description="Sync MCP Server target - DYNAMIC listing",
        targetConfiguration=config,
        # Same OAuth credential provider as the DEFAULT target; no secret is handled here.
        credentialProviderConfigurations=source["credentialProviderConfigurations"],
    )
    wait_for_target(client, gateway_id, response["targetId"])
    print(f"Created {DYNAMIC_TARGET_NAME}: {response['targetId']}")


def cmd_delete_dynamic_target():
    gateway_id = get_required_env("GATEWAY_ID")
    client = control_client()
    target_id = find_target_id(client, gateway_id, DYNAMIC_TARGET_NAME)
    if not target_id:
        print(f"No {DYNAMIC_TARGET_NAME} target on gateway {gateway_id}")
        return
    delete_target_and_wait(client, gateway_id, target_id, DYNAMIC_TARGET_NAME)


def cmd_list_all(gateway_url, token_fn):
    mcp = make_client(gateway_url, token_fn)
    all_tools = mcp.list_all_tools()
    print(f"{len(all_tools)} tools across all targets:")
    for t in all_tools:
        print(f"  - {t['name']}")


def main():
    load_env()

    parser = argparse.ArgumentParser(description="MCP target synchronization demos")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list-tools", help="List tools through the gateway")
    subparsers.add_parser(
        "explicit-sync", help="SynchronizeGatewayTargets then list tools"
    )
    subparsers.add_parser(
        "implicit-sync", help="UpdateGatewayTarget on the DEFAULT target"
    )
    subparsers.add_parser(
        "create-dynamic-target", help="Create the listingMode=DYNAMIC target"
    )
    subparsers.add_parser(
        "delete-dynamic-target", help="Delete the listingMode=DYNAMIC target"
    )
    subparsers.add_parser(
        "list-all", help="List all tools across DEFAULT and DYNAMIC targets"
    )

    args = parser.parse_args()

    control_commands = {
        "implicit-sync": cmd_implicit_sync,
        "create-dynamic-target": cmd_create_dynamic_target,
        "delete-dynamic-target": cmd_delete_dynamic_target,
    }
    if args.command in control_commands:
        control_commands[args.command]()
        return

    gateway_url = get_required_env("GATEWAY_URL")
    cognito_stack = get_required_env("COGNITO_STACK_NAME")
    region = boto3.Session().region_name

    cfn = boto3.client("cloudformation", region_name=region)
    cognito = boto3.client("cognito-idp", region_name=region)

    outputs = {
        o["OutputKey"]: o["OutputValue"]
        for o in cfn.describe_stacks(StackName=cognito_stack)["Stacks"][0]["Outputs"]
    }
    gw_client_id = outputs["GatewayClientId"]
    gw_scope = outputs["GatewayScope"]
    gw_client_secret = cognito.describe_user_pool_client(
        UserPoolId=outputs["UserPoolId"], ClientId=gw_client_id
    )["UserPoolClient"]["ClientSecret"]
    token_endpoint = outputs["TokenEndpoint"]

    def token_fn():
        return get_token(token_endpoint, gw_client_id, gw_client_secret, gw_scope)

    commands = {
        "list-tools": cmd_list_tools,
        "explicit-sync": cmd_explicit_sync,
        "list-all": cmd_list_all,
    }
    commands[args.command](gateway_url, token_fn)


if __name__ == "__main__":
    main()
