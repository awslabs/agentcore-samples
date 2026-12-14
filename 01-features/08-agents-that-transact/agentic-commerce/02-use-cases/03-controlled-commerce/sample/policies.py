"""Render the Cedar templates in policies/ and apply them with the AgentCore SDK.

Order comes from the numeric file prefix: the three permits are ACTIVE before any forbid is
created or updated. Cedar checks only the values the agent sends in one call
(`item_id`, `quantity`, `expected_total`), never real prices: the backend prices the cart and has
the final say. The allowed-item list and the per-item quantity caps come from
`policy.item_quantity_caps`, the cart cap on `expected_total` from `policy.cart_limit_usd`. Names are `<project>_<stem>`, checked against the CreatePolicy
name pattern. `create_or_get_policy` waits for ACTIVE itself and never changes an existing
statement, so a changed statement is sent with `update_policy` and then polled.

    python -m sample.policies render   # write build/policies/*.cedar
    python -m sample.policies apply    # render, then create or update in order
"""

import argparse
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from sample import awslog
from sample.config import MAX_ITEM_CAP, SKU_RE
from sample.errors import Fatal
from sample.names import PATTERNS
from sample.redact import redact_text

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = SAMPLE_ROOT / "policies"
VALIDATION_MODE = "FAIL_ON_ANY_FINDINGS"
FAILED = ("CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED")
POLL_INTERVAL_S = 5
POLL_TIMEOUT_S = 120
_FILE = re.compile(r"^(\d+)_([a-z][a-z0-9_]*)\.cedar$")
_PLACEHOLDER = re.compile(r"\{[A-Z_]+\}")
OVERLY_RESTRICTIVE_HINT = (
    "see docs/troubleshooting.md, 'Overly Restrictive'; the policy was not deleted, fix it and rerun ./setup.sh"
)


@dataclass(frozen=True)
class Rendered:
    name: str
    statement: str
    order: int
    file: str


def assumed_role_identity(role_arn: str) -> str:
    """The Cedar principal.id form of a role: the STS assumed-role ARN without a session name."""
    parts = role_arn.split(":")
    if len(parts) != 6 or not parts[5].startswith("role/"):
        raise Fatal(2, "agent role ARN in state is not an IAM role ARN; rerun ./setup.sh")
    return ":".join(["arn", parts[1], "sts", "", parts[4], "assumed-role/" + parts[5].rsplit("/", 1)[-1]])


def agent_match(role_arn: str, mode: str = "exact") -> str:
    """`== "<identity>"`, or the fallback `like "<identity>/*"` if the session name is present."""
    identity = assumed_role_identity(role_arn)
    return f'like "{identity}/*"' if mode == "like" else f'== "{identity}"'


def _value(name: str, value: str) -> str:
    if not value or any(c in value for c in '"\\\n{}'):
        raise Fatal(2, f"policy value {name} is empty or has characters Cedar text cannot hold")
    return value


def _checked_caps(caps: dict) -> list[tuple[str, int]]:
    """Re-assert what config validation checked, so a SKU or cap rendered by code is always safe Cedar text."""
    if not isinstance(caps, dict) or not caps:
        raise Fatal(2, "policy.item_quantity_caps is empty; at least one item must be allowed")
    out = []
    for sku, cap in sorted(caps.items()):
        if not isinstance(sku, str) or not re.fullmatch(SKU_RE, sku):
            raise Fatal(2, "policy.item_quantity_caps: a key is not a SKU Cedar text can hold")
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= MAX_ITEM_CAP:
            raise Fatal(
                2, f"policy.item_quantity_caps: the cap for {sku} must be a whole number from 1 to {MAX_ITEM_CAP}"
            )
        out.append((sku, cap))
    return out


def allowed_items(caps: dict) -> str:
    """`"BASE-CAMP-KIT", "TRAIL-TENT"`: the Cedar set members for the allowed-item forbid, sorted by SKU."""
    return ", ".join(f'"{sku}"' for sku, _ in _checked_caps(caps))


