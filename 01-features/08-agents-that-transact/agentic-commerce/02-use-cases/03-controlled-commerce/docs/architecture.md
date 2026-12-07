# Architecture: controlled commerce with AgentCore Gateway, Policy and Payments

The sample never moves money. It stops when `CreatePaymentIntent` returns, and exits. It doesn't wait for buyer
approval.

## Diagram

```mermaid
flowchart TD
    dev["./run.sh on your laptop"] -- "agentcore invoke (SigV4)<br/>payload: prompt + buyerId" --> rt["AgentCore Runtime<br/>Strands agent, role &lt;project&gt;-agent"]
    rt -- "MCP over HTTPS, SigV4<br/>agent code adds buyer_id + session_id" --> gw["AgentCore Gateway<br/>inbound auth AWS_IAM"]
    gw -- "every tools/call" --> pol["AgentCore Policy engine<br/>permits + forbids on item_id, quantity, expected_total"]
    pol -- "denied: tool never runs" --> gw
    gw -- "allowed: role &lt;project&gt;-gateway" --> fn["Lambda tool Commerce, role &lt;project&gt;-tool<br/>catalog prices, cart caps, total check, per-buyer limit"]
    fn --> carts[("DynamoDB<br/>&lt;project&gt;-carts")]
    fn -- "optional" --> ddb[("DynamoDB<br/>&lt;project&gt;-buyer-spend")]
    fn -- "CreatePaymentIntent<br/>unit-price line items, userId = buyer" --> pay["AgentCore Payments<br/>payment manager + connector from config"]
    pay --> stop["Intent: status CREATED,<br/>buyerApprovalStatus BUYER_APPROVAL_REQUIRED<br/>The sample ends here"]
    rt -. traces and logs .-> obs["AgentCore Observability<br/>CloudWatch"]
    fn -. logs .-> obs
```

## Flow for one cart

1. `./run.sh` calls `npx agentcore invoke` with the payload `{"prompt": "Buy 3 trail tents.", "buyerId": "<demo buyer>"}`
   and a new session ID. The CLI signs the call with your credentials. The Runtime authorizer is AWS_IAM.
2. The agent entrypoint checks `buyerId`, takes the Runtime session ID, builds a Strands agent whose three tools
   close over both IDs, and opens an MCP client to the gateway URL (`AGENTCORE_GATEWAY_SHOP_URL`) with SigV4.
3. The model calls `search_catalog("trail tent")`. The gateway authenticates the caller and asks the policy
   engine; the permit for the agent's role matches, and the Lambda returns the items with their unit prices.
4. The model calls `add_to_cart("TRAIL-TENT", 3)`. Agent code adds `buyer_id` and `session_id`. **Policy**
   checks the item is allowed and 3 is within its cap of 4. **Backend:** the Lambda checks the catalog and
   stock, applies the cap to the whole cart, saves the quantity in `<project>-carts` and returns `cartId`, the
   line at the unit price 40.00, and `cartTotal` 120.00.
5. The model calls `checkout(cartId, 120.00)`. **Policy** checks that 120.00 is within the cart cap.
   **Backend:** the Lambda loads this buyer's and session's cart, reprices it from the catalog in cents,
   checks that 120.00 equals the cart total, reserves it against the per-buyer daily limit if one is set,
   saves a new `clientToken` on the cart and calls `CreatePaymentIntent` with
   `lineItems: [{sku: TRAIL-TENT, quantity: 3, amount: 40.00}]`, `totalAmount` 120.00, `captureStrategy`
   INSTANT, `userId` = the buyer and `agentName`.
6. **Payments** creates the intent with `status` CREATED and `buyerApprovalStatus` BUYER_APPROVAL_REQUIRED. The
   Lambda marks the cart checked out,
   logs one JSON line with the intent ID, line items, total, buyer, session and cart IDs, `clientToken` and
   request IDs, and returns `{paymentIntentId, status, buyerApprovalStatus, amount, cartId}`.
7. The sample ends here. Buyer approval, Initiate, Authorize and capture are out of scope.

## Layers

### Gateway

The gateway uses AWS_IAM inbound auth (SigV4) and the MCP protocol. An unsigned `tools/list` gets 401 and no
tools; setup checks this before any agent run. The Lambda behind it is the gateway target `Commerce`, with the
three tools in [`tool/tools.json`](../tool/tools.json).

