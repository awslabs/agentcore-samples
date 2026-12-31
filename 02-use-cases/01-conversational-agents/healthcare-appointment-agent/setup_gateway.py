"""Create (or reconcile) the AgentCore Gateway and its two Lambda targets.

Usage:
    uv run setup_gateway.py

* Gateway `healthcare-voice-gateway`, MCP, CUSTOM_JWT authorizer that accepts only the
  Cognito web client's user access tokens.
* Targets `FhirTools` and `CalendarTools` (Lambda, GATEWAY_IAM_ROLE) with the inline tool
  schemas from tools/*.json. Tool names become `<Target>___<tool>`, which is also the
  Dogwood action id, e.g. AgentCore::Action::"FhirTools___verifyPatientIdentity".
* Gateway application logs (including policy decisions) are delivered to CloudWatch Logs.
The Dogwood policy engine is attached afterwards by policy/setup_policy.py.
"""

import json
import time

from botocore.exceptions import ClientError

from common import SAMPLE_DIR, account_id, load_env, region, session, update_env

GATEWAY_NAME = "healthcare-voice-gateway"
TARGETS = {
    "FhirTools": ("fhir_tools_lambda_arn", "fhir_tools.json", "Read-only HealthLake FHIR tools"),
    "CalendarTools": ("calendar_tools_lambda_arn", "calendar_tools.json", "Dr. Maya Patel's appointment calendar"),
}


def wait_ready(get, label: str, ready: str = "READY") -> dict:
    for _ in range(90):
        resource = get()
        status = resource.get("status")
        if status == ready:
            return resource
        if "FAILED" in str(status):
            raise SystemExit(f"{label} failed: {resource.get('statusReasons')}")
        time.sleep(5)
    raise SystemExit(f"{label} did not become {ready}")


def gateway_params(env: dict, engine_arn: str | None = None, mode: str = "ENFORCE") -> dict:
    """Complete gateway configuration. update_gateway replaces, so always send everything."""
    params = {
        "name": GATEWAY_NAME,
        "description": "Healthcare voice agent tools (FHIR + calendar) behind Dogwood policies",
        "roleArn": env["gateway_role_arn"],
        "protocolType": "MCP",
        "authorizerType": "CUSTOM_JWT",
        "authorizerConfiguration": {
            "customJWTAuthorizer": {
                "discoveryUrl": env["cognito_discovery_url"],
                "allowedClients": [env["cognito_client_id"]],
            }
        },
    }
    if engine_arn:
        params["policyEngineConfiguration"] = {"arn": engine_arn, "mode": mode}
    return params


def find_gateway(ctrl) -> str | None:
    for page in ctrl.get_paginator("list_gateways").paginate():
        for gw in page.get("items", []):
            if gw["name"] == GATEWAY_NAME:
                return gw["gatewayId"]
    return None


def ensure_gateway(ctrl, env: dict) -> dict:
    gateway_id = env.get("gateway_id") or find_gateway(ctrl)
    if gateway_id:
        current = ctrl.get_gateway(gatewayIdentifier=gateway_id)
        engine = current.get("policyEngineConfiguration") or {}
        ctrl.update_gateway(
            gatewayIdentifier=gateway_id, **gateway_params(env, engine.get("arn"), engine.get("mode", "ENFORCE"))
        )
        print(f"Reconciled gateway {gateway_id}")
    else:
        gateway_id = ctrl.create_gateway(**gateway_params(env))["gatewayId"]
        print(f"Created gateway {gateway_id}")
    update_env(gateway_id=gateway_id)
    return wait_ready(lambda: ctrl.get_gateway(gatewayIdentifier=gateway_id), "Gateway")


def ensure_target(ctrl, gateway_id: str, name: str, env: dict) -> None:
    env_key, schema_file, description = TARGETS[name]
    params = {
        "gatewayIdentifier": gateway_id,
        "name": name,
        "description": description,
        "targetConfiguration": {
            "mcp": {
                "lambda": {
                    "lambdaArn": env[env_key],
                    "toolSchema": {"inlinePayload": json.loads((SAMPLE_DIR / "tools" / schema_file).read_text())},
                }
            }
        },
        "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
    }
    existing = {
        t["name"]: t["targetId"]
        for page in ctrl.get_paginator("list_gateway_targets").paginate(gatewayIdentifier=gateway_id)
        for t in page.get("items", [])
    }
    if name in existing:
        target_id = existing[name]
        ctrl.update_gateway_target(targetId=target_id, **params)
        print(f"Updated target {name} ({target_id})")
    else:
        target_id = ctrl.create_gateway_target(**params)["targetId"]
        print(f"Created target {name} ({target_id})")
    wait_ready(lambda: ctrl.get_gateway_target(gatewayIdentifier=gateway_id, targetId=target_id), f"Target {name}")


def ensure_log_delivery(gateway_arn: str) -> str:
    """Vended application logs for the gateway (tool calls and policy decisions)."""
    logs = session().client("logs")
    group = f"/aws/vendedlogs/bedrock-agentcore/gateway/{GATEWAY_NAME}"
    try:
        logs.create_log_group(logGroupName=group)
        logs.put_retention_policy(logGroupName=group, retentionInDays=14)
    except ClientError as err:
        if err.response["Error"]["Code"] != "ResourceAlreadyExistsException":
            raise
    source, dest = f"{GATEWAY_NAME}-logs", f"{GATEWAY_NAME}-logs-dest"
    logs.put_delivery_source(name=source, resourceArn=gateway_arn, logType="APPLICATION_LOGS")
    group_arn = f"arn:aws:logs:{region()}:{account_id()}:log-group:{group}"
    dest_arn = logs.put_delivery_destination(
        name=dest, deliveryDestinationConfiguration={"destinationResourceArn": group_arn}
    )["deliveryDestination"]["arn"]
    try:
        logs.create_delivery(deliverySourceName=source, deliveryDestinationArn=dest_arn)
    except ClientError as err:
        code = err.response["Error"]["Code"]
        if code == "AccessDeniedException":
            # CloudWatch Logs needs a resource policy for delivery.logs.amazonaws.com, which requires
            # logs:PutResourcePolicy. Without it the gateway still works; only vended logs are skipped.
            print("WARNING: could not enable gateway log delivery (needs logs:PutResourcePolicy); skipping")
            return ""
        if code != "ConflictException":
            raise
    return group


def main() -> None:
    env = load_env()
    ctrl = session().client("bedrock-agentcore-control")
    gateway = ensure_gateway(ctrl, env)
    for name in TARGETS:
        ensure_target(ctrl, gateway["gatewayId"], name, env)
    log_group = ensure_log_delivery(gateway["gatewayArn"])
    update_env(gateway_arn=gateway["gatewayArn"], gateway_url=gateway["gatewayUrl"], gateway_log_group=log_group)
    print(f"Gateway URL: {gateway['gatewayUrl']}\nLogs: {log_group}")


if __name__ == "__main__":
    main()