def quantity_conditions(caps: dict) -> str:
    """One `||` chain: a call is forbidden when its quantity is over that item's cap."""
    return " || ".join(
        f'(context.input.item_id == "{sku}" && context.input.quantity > {cap})' for sku, cap in _checked_caps(caps)
    )


def render(cfg, state, templates: Path = TEMPLATES) -> list[Rendered]:
    """Fill the placeholders from config and state. Exit 2 on a bad name or a leftover placeholder."""
    gateway = (state.get("gateway") or {}).get("arn", "")
    role = (state.get("agent_role") or {}).get("arn", "")
    if not gateway or not role:
        raise Fatal(2, "no gateway or agent role is recorded in state; run ./setup.sh first")
    values = {
        "{GATEWAY_ARN}": _value("GATEWAY_ARN", gateway),
        "{AGENT_MATCH}": agent_match(role, state.data.get("principalMatch", "exact")),
        "{CART_LIMIT_USD}": _value("CART_LIMIT_USD", cfg.cart_limit_usd),
        # Built by code from validated SKUs and integers, not through _value (which refuses the quotes).
        "{ALLOWED_ITEMS}": allowed_items(cfg.item_quantity_caps),
        "{QUANTITY_CAP_CONDITIONS}": quantity_conditions(cfg.item_quantity_caps),
    }
    out = []
    for path in sorted(templates.glob("*.cedar")):
        m = _FILE.match(path.name)
        if not m:
            raise Fatal(2, f"{path.name}: policy files must be named <number>_<stem>.cedar")
        text = path.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace(key, value)
        left = _PLACEHOLDER.findall(text)
        if left:
            raise Fatal(2, f"{path.name}: placeholder {left[0]} was not filled")
        name = f"{cfg.project}_{m.group(2)}"
        if not re.fullmatch(PATTERNS["policy"], name):
            raise Fatal(2, f"{path.name}: policy name {name} does not match {PATTERNS['policy']}")
        out.append(Rendered(name=name, statement=text, order=int(m.group(1)), file=path.name))
    if not out:
        raise Fatal(2, f"no policy templates found in {templates}")
    return sorted(out, key=lambda r: r.order)