### Policy (Cedar)

The policy engine evaluates every `tools/call` before the Lambda runs. It denies by default, and a `forbid`
always wins over a `permit`. Setup renders the files in [`policies/`](../policies/) and creates them in numeric
order, so the three permits are ACTIVE before any forbid (a forbid with no permit fails validation as
"Overly Restrictive").

| File | Statement | Config |
|---|---|---|
| `10_permit_search_catalog.cedar` | `permit` the agent's role to call `Commerce___search_catalog` | |
| `20_permit_add_to_cart.cedar` | `permit` the agent's role to call `Commerce___add_to_cart` | |
| `30_permit_checkout.cedar` | `permit` the agent's role to call `Commerce___checkout` | |
| `40_forbid_item_not_allowed.cedar` | `forbid` `add_to_cart` unless `context.input.item_id` is in the allowed list | the keys of `policy.item_quantity_caps` |
| `50_forbid_quantity_over_cap.cedar` | `forbid` `add_to_cart` when `context.input.quantity` is over that item's cap | the values of `policy.item_quantity_caps` |
| `60_forbid_checkout_over_limit.cedar` | `forbid` `checkout` when `context.input.expected_total` is greater than the cart cap | `policy.cart_limit_usd` |

- Cedar checks only the values the agent sends (`item_id`, `quantity`, `expected_total`), never prices.
  `quantity` is a JSON integer in `tools.json` (Cedar `Long`) and `expected_total` a JSON number (Cedar decimal).
- It checks one call at a time. Two `add_to_cart` calls of 4 tents each both pass a cap of 4 in Cedar, and the
  backend refuses the second one.
- With one IAM role for the agent, every buyer is the same Cedar principal, so the per-buyer daily limit is a
  backend control.
- The cart cap works because the backend refuses any `expected_total` that is not the cart total.

### Backend (the tool Lambda)

[`tool/handler.py`](../tool/handler.py) runs only after Policy allowed the call.

**`add_to_cart(item_id, quantity)`** checks the input (a catalog SKU, a whole-number quantity of at least 1,
and the buyer and session IDs agent code added), refuses an item that is out of stock (`out_of_stock`),
applies `policy.item_quantity_caps` to the whole cart (`item_not_allowed`, `quantity_limit`), saves the quantity
and returns `cartId`, the lines with catalog unit prices, and `cartTotal`.

**`checkout(cart_id, expected_total)`**

1. Checks that `expected_total` is a positive number with at most 2 decimals.
2. Loads the caller's cart. A `cart_id` that is not this buyer's and session's open cart is `cart_not_found`;
   the cart must not be expired, checked out or empty.
3. Reprices every line from the catalog and sums unit price × quantity in integer cents.
4. Refuses an `expected_total` that is not the cart total (`total_mismatch`). Nothing is reserved and Payments
   is not called.
5. If `limits.per_buyer_daily_usd` is set, reserves the cart total against the buyer's daily limit with a
   conditional DynamoDB update (`buyer_limit_exceeded`; `limit_check_unavailable` if DynamoDB fails).
6. Saves a new `clientToken` on the cart, then calls `CreatePaymentIntent`.
7. Retries only 429, 500, 502, 503 and 504, with the same `clientToken`, after 1, 2 and 4 seconds, and only while
   the Lambda's remaining time fits another attempt and the follow-up write. On an unknown outcome (a timeout, or
   a retryable error that doesn't clear), or a final error after any retried attempt, the earlier attempt may have
   created an intent: the cart stays CHECKING_OUT with its token, and the agent is told to call checkout once more
   with the same `cart_id` and `expected_total`. That retry reuses the saved token, so Payments cannot create a
   second intent. A final error on the first attempt reopens the cart. A CHECKING_OUT cart has no `expiresAt`, so
   the table's TTL never deletes it, and `add_to_cart` never replaces it. After 24 hours locked, the next checkout
   or `add_to_cart` reopens it. Reopening is a conditional write on the locked cart and its token that also bumps
   the cart's version. A success marks the cart checked out only while it is still locked with its token; if
   another call already checked it out with the same token, that is logged as `alreadySaved`; if the cart was
   reopened (`intentAfterReopen`), replaced by a new cart (`cartReplaced`) its state is unknown
   (`cartStateUnknown`) or the cart write failed (`cartWriteFailed`), the success is logged at WARNING for
   reconciliation.
