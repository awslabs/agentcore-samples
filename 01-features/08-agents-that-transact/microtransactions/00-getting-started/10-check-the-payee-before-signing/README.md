# Tutorial 10 — Check the Payee Before Signing

| Information         | Details                                                                  |
|:--------------------|:-------------------------------------------------------------------------|
| Tutorial type       | Conversational                                                           |
| Agent type          | Single, payment-enabled                                                  |
| Agentic Framework   | Strands Agents                                                           |
| LLM model           | Anthropic Claude Sonnet 4.6 (`us.anthropic.claude-sonnet-4-6`)           |
| Components          | `AgentCorePaymentsPlugin`, `pre_sign_policy`, sessions, x402 endpoints   |
| SDK requirement     | `bedrock-agentcore>=1.25.2`                                              |
| Example complexity  | Easy                                                                     |

> **Reads** the shared `.env` from Tutorial 00 (`PAYMENT_MANAGER_ARN`, `USER_ID`, `INSTRUMENT_ID`;
> `NETWORK` optional). **Does** run a local Strands agent whose payments pass through a
> `pre_sign_policy` that checks each 402's payee and amount before anything is signed. Part 1 needs no
> AWS account and signs nothing.
> → [How the pieces fit together](../README.md#cli-vs-sdk)

## Overview

A payment session's `maxSpendAmount` bounds how much an agent can spend in total. It says nothing about
**whom** a 402 asks the agent to pay, or **how much one call** asks for. An agent that browses, or that
picks tools from a large catalog such as the Coinbase Bazaar in
[Tutorial 04](../04-agent-with-coinbase-bazaar-via-gateway/), will meet 402s from sellers you have never
looked at.

`AgentCorePaymentsPluginConfig.pre_sign_policy` is the hook for that decision. The Strands plugin and
the LangGraph middleware both call it at the signing chokepoint, on every detection path, with the 402
as `{"statusCode", "headers", "body"}`. The payment is signed only if the policy returns exactly `True`;
anything else, including an exception, blocks it before `ProcessPayment` is called.

This tutorial composes two policies:

| Policy | What it reads | Blocks |
|---|---|---|
| **Per-call cap** (yours) | the amount in every requirement of the 402 | a call asking more than `--max-usd`, or naming no amount |
| **Delivery record** ([`teppi-client`](https://pypi.org/project/teppi-client/)) | `payTo` and the resource url | a payee whose earlier paid calls settled with nothing usable back, an endpoint graded below `--min-band`, an amount over five times what the endpoint last asked |

Where `payTo` and the amount live depends on the protocol: x402 v1 puts them in the body, x402 v2 in a
base64 `PAYMENT-REQUIRED` header, MPP in a base64url `WWW-Authenticate` challenge. A policy that reads
only `body["accepts"]` fail-closes every v2 and MPP payment. `teppi_client.terms_of()` reads all of them
the same way, and the cap in this tutorial uses it.

The record is public and free to query, with no key. Each grade is computed from calls the record paid
for at the listed price, each with its settlement transaction, so the reason printed for a refusal can
be checked independently at `https://api.teppi.xyz/v1/check?url=<url>`. An endpoint nobody has paid
and checked yet is **unrated**, which is not the same as bad: this tutorial pays unrated endpoints
(`unrated="allow"`), and an outage of the record never blocks the agent (`when_unreachable="allow"`).
Set either to `"refuse"` for a stricter posture.

> **Third-party services.** This tutorial queries a third-party delivery record (Teppi) and pays a
> third-party testnet endpoint. AWS does not control these services and makes no representation about
> their availability, accuracy, or terms of use. Any policy, including a list you maintain yourself,
> can be dropped into `pre_sign_policy` the same way.

> **Testnet only.** Part 2 pays Base Sepolia (network `ETHEREUM`) or Solana Devnet (network `SOLANA`)
> with free USDC from [faucet.circle.com](https://faucet.circle.com/). Part 1 pays nothing.

> **Supported regions:** `us-east-1`, `us-west-2`, `eu-central-1`, `ap-southeast-2`.

## Architecture

```
Agent (Strands + http_request tool)
  │
  ├─► http_request GET <paid url> ─► HTTP 402
  │
  │   AgentCorePaymentsPlugin
  │     └─► pre_sign_policy(402)
  │           ├─ per-call cap ..... not True ─► PaymentError, nothing signed
  │           └─ delivery record .. not True ─► PaymentError, nothing signed
  │     └─► ProcessPayment ─► session budget check ─► sign ─► retry with proof
  │
  └─► 200 OK
```

The policy runs in your process, before the AgentCore payments service is asked to sign, so a blocked
payment never reaches `ProcessPayment` and never touches the session budget.

## Prerequisites

- **Part 1:** Python 3.10+ and `pip install teppi-client`. No AWS account, wallet, or `.env`.
- **Part 2:**
  - **Tutorial 00 completed**: the shared `.env` one directory up contains `PAYMENT_MANAGER_ARN`,
    `USER_ID` and `INSTRUMENT_ID`, with delegated signing granted for the wallet.
  - Wallet funded with testnet USDC from [faucet.circle.com](https://faucet.circle.com/).
  - AWS credentials configured (`aws sts get-caller-identity`) and Bedrock model access to Claude
    Sonnet 4.6.
  - `pip install -r requirements.txt`

## Walkthrough

### Step 1 — Run the policy against real 402s (nothing is signed)

```bash
python payee_check_agent.py --policy-only
```

The script GETs the testnet endpoint from Tutorial 01, hands its 402 to the policy exactly as the plugin
would, and prints the decision. It then builds a 402 locally that pays the first address on the
record's public refusal list (`https://api.teppi.xyz/v1/policy/payouts?format=plain`) and shows it
blocked:

```
▶ https://x402-test.genesisblock.ai/api/weather
   → sign

▶ a locally built 402 paying 0x589a…43d8 (on the record's refusal list)
   ✗ record: 0x589a…43d8 kept payments for nothing usable
   → blocked before signing
```

Check any paid url you are considering (only its 402 is read; nothing is paid):

```bash
python payee_check_agent.py --policy-only --url https://seller.example/v1/paid --min-band B
```

### Step 2 — Run the agent with the policy (testnet)

```bash
python payee_check_agent.py
```

- **Part 2a** creates a $1.00 session, attaches `pre_sign_policy`, and asks the agent to pay the weather
  endpoint. The policy returns `True`, the plugin calls `ProcessPayment`, and the agent reports the data.
- **Part 2b** asks for the same endpoint with a per-call cap of $0.000001. The policy returns `False`,
  the plugin raises `PaymentError("pre_sign_policy blocked the payment before signing ...")`, and the
  agent run ends in an interrupt with nothing signed.
- The script prints the session at the end: only Part 2a's payment appears.

### Step 3 — Use your own policy

`pre_sign_policy` takes any synchronous callable. Compose your own checks with the record, or replace it:

```python
from teppi_client import pre_sign_policy, terms_of

ALLOWED = {"0xYourKnownSeller..."}


def allowlist(payment_required) -> bool:
    return all(t.pay_to in ALLOWED for t in terms_of(payment_required))


record = pre_sign_policy(min_band="B")

AgentCorePaymentsPluginConfig(
    ...,
    pre_sign_policy=lambda req: allowlist(req) or record(req) is True,
)
```

The policy must be synchronous: an `async def` policy is rejected when the config is built, since an
unawaited coroutine would read as truthy. The LangGraph middleware takes the same
`AgentCorePaymentsPluginConfig`, so the same policy works there.

## Sample prompts

- `Access this paid weather API and report what you get back and what it cost: https://x402-test.genesisblock.ai/api/weather`
- `Fetch <a paid url from the Bazaar> and summarize it.` Try a url that `--policy-only` blocks to see the
  refusal reason reach the agent.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `--policy-only` prints `no 402 from a plain GET` | The endpoint wants POST, or is free | Check a GET url, or read the 402 your agent receives |
| Part 2a ends in an interrupt | Delegated signing was not granted, or the wallet holds no testnet USDC | Grant it as in [Tutorial 00](../00-setup-agentcore-payments/) and fund from the faucet |
| Every payment is blocked by the cap | A policy that cannot read `payTo` or the amount fails closed | Use `terms_of()`, which reads x402 v1, x402 v2 and MPP; print `terms_of(req)` to see what it found |
| `record: the record could not be reached` | `when_unreachable="refuse"` and the record did not answer | Keep the default `"allow"`, or retry |

## Clean Up

Running the agent locally provisions nothing durable, and the session expires after 60 minutes. To end
it sooner:

```python
manager.delete_payment_session(user_id=USER_ID, payment_session_id=SESSION_ID)
```

The shared manager, connector, and instrument are removed in
[Tutorial 00](../00-setup-agentcore-payments/)'s Clean Up.

## Next steps

- **[Tutorial 04](../04-agent-with-coinbase-bazaar-via-gateway/)**: discover paid tools on the Coinbase
  Bazaar, where a pre-sign check matters most, since the agent picks sellers it has never seen.
- **[Tutorial 07](../07-multi-agent-payment-orchestrator/)**: give each agent its own policy as well as
  its own budget.