def write(rendered: list[Rendered], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in rendered:
        (out_dir / r.file).write_text(r.statement, encoding="utf-8")


def _normal(statement: str) -> str:
    return "\n".join(line.rstrip() for line in statement.replace("\r\n", "\n").strip().split("\n"))


def _definition(statement: str) -> dict:
    return {"cedar": {"statement": statement}}


def _wait_active(client, engine_id: str, policy_id: str, name: str, sleep, interval_s, timeout_s) -> dict:
    waited = 0
    while True:
        policy = client.get_policy(policyEngineId=engine_id, policyId=policy_id)
        status = policy.get("status")
        if status == "ACTIVE":
            return policy
        if status in FAILED:
            reasons = "; ".join(str(r) for r in policy.get("statusReasons") or []) or "no reason given"
            raise Fatal(1, f"policy {name} reached {status}: {reasons}; {OVERLY_RESTRICTIVE_HINT}")
        if waited >= timeout_s:
            raise Fatal(
                1, f"policy {name} is not ACTIVE after {timeout_s} s (status {status}); {OVERLY_RESTRICTIVE_HINT}"
            )
        sleep(interval_s)
        waited += interval_s


def _client_error_message(name: str, step: str, e: ClientError) -> str:
    """One readable line for a policy API error: the code and a redacted, shortened message."""
    err = e.response.get("Error", {})
    message = redact_text(str(err.get("Message", "")))[:200]
    return f"policy {name}: {step} failed: {err.get('Code', 'ClientError')}" + (f": {message}" if message else "")


def apply(
    client,
    engine_id: str,
    rendered: list[Rendered],
    *,
    record=None,
    sleep=time.sleep,
    interval_s: int = POLL_INTERVAL_S,
    timeout_s: int = POLL_TIMEOUT_S,
) -> list[dict]:
    """Create or update each policy in file order. `record(entry)` runs before the next file starts."""
    applied = []
    for r in sorted(rendered, key=lambda x: x.order):
        try:
            policy = client.create_or_get_policy(
                policy_engine_id=engine_id,
                name=r.name,
                definition=_definition(r.statement),
                validation_mode=VALIDATION_MODE,
            )
        except (RuntimeError, TimeoutError) as e:
            raise Fatal(1, f"policy {r.name} did not become ACTIVE ({e}); {OVERLY_RESTRICTIVE_HINT}") from None
        except ClientError as e:
            raise Fatal(1, _client_error_message(r.name, "create", e)) from None
        except BotoCoreError as e:
            raise Fatal(
                1, f"policy {r.name}: create failed: {type(e).__name__}; rerunning ./setup.sh is safe"
            ) from None
        current = ((policy.get("definition") or {}).get("cedar") or {}).get("statement", "")
        action = "unchanged"
        if _normal(current) != _normal(r.statement):
            try:
                client.update_policy(
                    policyEngineId=engine_id,
                    policyId=policy["policyId"],
                    definition=_definition(r.statement),
                    validationMode=VALIDATION_MODE,
                )
                policy = _wait_active(client, engine_id, policy["policyId"], r.name, sleep, interval_s, timeout_s)
            except ClientError as e:
                raise Fatal(1, _client_error_message(r.name, "update", e)) from None
            except BotoCoreError as e:
                raise Fatal(
                    1, f"policy {r.name}: update failed: {type(e).__name__}; rerunning ./setup.sh is safe"
                ) from None
            action = "updated"
        entry = {"name": r.name, "policyId": policy["policyId"], "order": r.order, "action": action}
        if record is not None:
            record(entry)
        applied.append(entry)
    return applied


def delete_all(client, engine_id: str, recorded: list[dict]) -> tuple[list[str], list[tuple[str, str]]]:
    """Delete recorded policies, forbid first (highest order first). Returns (deleted, not_deleted)."""
    deleted, not_deleted = [], []
    for entry in sorted(recorded, key=lambda e: e.get("order", 0), reverse=True):
        try:
            client.delete_policy_and_wait(policyEngineId=engine_id, policyId=entry["policyId"])
            deleted.append(entry["name"])
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code == "ResourceNotFoundException":
                deleted.append(entry["name"])
            else:
                not_deleted.append((entry["name"], code or "error"))
        except (RuntimeError, TimeoutError, BotoCoreError) as e:
            not_deleted.append((entry["name"], type(e).__name__))
    return deleted, not_deleted


def make_client(cfg):
    """SDK PolicyEngineClient for the configured region (its default region is fixed, so always pass one)."""
    from bedrock_agentcore.policy import PolicyEngineClient

    client = PolicyEngineClient(region_name=cfg.region)
    awslog.install(client.cp_client)
    return client


def main(argv=None) -> int:
    from sample import config as config_mod
    from sample import logfile
    from sample.state import State

    parser = argparse.ArgumentParser(description="Render or apply the sample's Cedar policies")
    parser.add_argument("command", choices=("render", "apply"))
    parser.add_argument("--config", default=str(SAMPLE_ROOT / "config.yaml"))
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    args = parser.parse_args(argv)
    try:
        cfg = config_mod.load(args.config)
        state = State(args.state)
        rendered = render(cfg, state)
        write(rendered, SAMPLE_ROOT / "build" / "policies")
        if args.command == "apply":
            engine = (state.get("policy_engine") or {}).get("id")
            if not engine:
                raise Fatal(2, "no policy engine is recorded in state; run ./setup.sh")
            logfile.configure("policies")
            existing = {p["name"]: p for p in (state.get("policies") or {}).get("items", [])}

            def record(entry):
                existing[entry["name"]] = entry
                state.record("policies", items=sorted(existing.values(), key=lambda e: e["order"]))

            for entry in apply(make_client(cfg), engine, rendered, record=record):
                print(f"policy {entry['name']}: {entry['action']}, ACTIVE")
        else:
            print(f"rendered {len(rendered)} policies into build/policies/")
        return 0
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