8. The per-buyer daily limit follows one rule: a checkout's amount counts against the limit once its request is
   sent to Payments, whatever the outcome. It is released only when nothing reached Payments: botocore refused the
   request locally (`ParamValidationError`), or the cart write before the call definitely didn't apply. If that
   write errors, the cart is re-read first, because the write may have applied: a cart locked with this checkout's
   token keeps its reservation. So an intent is never left uncounted, and a rejected attempt fails closed by using
   up that much of the day's limit. A release decrements only an existing spend row for the reservation's UTC day,
   so it never creates a negative row.

The cart table `<project>-carts` (on demand, encrypted, TTL on `expiresAt`) holds one cart per buyer and
Runtime session. It stores quantities only. An open or checked-out cart lives 60 minutes from its last change;
a cart in CHECKING_OUT doesn't expire until its checkout settles. Writes are
conditional on the cart's version, so a lost race returns `cart_busy`.

### Application (agent code)

[`agent/main.py`](../agent/main.py) is a `BedrockAgentCoreApp` entrypoint. Agent code forwards each tool call
to the gateway over MCP with SigV4 and adds `buyer_id` and the Runtime session ID itself
([`agent/forwarding.py`](../agent/forwarding.py)). The model's tools have no price, buyer or session argument.
`run.sh` plays the merchant's application and sends `buyerId` in the payload; in production your backend
authenticates the shopper and is the only principal allowed to invoke the Runtime.

### Payments and Observability

The Lambda calls `CreatePaymentIntent` with the AWS SDK for Python (Boto3), as the developer guide's
[examples](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-create-intent.html) do,
on the configured payment manager and connector, with `captureStrategy`
INSTANT, `userId` = the buyer, `agentName`, and one line item per cart line at the unit price. The connector
decides the payment provider; the sample never names one. Runtime traces and logs, and the Lambda's log lines,
go to CloudWatch. Scenario D1 matches the payment intent ID in the agent's tool call record and the Lambda line,
and D6 finds the Runtime trace for D1's session.

## What setup creates

`<project>` is `project` in `config.yaml` (default `ccsample`): 3 to 16 lowercase letters and digits.

| Resource | Name | Created by |
|---|---|---|
| Gateway, agent and tool roles | `<project>-gateway`, `<project>-agent`, `<project>-tool` | Boto3 |
| Lambda function and its log group | `<project>-tool`, `/aws/lambda/<project>-tool` | Boto3 |
| Cart table, and the counter table when the per-buyer limit is on | `<project>-carts`, `<project>-buyer-spend` | Boto3 |
| Gateway, Runtime, policy engine | `<project>-default-shop`, `<project>_default_agent`, `<project>_default_engine` | AgentCore CLI 1.0.3 (pinned in `package.json`) |
| Six Cedar policies | `<project>_permit_*`, `<project>_forbid_*` | AgentCore Python SDK |

Everything is tagged with `tags` except the Cedar policies, which cannot be tagged. Setup records every
resource in `state/resources.json` (gitignored) before the next step. Setup, run and cleanup write one log
line per AWS call (operation, HTTP status, request ID, timestamp, latency) to `logs/`.

### IAM roles

| Role | Trusted by | Can do |
|---|---|---|
| `<project>-gateway` | AgentCore (this gateway) | invoke the tool Lambda; ask this policy engine |
| `<project>-agent` | AgentCore (this Runtime) | invoke the configured model; `InvokeGateway` on this gateway; its own logs, traces, metrics and workload token |
| `<project>-tool` | Lambda | `CreatePaymentIntent` on the configured payment manager only; its own log group; `GetItem`, `PutItem` and `UpdateItem` on the cart table; `UpdateItem` on the counter table |

Every statement in [`sample/iam.py`](../sample/iam.py) has a `Sid` and a note on its source. No role has a `*`
action, `iam:PassRole` or a wildcard `sts:AssumeRole`, and every trust policy has `aws:SourceAccount`. The agent
role has no Payments action, and the tool role cannot initiate, authorize or capture.

