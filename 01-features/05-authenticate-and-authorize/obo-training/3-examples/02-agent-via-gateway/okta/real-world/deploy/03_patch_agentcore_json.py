"""
Patch agentcore/agentcore.json to add Okta JWT inbound auth and env vars
for the Use Case 2 (Okta) agent.

Run AFTER `agentcore create` and `agentcore add runtime` (AgentCore CLI v1).
`add runtime` takes its authorizer from `--print-authorizer`, so both use
exactly the values below; this script then writes the env vars and the
request header allowlist into agentcore.json and re-asserts the same
authorizer.

Paths:
  - This script lives at <real-world>/deploy/03_patch_agentcore_json.py
  - It loads .env from <real-world>/.env
  - It reads/writes <real-world>/<AGENT_RUNTIME_NAME>/agentcore/agentcore.json

What it does:
  1. Adds requestHeaderAllowlist (Authorization) so the JWT reaches the
     agent handler.
  2. Sets authorizerType = "CUSTOM_JWT" with Okta OIDC discovery and
     allowedAudience = [OKTA_AUDIENCE] (typically `api://default`).
  3. Adds environment variables the agent reads at runtime:
       AGENT_WORKLOAD_NAME, AGENT_OBO_PROVIDER_NAME, GATEWAY_SCOPE,
       GATEWAY_MCP_URL, OKTA_AUDIENCE, AWS_REGION.
     OKTA_AUDIENCE is passed through to the agent because the boto3
     get_resource_oauth2_token call for OBO #1 needs it as `audiences=[…]`.
  4. Writes the file back, idempotently.

Typical invocation:
    python ../deploy/03_patch_agentcore_json.py   # from inside $AGENT_RUNTIME_NAME/
    python ../deploy/03_patch_agentcore_json.py --print-authorizer
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


def must_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(f"ERROR: {name} is not set.", file=sys.stderr)
        sys.exit(1)
    return value


def build_authorizer(okta_domain: str, okta_auth_server_id: str, okta_audience: str) -> dict:
    """Inbound auth for the Runtime: CUSTOM_JWT against Okta.

    Discovery URL: Okta's per-auth-server OIDC endpoint. Every Okta tenant
    serves this — the default authorization server always lives at
    /oauth2/default/.well-known/openid-configuration.

    allowedAudience: the Runtime accepts any token from this auth server
    whose `aud` matches. Since Okta's default server issues every token
    with the same audience (typically api://default) regardless of which
    client requested it, `aud` alone does NOT prove the token was meant
    for the agent — the SCOPE (agent.access) does. `customJwtAuthorizer`
    only validates aud, iss, sig, and exp; scope validation would happen
    at the resource layer if you had one.

    The CLI's JSON schema spells the key `customJwtAuthorizer`; the boto3 API
    (used for the Gateway in 02_create_gateway.py) spells it `customJWTAuthorizer`.
    """
    return {
        "customJwtAuthorizer": {
            "discoveryUrl": f"https://{okta_domain}/oauth2/{okta_auth_server_id}/.well-known/openid-configuration",
            "allowedAudience": [okta_audience],
        }
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--print-authorizer",
        action="store_true",
        help="print the authorizerConfiguration JSON for `agentcore add runtime` and exit",
    )
    args = parser.parse_args()

    deploy_dir = Path(__file__).resolve().parent
    real_world_root = deploy_dir.parent
    load_dotenv(real_world_root / ".env")

    region = os.environ.get("AWS_REGION", "us-west-2")
    okta_domain = must_env("OKTA_DOMAIN")
    okta_auth_server_id = must_env("OKTA_AUTH_SERVER_ID")
    okta_audience = must_env("OKTA_AUDIENCE")
    authorizer = build_authorizer(okta_domain, okta_auth_server_id, okta_audience)
    if args.print_authorizer:
        print(json.dumps(authorizer))
        return

    agent_runtime_name = must_env("AGENT_RUNTIME_NAME")
    workload_name = must_env("AGENT_WORKLOAD_NAME")
    agent_obo_provider_name = must_env("AGENT_OBO_PROVIDER_NAME")
    gateway_scope = must_env("GATEWAY_SCOPE")
    gateway_mcp_url = must_env("GATEWAY_MCP_URL")

    project_dir = real_world_root / agent_runtime_name
    agentcore_json = project_dir / "agentcore" / "agentcore.json"

    if not agentcore_json.exists():
        print(
            f"ERROR: {agentcore_json} does not exist.\n"
            "Run the scaffold steps first (README steps 6-8):\n"
            '  agentcore create --name "$AGENT_RUNTIME_NAME" --skip-git\n'
            '  agentcore add runtime --name "$AGENT_RUNTIME_NAME" --language python ...',
            file=sys.stderr,
        )
        sys.exit(1)

    config = json.loads(agentcore_json.read_text())
    runtimes = config.setdefault("runtimes", [])
    runtime = next((r for r in runtimes if r.get("name") == agent_runtime_name), None)
    if runtime is None:
        print(
            f"ERROR: Runtime '{agent_runtime_name}' not found in agentcore.json. "
            f"Available: {[r.get('name') for r in runtimes]}\n"
            'Add it first (README step 8): agentcore add runtime --name "$AGENT_RUNTIME_NAME" ...',
            file=sys.stderr,
        )
        sys.exit(1)

    # 1) requestHeaderAllowlist
    allowlist = set(runtime.get("requestHeaderAllowlist", []))
    allowlist.add("Authorization")
    runtime["requestHeaderAllowlist"] = sorted(allowlist)

    # 2) Inbound auth — CUSTOM_JWT against Okta (the same value `add runtime`
    #    received through --print-authorizer; see build_authorizer()).
    discovery_url = authorizer["customJwtAuthorizer"]["discoveryUrl"]
    runtime["authorizerType"] = "CUSTOM_JWT"
    runtime["authorizerConfiguration"] = authorizer

    # 3) Environment variables — array of {name, value}. The schema requires
    #    this shape; an `environmentVariables` object map is silently dropped.
    env_map = {
        "AGENT_WORKLOAD_NAME": workload_name,
        "AGENT_OBO_PROVIDER_NAME": agent_obo_provider_name,
        "GATEWAY_SCOPE": gateway_scope,
        "GATEWAY_MCP_URL": gateway_mcp_url,
        # OKTA_AUDIENCE is a runtime dependency for OBO #1 — the agent
        # passes it as `audiences=[OKTA_AUDIENCE]` on the
        # get_resource_oauth2_token call.
        "OKTA_AUDIENCE": okta_audience,
        "AWS_REGION": region,
    }
    existing = {e["name"]: e["value"] for e in runtime.get("envVars", []) if "name" in e and "value" in e}
    existing.update(env_map)
    runtime["envVars"] = [{"name": k, "value": v} for k, v in existing.items()]

    # Backward-compat: drop the wrong-shape key if a previous patch wrote it.
    runtime.pop("environmentVariables", None)

    agentcore_json.write_text(json.dumps(config, indent=2) + "\n")

    print(f"✓ Patched {agentcore_json.relative_to(real_world_root)}")
    print(f"  requestHeaderAllowlist: {runtime['requestHeaderAllowlist']}")
    print("  authorizerType:         CUSTOM_JWT")
    print(f"  discoveryUrl:           {discovery_url}")
    print(f"  allowedAudience:        {runtime['authorizerConfiguration']['customJwtAuthorizer']['allowedAudience']}")
    print("  envVars:")
    for k, v in env_map.items():
        print(f"    {k}={v}")
    print()
    print("Next steps (from inside the project folder):")
    print(f"  cd {project_dir.relative_to(real_world_root)}")
    print("  agentcore deploy")
    print("  agentcore status --json   # the runtime ARN (README step 12 builds the invoke URL)")
    print("  python ../deploy/04_grant_agent_iam_permissions.py")


if __name__ == "__main__":
    main()
