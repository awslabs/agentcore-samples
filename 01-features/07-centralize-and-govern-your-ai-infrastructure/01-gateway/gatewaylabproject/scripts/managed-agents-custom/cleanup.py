"""Clean up resources created by the managed-agents-custom scripts.

The gateway is shared with the A2A and HTTP runtime-agent labs, so this script
removes only this lab's own passthrough target. It deletes the shared gateway
and its IAM role only when no targets remain on the gateway (that is, the other
labs have also been cleaned up). There is no credential provider to delete (the
client supplies its own Claude key). Tolerant of already-deleted resources.
On any other error it keeps `.env` and exits nonzero, so you can fix the
cause and re-run it.

Usage:
    uv run python scripts/managed-agents-custom/cleanup.py
"""

import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from gateway_admin import GatewayBoto3Client

GATEWAY_NAME = "runtime-agents-gateway"
TARGET_NAME = "claude-managed-agents"


def load_env():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key, value)


def main():
    load_env()

    gateway_id = os.environ.get("GATEWAY_ID", "")
    region = boto3.Session().region_name
    admin = GatewayBoto3Client(region=region)
    failed = False

    if gateway_id:
        # Deletes the shared gateway and its role only once no targets remain.
        try:
            admin.delete_lab_target_from_shared_gateway(
                gateway_id, GATEWAY_NAME, TARGET_NAME
            )
        except Exception as e:  # noqa: BLE001 - reported below, cleanup continues
            print(f"  Error: {e}")
            failed = True
    else:
        print("--- GATEWAY_ID not set; no gateway target to delete ---")

    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if failed:
        print(f"\nCleanup incomplete. Kept {env_path}; fix the error and re-run.")
        sys.exit(1)
    if os.path.exists(env_path):
        os.remove(env_path)
        print(f"--- Removed {env_path} ---")

    print("\nDone.")


if __name__ == "__main__":
    main()