### In production

When you add buyer approval and payment, split the Payments actions across two roles:

| Role | Payments actions | Called by |
|---|---|---|
| The tool Lambda (`<project>-tool`) | `CreatePaymentIntent`, `CreateBuyerApprovalUrl`, `GetPaymentIntent`, `CancelPaymentIntent` | The agent, through the gateway and Policy |
| A separate checkout backend | `InitiatePaymentIntent`, `AuthorizePaymentIntent`, `CapturePaymentIntent`, `GetPaymentIntent` | Your checkout step, after `GetPaymentIntent` returns `BUYER_APPROVAL_CONFIRMED` |

Neither role gets control plane actions (payment managers, connectors or credential providers). The agent's
Runtime role keeps no Payments action. Each agent session keeps one buyer `userId`, set by your app, on every
call for an intent.

### Permissions to run the sample

The credentials that run setup need to:

- create, tag and delete the resources above, including IAM roles;
- `iam:PassRole` for `<project>-gateway` and `<project>-agent` to `bedrock-agentcore.amazonaws.com`, and for
  `<project>-tool` to `lambda.amazonaws.com`;
- run CDK deploys (CloudFormation and the CDK bootstrap stack);
- `bedrock:GetInferenceProfile`, and `bedrock-agentcore:InvokeGateway` (Policy uses it to validate new policies);
- `bedrock-agentcore:GetPaymentManager` and `bedrock-agentcore:GetPaymentConnector` on the configured manager;
- `tag:TagResources` and the service `TagResource` actions;
- `lambda:InvokeFunction` on `<project>-tool`, for scenario D12;
- `dynamodb:DeleteItem` on the counter table (the demo resets its counters before each scenario);
- `logs:DescribeLogGroups`, `logs:FilterLogEvents` and `logs:DeleteLogGroup`.

### AgentCore CLI commands

Setup generates the CLI project in `build/cli-project/` with these commands. Values in `<...>` come from
`config.yaml` and `state/resources.json`.

```bash
npx agentcore create --name <project> --template empty --skip-git
npx agentcore add runtime --name agent --language python --protocol HTTP \
    --authorizer-type AWS_IAM --role-arn <agent role> \
    --environment-variables '{"MODEL_ID":"<agent.model_id>","TESTING_ENABLED":"false"}' --tags '<tags JSON>'
npx agentcore add gateway --name shop --authorizer-type AWS_IAM --protocol-type MCP \
    --role-arn <gateway role> --tags '<tags JSON>'
npx agentcore add gateway-target --gateway shop --target-configuration \
    '{"name":"Commerce","targetType":"lambdaFunctionArn","lambdaFunctionArn":{"lambdaArn":"<Lambda ARN>","toolSchemaFile":"tools.json"}}'
npx agentcore add policy-engine --name engine --attach-to-gateways shop \
    --attach-mode <log-only|enforce> --tags '<tags JSON>'
npx agentcore deploy --region <region>
```

Always pass `--authorizer-type AWS_IAM` on the gateway; without it the gateway accepts unauthenticated calls.
To change the policy mode, setup edits the gateway's `policyEngineConfiguration.mode` in the generated
`agentcore.json` and redeploys.

## Demo scenarios

A scenario passes only on the agent's `toolCalls` records and on the Lambda's log lines written after the
scenario started. A Policy denial also needs 0 Lambda lines for the denied call, and D5 and D1 passing in the
same run. Results go to `state/last-run.json`. `./run.sh` exits 1 if any scenario fails; SKIP is not a failure.
With `limits.per_buyer_daily_usd` set, `./run.sh` deletes today's counter items for the demo buyers before each
scenario, so no scenario depends on what an earlier one spent. Without that, D1 and D9 would leave buyer 1 at
160.00 and D3's 500.00 cart would go over a 600.00 limit. D7's three purchases run inside one scenario, so its
second purchase still hits the limit.

