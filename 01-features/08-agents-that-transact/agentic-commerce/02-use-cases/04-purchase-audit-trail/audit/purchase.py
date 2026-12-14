"""Audit one purchase: start from a payment intent ID and print every piece of evidence, in time order.

It reads, and never changes:
1. the controlled commerce tool Lambda's log line for the intent (buyer, Runtime session, cart, amount);
2. the intent itself (GetPaymentIntent): status, approval, connector, and the PSP or wallet references;
3. AgentCore Payments vended logs: every status and buyer approval change;
4. the Runtime trace for the session, and the Policy decisions (AuthorizeAction spans) in it.

    python -m audit.purchase <payment-intent-id> [--days 7]
"""

import argparse
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass, field

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

from audit import settings as settings_mod
from audit.settings import Settings, SettingsError

INTENT_ID_RE = re.compile(r"^payment-intent-[A-Za-z0-9_-]{1,64}$")
SPANS_LOG_GROUP = "aws/spans"
# FilterLogEvents pages through the time range, so a sparse log group can return many empty pages before a
# match. Every page is read; this cap only stops a runaway read, and reaching it is an error, so a timeline is
# never silently incomplete.
MAX_PAGES = 1000
TRACE_WINDOW_MS = 15 * 60 * 1000
_KV = re.compile(r"(\w+)=([^\s\"',}]+)")


@dataclass
class Event:
    ts: int
    layer: str
    what: str
    detail: dict = field(default_factory=dict)


