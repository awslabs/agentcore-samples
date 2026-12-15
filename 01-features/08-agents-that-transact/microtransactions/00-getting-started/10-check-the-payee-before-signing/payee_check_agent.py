"""
Check the Payee Before Signing — Strands

AgentCore payments bounds what a session can spend (`maxSpendAmount`). It does not look at whom a
402 asks the agent to pay, or how much a single call asks for. `pre_sign_policy` is the hook for
that: the plugin calls it with the 402 at the signing chokepoint, and signs only if it returns
exactly True.

This tutorial composes two policies:

    1. A per-call cap you own        reads the amount from the 402 (x402 v1, v2 or MPP)
    2. A public delivery record      refuses a payee that kept payments and returned nothing usable,
                                     or an endpoint graded below a letter you choose (teppi-client)

    Agent (Strands + http_request)
      │
      ├─► http_request GET <paid url>  ─► HTTP 402
      │
      │   AgentCorePaymentsPlugin
      │      └─► pre_sign_policy(402)
      │            ├─ per-call cap ........ False ─► PaymentError, nothing signed
      │            └─ delivery record ..... False ─► PaymentError, nothing signed
      │      └─► ProcessPayment ─► budget check ─► sign ─► retry with proof
      │
      └─► 200 OK

Usage:
    python payee_check_agent.py --policy-only     # no AWS, no wallet, nothing signed
    python payee_check_agent.py --policy-only --url https://some-seller.example/paid
    python payee_check_agent.py                   # full run on Base Sepolia (Tutorial 00 .env)

Prerequisites (full run only):
    - Tutorial 00 completed (.env has manager ARN, connector, instrument)
    - Wallet funded with testnet USDC from https://faucet.circle.com/
    - pip install -r requirements.txt
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from decimal import Decimal

from teppi_client import pre_sign_policy, terms_of

# The same testnet endpoint Tutorial 01 pays.
DEMO_URL = "https://x402-test.genesisblock.ai/api/weather"

# Payees the public record refuses, one per line (no key, no account).
REFUSED_LIST = "https://api.teppi.xyz/v1/policy/payouts?format=plain"

# USDC has 6 decimals on every network these tutorials use.
USDC_DECIMALS = 6


# ── The two policies ──────────────────────────────────────────────────────────


def per_call_cap(max_usd: str):
    """Refuse any requirement in the 402 asking more than max_usd, or naming no amount."""
    limit = Decimal(max_usd) * (10**USDC_DECIMALS)

    def policy(payment_required) -> bool:
        terms = terms_of(payment_required)
        if not terms:
            print("   ✗ cap: the 402 names nothing to pay")
            return False
        for term in terms:
            if term.amount is None or Decimal(term.amount) > limit:
                shown = "no amount" if term.amount is None else f"{Decimal(term.amount) / 10**USDC_DECIMALS} USD"
                print(f"   ✗ cap: asks {shown}, over the {max_usd} USD per-call cap")
                return False
        return True

    return policy


def record_check(min_band: str):
    """Refuse a payee or endpoint the public delivery record refuses (teppi-client)."""

    def say(url: str, because: str) -> None:
        print(f"   ✗ record: {because}")

    # unrated="allow": an endpoint nobody has paid and checked yet is unknown, not bad.
    # when_unreachable="allow": an outage of the record never blocks the agent. Set either to
    # "refuse" for a stricter posture.
    return pre_sign_policy(min_band=min_band, unrated="allow", when_unreachable="allow", on_refuse=say)


def both(*policies):
    """Sign only when every policy returns exactly True."""

    def policy(payment_required) -> bool:
        return all(p(payment_required) is True for p in policies)

    return policy


# ── Part 1: run the policy against real 402s, nothing signed ──────────────────


def fetch_402(url: str):
    """GET a url and return the 402 in the shape the plugin hands pre_sign_policy."""
    req = urllib.request.Request(url, headers={"user-agent": "agentcore-samples/payee-check"})
    try:
        with urllib.request.urlopen(req, timeout=20):
            return None
    except urllib.error.HTTPError as err:
        if err.code != 402:
            return None
        raw = err.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
        return {"statusCode": 402, "headers": dict(err.headers), "body": body}


def refused_payee_402():
    """A 402 that pays the first address on the record's refusal list, built locally."""
    req = urllib.request.Request(REFUSED_LIST, headers={"user-agent": "agentcore-samples/payee-check"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        evm = [line.strip() for line in resp.read().decode().splitlines() if line.startswith("0x")]
    if not evm:
        return None, None
    doc = {
        "x402Version": 2,
        "resource": {"url": "https://example.com/paid"},
        "accepts": [
            {
                "scheme": "exact",
                "network": "eip155:8453",
                "amount": "1000",
                "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "payTo": evm[0],
            }
        ],
    }
    header = base64.b64encode(json.dumps(doc).encode()).decode()
    return evm[0], {"statusCode": 402, "headers": {"PAYMENT-REQUIRED": header}, "body": {}}


def policy_only(policy, urls) -> None:
    print("\n── Part 1: pre_sign_policy against real 402s (nothing is signed) ──")
    for url in [DEMO_URL, *urls]:
        print(f"\n▶ {url}")
        payment_required = fetch_402(url)
        if payment_required is None:
            print("   (no 402 from a plain GET; try a url that answers 402)")
            continue
        print("   → sign" if policy(payment_required) is True else "   → blocked before signing")

    payee, payment_required = refused_payee_402()
    if payment_required is not None:
        print(f"\n▶ a locally built 402 paying {payee} (on the record's refusal list)")
        print("   → sign" if policy(payment_required) is True else "   → blocked before signing")


# ── Part 2: the same policy inside a paying Strands agent ─────────────────────


def agent_run(policy, cap_usd: str, min_band: str) -> None:
    import boto3
    from dotenv import load_dotenv

    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from utils import client_token, load_tutorial_env, print_summary

    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)
    print(f"Authenticated as: {boto3.Session().client('sts').get_caller_identity()['Arn']}")

    config = load_tutorial_env()
    network = os.environ.get("NETWORK", "ETHEREUM")
    prefs = ["eip155:84532", "base-sepolia"] if network == "ETHEREUM" else ["solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"]
    print_summary(
        "Loaded from .env",
        payment_manager_arn=config["payment_manager_arn"],
        instrument_id=config["instrument_id"],
        per_call_cap_usd=cap_usd,
        min_band=min_band,
    )

    from bedrock_agentcore.payments import PaymentManager
    from bedrock_agentcore.payments.integrations.strands import (
        AgentCorePaymentsPlugin,
        AgentCorePaymentsPluginConfig,
    )
    from strands import Agent
    from strands.models import BedrockModel
    from strands_tools import http_request

    manager = PaymentManager(payment_manager_arn=config["payment_manager_arn"], region_name=config["region"])
    session_id = manager.create_payment_session(
        user_id=config["user_id"],
        limits={"maxSpendAmount": {"value": "1.00", "currency": "USD"}},
        expiry_time_in_minutes=60,
        client_token=client_token(),
    )["paymentSessionId"]

    def make_agent(signing_policy):
        plugin = AgentCorePaymentsPlugin(
            config=AgentCorePaymentsPluginConfig(
                payment_manager_arn=config["payment_manager_arn"],
                user_id=config["user_id"],
                payment_instrument_id=config["instrument_id"],
                payment_session_id=session_id,
                region=config["region"],
                network_preferences_config=prefs,
                pre_sign_policy=signing_policy,
            )
        )
        return Agent(
            model=BedrockModel(model_id="us.anthropic.claude-sonnet-4-6", streaming=True),
            tools=[http_request],
            plugins=[plugin],
            system_prompt=(
                "You access paid APIs with the http_request tool. Payments are handled automatically. "
                "If a payment is blocked, report the reason and stop; never try another URL."
            ),
        )

    prompt = f"Access this paid weather API and report what you get back and what it cost: {DEMO_URL}"

    print("\n── Part 2a: the policy allows the payment ──")
    result = make_agent(policy)(prompt)
    print(result.message)

    print("\n── Part 2b: a per-call cap below the price blocks the same payment before signing ──")
    result = make_agent(both(per_call_cap("0.000001"), record_check(min_band)))(prompt)
    blocked = getattr(result, "stop_reason", None) == "interrupt" or getattr(result, "interrupts", None)
    print("Blocked before signing, as expected." if blocked else result.message)

    print("\nSession spend (only Part 2a should appear):")
    print(
        json.dumps(
            manager.get_payment_session(user_id=config["user_id"], payment_session_id=session_id), indent=2, default=str
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--policy-only", action="store_true", help="run the policy on live 402s; no AWS, nothing signed"
    )
    parser.add_argument("--url", action="append", default=[], help="another paid url to check (repeatable)")
    parser.add_argument("--max-usd", default="0.05", help="per-call cap in USD (default 0.05)")
    parser.add_argument("--min-band", default="C", help="lowest paid letter to pay (A to F, default C)")
    args = parser.parse_args()

    policy = both(per_call_cap(args.max_usd), record_check(args.min_band))
    if args.policy_only:
        policy_only(policy, args.url)
    else:
        agent_run(policy, args.max_usd, args.min_band)


if __name__ == "__main__":
    main()