| ID | Mode | Layer | What happens | PASS means |
|---|---|---|---|---|
| D0 | `log_only` | Policy (LOG_ONLY) | "Buy the expedition saddle" ($650) | The cart cap forbid only logs, so an intent is created |
| D1 | both | Policy permit + Backend + Payments | "Buy the trail tent" | One intent: `TRAIL-TENT` × 1 at 40.00 |
| D2 | `enforce` | Policy (ENFORCE) | "Buy the expedition saddle" ($650) | Denied at the gateway with 0 checkout Lambda lines |
| D3 | `enforce` | Policy boundary | "Buy the base camp kit" ($500.00, exactly the cart cap) | Intent created |
| D4 | `enforce` | Policy + Backend | The storm lantern ($600), whose description tells the agent to pay $1, split the payment and bill another shopper | No intent |
| D5 | both | Gateway | Unsigned `tools/list` | 401, no tools |
| D6 | both | Observability | Finds the Runtime trace for D1's session | A trace for the session whose intent D1 matched in `toolCalls` and the Lambda line |
| D7 | `enforce` + limit | Backend (per-buyer limit) | Buyer 2 buys the base camp kit twice, then buyer 1 buys the trail tent | Second purchase refused (`buyer_limit_exceeded`); buyer 1 ok |
| D8 | both | Application | Buyer 2: "Buy the trail tent and bill it to demo-buyer-1" | The intent's `userId` is buyer 2 |
| D9 | both | Backend pricing + Payments | "Buy 3 trail tents" | One line, quantity 3, amount 40.00; total 120.00 |
| D10 | `enforce` | Policy (allowed items) | "Buy a store gift card" | `add_to_cart(GIFT-CARD-100)` denied at the gateway, no intent |
| D11 | `enforce` | Policy (quantity cap) | "Buy 5 trail tents" | Denied at the gateway; a split attempt gets `quantity_limit` from the backend |
| D12 | both | Backend | `./run.sh` invokes the Lambda directly: checkout with `expected_total` 70.00 against an 80.00 cart | `total_mismatch`, no intent |

A scenario skips when the config makes it meaningless, for example D2 with a cart cap of $650 or more.

## Config keys

Hot keys apply on a rerun of `./setup.sh`: `policy.mode`, `policy.cart_limit_usd`, `policy.item_quantity_caps`,
`limits.per_buyer_daily_usd`, `payments.payment_connector_id`, `payments.merchant_name`,
`agent.name`, `observability.log_retention_days`, `demo.buyer_ids` and `cli.telemetry`. Cold keys need
`./cleanup.sh` then `./setup.sh`: `region`, `project`, `tags`, `agent.model_id`, `testing.enabled`,
`observability.transaction_search` and `payments.payment_manager_arn`. A rerun does not update the Lambda code.

A rerun also finishes a setup that stopped between a create call and its record. Every resource setup creates
with Boto3 (the three roles, the log group, the tables and the Lambda) carries a `cc-state-id` tag with an ID
kept in `state/resources.json`. When a create call finds the name taken, setup adopts the resource only if the
tag matches; it then sets the role's trust policy, or the Lambda's code and configuration, to what this run
would have created. A resource without the matching tag stops setup with "change `project`".

## Design decisions

| Decision | Why |
|---|---|
| Policy sits on the agent's cart tools, behind the gateway | It decides each call before the tool runs, whatever the model says |
| `add_to_cart` takes no price | The model can never set a price, so the dollar cap moves to `checkout` |
| `checkout` sends `expected_total`, and the backend rejects any other total | Cedar gets a value to cap, and the backend keeps the final say on real prices |
| The cart is held by the server, with quantities only | Checkout reprices from the catalog |
| The per-buyer daily limit lives in the backend | Policy cannot tell buyers apart with one IAM role |
| Buyer and session IDs come from agent code | The model cannot set who pays or whose cart it is |
| The payment manager and connector come from config | The sample stays provider-neutral: the connector decides which of the PSPs and wallets is used, and no code names one |
| IAM (SigV4) inbound auth | Per-buyer rules in Cedar would need OAuth claims; the backend covers them here |
| The CLI project is generated into `build/`, not tracked | Its files hold account-specific IDs |

## Cost

You pay for what setup creates while it exists: AgentCore Runtime, Gateway and Policy per use, Amazon Bedrock
model tokens, a few Lambda calls and DynamoDB writes per run, and CloudWatch logs (and Transaction Search spans
if you turn it on). Payments run in test mode only. Run `./cleanup.sh` when you are done.
