"""Clean up resources created by the databricks-a2a-target scripts.

The gateway is shared with the other runtime-agent labs, so this script removes
only this lab's own A2A passthrough target and its Databricks OAuth credential
provider. It deletes the shared gateway and its IAM role only when no targets
remain on the gateway. Tolerant of already-deleted resources. Does not delete
the Databricks App or service principal (remove those in the Databricks console).
On any other error it keeps `.env` and exits nonzero, so you can fix the
cause and re-run it.

Usage:
    uv run python scripts/databricks-a2a-target/cleanup.py
"""

import os
import sys

import boto3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from gateway_admin import GatewayBoto3Client

GATEWAY_NAME = "runtime-agents-gateway"
TARGET_NAME = "databricks-a2a"
CRED_PROVIDER_NAME = "databricks-a2a-oauth"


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
    cred_name = os.environ.get("CREDENTIAL_PROVIDER_NAME", CRED_PROVIDER_NAME)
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

    print("--- Deleting Databricks OAuth credential provider ---")
    identity = admin.identity_client
    try:
        identity.delete_oauth2_credential_provider(name=cred_name)
        print(f"  Deleted credential provider: {cred_name}")
    except identity.exceptions.ResourceNotFoundException:
        print(f"  Credential provider not found: {cred_name}")
    except Exception as e:  # noqa: BLE001 - reported below, cleanup continues
        print(f"  Error: {e}")
        failed = True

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