def _utc(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d %H:%M:%S")


def _json_in(message: str) -> dict | None:
    start = (message or "").find("{")
    if start < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(message[start:])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _filter(logs, group: str, pattern: str, start_ms: int, end_ms: int) -> list[dict]:
    events, token = [], None
    for _ in range(MAX_PAGES):
        kwargs = {"logGroupName": group, "filterPattern": pattern, "startTime": start_ms, "endTime": end_ms}
        if token:
            kwargs["nextToken"] = token
        try:
            r = logs.filter_log_events(**kwargs)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return []
            raise
        events += r.get("events") or []
        token = r.get("nextToken")
        if not token:
            return sorted(events, key=lambda e: e.get("timestamp", 0))
    raise SettingsError(f"{group}: still more results after {MAX_PAGES} pages; use a smaller --days")


def tool_lines(logs, s: Settings, intent_id: str, start_ms: int, end_ms: int) -> list[Event]:
    out = []
    for e in _filter(logs, s.tool_log_group, f'"{intent_id}"', start_ms, end_ms):
        line = _json_in(e.get("message", ""))
        if not line or line.get("paymentIntentId") != intent_id:
            continue
        detail = {
            k: line.get(k)
            for k in ("buyerId", "sessionId", "cartId", "amount", "currency", "status", "paymentsRequestId")
            if line.get(k) is not None
        }
        if line.get("lineItems"):
            detail["lineItems"] = [
                f"{x.get('sku')} x {x.get('quantity')} at {x.get('unitPrice')}" for x in line["lineItems"]
            ]
        out.append(Event(e["timestamp"], "Backend (tool Lambda)", f"{line.get('event', 'checkout')}", detail))
    return out


def payments_logs(logs, s: Settings, intent_id: str, start_ms: int, end_ms: int) -> list[Event]:
    out = []
    for e in _filter(logs, s.payments_log_group, f'"{intent_id}"', start_ms, end_ms):
        kv = dict(_KV.findall(e.get("message", "")))
        if kv.get("paymentIntentId") != intent_id:
            continue
        status = kv.get("paymentIntentStatus") or kv.get("buyerApprovalStatus") or "?"
        out.append(
            Event(
                e["timestamp"],
                "AgentCore Payments",
                f"{kv.get('operation', '?')} -> {status}",
                {k: kv[k] for k in ("captureStrategy",) if k in kv},
            )
        )
    return out


def traces_for_session(logs, session_id: str, start_ms: int, end_ms: int) -> set[str]:
    traces = set()
    for e in _filter(logs, SPANS_LOG_GROUP, f'"{session_id}"', start_ms, end_ms):
        span = _json_in(e.get("message", ""))
        if span and span.get("traceId"):
            traces.add(span["traceId"])
    return traces


def policy_decisions(logs, traces: set[str], start_ms: int, end_ms: int) -> list[Event]:
    out = []
    for e in _filter(logs, SPANS_LOG_GROUP, '"AuthorizeAction"', start_ms, end_ms):
        span = _json_in(e.get("message", ""))
        if not span or span.get("traceId") not in traces:
            continue
        attrs = span.get("attributes") or {}
        decision = attrs.get("aws.agentcore.policy.authorization_decision")
        if not decision:
            continue  # PartiallyAuthorizeActions: the gateway filtering tools/list, not a tool call decision
        decision = str(decision)
        detail = {"traceId": span["traceId"]}
        policies = _policy_names(attrs.get("aws.agentcore.policy.determining_policies"))
        if policies:
            detail["by"] = ", ".join(policies)
        out.append(Event(e["timestamp"], "AgentCore Policy", decision, detail))
    return out


def _policy_names(value) -> list[str]:
    """Cedar policy names from the determining_policies attribute, without the service's ID suffix
    (`cccart_permit_checkout-j6x82zkuzg` -> `cccart_permit_checkout`)."""
    if isinstance(value, str):
        value = re.findall(r"[A-Za-z][A-Za-z0-9_]*-[A-Za-z0-9_]{10}", value)
    names = []
    for item in value or []:
        name = str(item).rsplit("-", 1)[0] if "-" in str(item) else str(item)
        if name and name not in names:
            names.append(name)
    return names


def intent_now(s: Settings, intent_id: str, user_id: str) -> dict:
    client = boto3.Session(region_name=s.region).client(
        "bedrock-agentcore", config=BotoConfig(retries={"mode": "standard", "max_attempts": 5})
    )
    pi = client.get_payment_intent(paymentManagerArn=s.payment_manager_arn, paymentIntentId=intent_id, userId=user_id)[
        "paymentIntent"
    ]
    keep = (
        "status",
        "buyerApprovalStatus",
        "captureStrategy",
        "paymentConnectorId",
        "partnerIntentReference",
        "partnerAuthorizationReference",
    )
    out = {k: pi[k] for k in keep if pi.get(k)}
    for k in ("authorizedAmount", "capturedAmount"):
        if pi.get(k):
            out[k] = f"{pi[k].get('value')} {pi[k].get('currency')}"
    return out


def audit(s: Settings, intent_id: str, days: int, logs=None, now_ms: int | None = None, get_intent=intent_now) -> dict:
    logs = logs or boto3.Session(region_name=s.region).client(
        "logs", config=BotoConfig(retries={"mode": "standard", "max_attempts": 5})
    )
    now_ms = now_ms or int(dt.datetime.now(dt.UTC).timestamp() * 1000)
    start_ms = now_ms - days * 24 * 3600 * 1000
    events = tool_lines(logs, s, intent_id, start_ms, now_ms)
    created = next((e for e in events if e.detail.get("buyerId")), None)
    if created is None:
        raise SettingsError(
            f"no tool Lambda line names {intent_id} in the last {days} days: check the ID or use --days"
        )
    buyer, session = created.detail["buyerId"], created.detail.get("sessionId")
    events += payments_logs(logs, s, intent_id, created.ts - TRACE_WINDOW_MS, now_ms)
    traces = set()
    if session:
        window = (created.ts - TRACE_WINDOW_MS, created.ts + TRACE_WINDOW_MS)
        traces = traces_for_session(logs, session, *window)
        events += policy_decisions(logs, traces, *window)
    events.sort(key=lambda e: e.ts)
    return {
        "intentId": intent_id,
        "buyerId": buyer,
        "sessionId": session,
        "traceIds": sorted(traces),
        "now": get_intent(s, intent_id, buyer),
        "timeline": events,
    }


def render(result: dict) -> str:
    lines = [
        f"Purchase {result['intentId']}",
        f"  buyer {result['buyerId']}, Runtime session {result['sessionId'] or '?'}",
        f"  Runtime trace(s): {', '.join(result['traceIds']) or 'none found (Transaction Search on?)'}",
        "  Now: " + ", ".join(f"{k} {v}" for k, v in result["now"].items()),
        "",
        "Timeline (UTC):",
    ]
    for e in result["timeline"]:
        extra = ", ".join(f"{k} {v}" for k, v in e.detail.items() if k not in ("traceId",))
        lines.append(f"  {_utc(e.ts)}  {e.layer:<22} {e.what}" + (f"  ({extra})" if extra else ""))
    if not any(e.layer == "AgentCore Payments" for e in result["timeline"]):
        lines.append("  (no AgentCore Payments vended logs: run `./observability.sh on`, then wait up to 10 minutes)")
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="./audit.sh", description="Audit one purchase by its payment intent ID.")
    p.add_argument("intent_id")
    p.add_argument("--days", type=int, default=7, help="how far back to look for the purchase (default 7)")
    args = p.parse_args(argv)
    if not INTENT_ID_RE.fullmatch(args.intent_id) or not 1 <= args.days <= 30:
        print("give a payment intent ID (payment-intent-...) and --days from 1 to 30", file=sys.stderr)
        return 2
    try:
        print(render(audit(settings_mod.load(), args.intent_id, args.days)))
        return 0
    except SettingsError as e:
        print(str(e), file=sys.stderr)
        return 2
    except ClientError as e:
        meta = e.response.get("ResponseMetadata", {})
        code = e.response.get("Error", {}).get("Code", "error")
        print(f"{e.operation_name} failed: {code} (request {meta.get('RequestId')})", file=sys.stderr)
        return 1
    except BotoCoreError as e:
        print(f"an AWS call failed before AWS answered ({type(e).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
