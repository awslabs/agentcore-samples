"""Create the Dogwood policy engine, load policy/dogwood/*.dw and attach the engine to the gateway.

Usage:
    uv run policy/setup_policy.py                 # ENFORCE (default)
    uv run policy/setup_policy.py --mode LOG_ONLY # evaluate and log, but do not block

Each .dw file is one policy. setup_policy.py expands three macros before upload:
  {{GATEWAY}}   AgentCore::Gateway::"<gateway ARN>"
  {{IDENTITY}}  the caller is a guardian/patient and context.input.patient_id is their own id
                or one of their dependent_1..4 claims
  {{VERIFIED}}  verifyPatientIdentity returned VERIFIED for this patient in this session (30m)
Permits are created before forbids (a forbid with nothing to restrict is rejected as
"Overly Restrictive"). Policies are reconciled by name: changed statements are updated and
policies whose file was removed are deleted. Any change to a temporal policy invalidates the
engine's open policy sessions (callers get HTTP 409 and must start a new session).
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import load_env, session, update_env  # noqa: E402
from setup_gateway import gateway_params, wait_ready  # noqa: E402

ENGINE_NAME = "healthcare_voice_policy_engine"
POLICY_DIR = Path(__file__).resolve().parent / "dogwood"
PREFIX = "hc_"

IDENTITY = " || ".join(
    [
        '(principal.hasTag("patient_id") && context.input.patient_id == principal.getTag("patient_id"))',
        *[
            f'(principal.hasTag("dependent_{i}") && context.input.patient_id == principal.getTag("dependent_{i}"))'
            for i in range(1, 5)
        ],
    ]
)
IDENTITY = (
    'principal.hasTag("role") && (principal.getTag("role") == "guardian" || principal.getTag("role") == "patient")'
    f" && context.input has patient_id && ({IDENTITY})"
)
VERIFIED = (
    'formerly within 30m AgentCore::Action::"FhirTools___verifyPatientIdentity"::response{ '
    'eventResource: resource, input.patient_id: context.input.patient_id, output.status: "VERIFIED" }'
)


def actions_of(path: Path) -> list[str]:
    """Tools listed in an `// @actions:` header (one policy each), or [] for a single policy."""
    for line in path.read_text().splitlines():
        if line.strip().startswith("// @actions:"):
            return [a.strip() for a in line.split(":", 1)[1].split(",") if a.strip()]
    return []


def render(path: Path, gateway_arn: str, action: str = "") -> str:
    text = "\n".join(line for line in path.read_text().splitlines() if not line.strip().startswith("//"))
    text = text.replace("{{GATEWAY}}", f'AgentCore::Gateway::"{gateway_arn}"')
    text = text.replace("{{ACTION}}", f'AgentCore::Action::"{action}"')
    text = text.replace("{{IDENTITY}}", IDENTITY).replace("{{VERIFIED}}", VERIFIED)
    return " ".join(text.split())


def expand(gateway_arn: str) -> list[tuple[str, str]]:
    """(policy name, statement) for every .dw file, permits first."""
    policies = []
    for path in sorted(POLICY_DIR.glob("*.dw")):
        actions = actions_of(path)
        if actions:
            policies += [
                (f"{PREFIX}{path.stem.split('_')[0]}_{a.split('___')[-1]}", render(path, gateway_arn, a))
                for a in actions
            ]
        else:
            policies.append((PREFIX + path.stem, render(path, gateway_arn)))
    return sorted(policies, key=lambda p: (p[1].startswith("forbid"), p[0]))


def definition(statement: str) -> dict:
    # Dogwood (temporal) statements must use the `policy` wrapper; plain Cedar uses `cedar`.
    return {"policy" if "when temporal" in statement else "cedar": {"statement": statement}}


def statement_of(policy: dict) -> str:
    value = next(iter((policy.get("definition") or {}).values()), {})
    return value.get("statement", "")


def ensure_engine(ctrl, env: dict) -> tuple[str, str]:
    engine_id = env.get("policy_engine_id")
    if not engine_id:
        for page in ctrl.get_paginator("list_policy_engines").paginate():
            for engine in page.get("policyEngines", []):
                if engine["name"] == ENGINE_NAME:
                    engine_id = engine["policyEngineId"]
    if not engine_id:
        engine_id = ctrl.create_policy_engine(name=ENGINE_NAME, description="Healthcare voice agent Dogwood policies")[
            "policyEngineId"
        ]
        print(f"Created policy engine {engine_id}")
    engine = wait_ready(lambda: ctrl.get_policy_engine(policyEngineId=engine_id), "Policy engine", "ACTIVE")
    update_env(policy_engine_id=engine_id, policy_engine_arn=engine["policyEngineArn"])
    return engine_id, engine["policyEngineArn"]


def list_policies(ctrl, engine_id: str) -> dict:
    found = {}
    for page in ctrl.get_paginator("list_policies").paginate(policyEngineId=engine_id):
        found.update({p["name"]: p for p in page.get("policies", [])})
    return found


def reconcile_policies(ctrl, engine_id: str, gateway_arn: str) -> None:
    existing = list_policies(ctrl, engine_id)
    wanted = set()
    for name, statement in expand(gateway_arn):
        wanted.add(name)
        common = {"definition": definition(statement), "validationMode": "IGNORE_ALL_FINDINGS"}
        current = existing.get(name)
        if current is not None:
            full = ctrl.get_policy(policyEngineId=engine_id, policyId=current["policyId"])
            if statement_of(full) == statement and full["status"] == "ACTIVE":
                print(f"  unchanged {name}")
                continue
            if "FAILED" in full["status"]:
                ctrl.delete_policy(policyEngineId=engine_id, policyId=current["policyId"])
                wait_deleted(ctrl, engine_id, current["policyId"])
                current = None
        if current is None:
            policy_id = ctrl.create_policy(
                policyEngineId=engine_id, name=name, enforcementMode="ACTIVE", description=name, **common
            )["policyId"]
            action = "created"
        else:
            policy_id = current["policyId"]
            ctrl.update_policy(policyEngineId=engine_id, policyId=policy_id, enforcementMode="ACTIVE", **common)
            action = "updated"
        wait_policy(ctrl, engine_id, policy_id, name)
        print(f"  {action} {name}")
    for name, policy in existing.items():
        if name.startswith(PREFIX) and name not in wanted:
            ctrl.delete_policy(policyEngineId=engine_id, policyId=policy["policyId"])
            print(f"  deleted {name}")


def wait_policy(ctrl, engine_id: str, policy_id: str, name: str) -> None:
    for _ in range(60):
        policy = ctrl.get_policy(policyEngineId=engine_id, policyId=policy_id)
        if policy["status"] == "ACTIVE":
            return
        if "FAILED" in policy["status"]:
            reasons = " | ".join(r.split(" at line ")[0][:400] for r in policy.get("statusReasons", []))
            raise SystemExit(f"{name}: {policy['status']}: {reasons}")
        time.sleep(3)
    raise SystemExit(f"{name} did not become ACTIVE")


def wait_deleted(ctrl, engine_id: str, policy_id: str) -> None:
    for _ in range(60):
        try:
            ctrl.get_policy(policyEngineId=engine_id, policyId=policy_id)
        except ctrl.exceptions.ResourceNotFoundException:
            return
        time.sleep(3)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["ENFORCE", "LOG_ONLY"], default="ENFORCE")
    parser.add_argument("--print", action="store_true", help="print the rendered statements and exit")
    args = parser.parse_args()
    env = load_env()
    if args.print:
        for name, statement in expand(env["gateway_arn"]):
            print(f"-- {name}\n{statement}\n")
        return
    ctrl = session().client("bedrock-agentcore-control")
    engine_id, engine_arn = ensure_engine(ctrl, env)
    print("Policies")
    reconcile_policies(ctrl, engine_id, env["gateway_arn"])
    ctrl.update_gateway(gatewayIdentifier=env["gateway_id"], **gateway_params(env, engine_arn, args.mode))
    wait_ready(lambda: ctrl.get_gateway(gatewayIdentifier=env["gateway_id"]), "Gateway")
    # Give the gateway a moment to pick up the engine before callers rely on it.
    time.sleep(10)
    print(f"Policy engine {engine_id} attached to {env['gateway_id']} in {args.mode} mode")


if __name__ == "__main__":
    main()
