# Purchase audit trail: follow one agent purchase from the tool call to `CAPTURED`

Your agent bought something. Who asked for it, what did AgentCore Policy allow, what did the buyer
approve, and did the money move? This sample answers that for one purchase, using the evidence AWS
already records, and joins it on two keys: the Runtime session ID and the payment intent ID.

It continues a purchase from the [controlled commerce](../03-controlled-commerce/) sample. That sample
stops once its tool Lambda creates the payment intent (`CREATED`, `BUYER_APPROVAL_REQUIRED`). Here the
buyer approves and pays that same intent on the
[front-end checkout starter template](../../01-getting-started/01-front-end-checkout-starter-template/)'s
checkout page, and `./audit.sh` prints the whole trail. No code here names a payment provider: the
connector in controlled commerce's `config.yaml` decides it.

## How it works

```mermaid
flowchart LR
    subgraph Purchase["One purchase"]
        direction TB
        A["Buyer asks the agent<br/>'Buy the trail tent'"] --> B["Agent on AgentCore Runtime<br/>calls checkout"]
        B --> C["AgentCore Gateway<br/>SigV4: the agent's role?"]
        C --> D{"AgentCore Policy (Cedar)"}
        D -- DENY --> X["Refused, no intent"]
        D -- ALLOW --> E["Tool Lambda<br/>reprices the cart"]
        E --> F["CreatePaymentIntent<br/>CREATED"]
        F --> G["Approval widget on this sample's page<br/>BUYER_APPROVAL_CONFIRMED"]
        G --> H["InitiatePaymentIntent<br/>INITIATED"]
        H --> I["AuthorizePaymentIntent<br/>INSTANT: CAPTURED"]
        I --> J["PSP or wallet test account"]
    end
    subgraph Evidence["Where the evidence is"]
        direction TB
        R["Runtime trace<br/>key: session ID"]
        P["Gateway spans in aws/spans<br/>AuthorizeAction ALLOW / DENY"]
        L["Tool Lambda log line<br/>buyer, session, intent ID"]
        V["AgentCore Payments vended logs<br/>every status and approval change"]
        S["AgentCore Payments metrics"]
        K["Provider dashboard<br/>partnerIntentReference"]
    end
    B -.-> R
    D -.-> P
    E -.-> L
    F -.-> V
    G -.-> V
    H -.-> V
    I -.-> V
    I -.-> S
    J -.-> K
```

| Step | Evidence | Where it is |
| --- | --- | --- |
| The agent calls `checkout` | The Runtime session and its trace | `aws/spans` (Transaction Search) |
| Policy decides | `ALLOW` or `DENY`, and the Cedar policy that decided | Gateway `AuthorizeAction` spans in `aws/spans` |
| The intent is created | Buyer, session, cart, amount, intent ID, Payments request ID | The tool Lambda's log line |
| The buyer approves | `BUYER_APPROVAL_IN_PROGRESS`, then `CONFIRMED` (or `REJECTED`, `EXPIRED`) | AgentCore Payments vended logs |
| Payment | `INSTANT`: `INITIATED`, then `CAPTURED` on `AuthorizePaymentIntent`. `FUTURE`: `AUTHORIZED`, then `CAPTURED` on `CapturePaymentIntent` | Vended logs, and the `PaymentIntentCount` metric |
| Provider side | The provider's payment | Its dashboard, found by `partnerIntentReference` from `GetPaymentIntent` |

A declined authorization usually doesn't change the intent's status. Look for it in the
`OperationFailure` metric for `AuthorizePaymentIntent`. AgentCore Payments spans appear only for calls
that carry a sampled trace header, so this sample relies on the vended logs and metrics, which cover
every call. See
[Observability with Amazon CloudWatch](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-observability.html).

## Prerequisites

- The [controlled commerce](../03-controlled-commerce/) sample set up (`./setup.sh`), with
  `observability.transaction_search: true` and a test-mode payment connector. This sample uses that
  sample's Region, project, payment manager, gateway and tool Lambda.
- Node.js 22 or later and Python 3.12 or later.
- AWS credentials that can create CloudWatch Logs deliveries and log groups, put a CloudWatch dashboard,
  read CloudWatch Logs, and call `GetPaymentIntent`, `CreateBuyerApprovalUrl`, `InitiatePaymentIntent`
  and `AuthorizePaymentIntent` on the payment manager. The
  [payments observability permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-observability.html#payments-observability-iam)
  list the delivery permissions.
- The front-end checkout starter template's dependencies installed (`npm install` in its folder): this
  sample imports its checkout page and backend routes instead of copying them.

## Run it

1. **Turn the audit trail on** (once). It creates a log group for the AgentCore Payments vended logs,
   log and trace deliveries from the payment manager, a trace delivery from the gateway for the Policy
   decisions, and the CloudWatch dashboard `<project>-purchase-audit`. Each step is recorded in
   `state/observability.json`.

   ```bash
   ./observability.sh on
   ```

   The deliveries work without a separate `AllowVendedLogDeliveryForResource` call. Data can take up to
   10 minutes to appear.

2. **Make a purchase.** In the controlled commerce folder, run scenario D1. The agent buys the trail
   tent, and the tool Lambda creates a payment intent for `demo-buyer-1`:

   ```bash
   (cd ../03-controlled-commerce && ./run.sh D1)
   ```

3. **Approve and pay it.** Set up and start the checkout page:

   ```bash
   npm install
   cp env-sample.txt .env      # payment manager ARN, connector ID and browser key: see below
   npm run dev:server          # backend on 127.0.0.1:8787
   npm run dev:client          # http://localhost:5173
   ```

   In `.env`, set `AGENTCORE_PAYMENT_MANAGER_ARN` to controlled commerce's
   `payments.payment_manager_arn`, and set the connector ID controlled commerce uses under its
   provider's key (for example `STRIPE_PAYMENT_CONNECTOR_ID`), with that provider's browser-safe key.
   The starter template's `env-sample.txt` explains each one. The widget needs HTTPS, or HTTP on
   `localhost` for local testing: set `MERCHANT_A_ORIGIN=http://localhost:5173`, or create a localhost
   certificate as the starter template's README shows.

   Open the page, start the checkout, approve in the AgentCore widget, and pay with your provider's test
   payment method. The page ends with `Payment status: CAPTURED`.

   The backend never creates an intent. It reads D1's buyer, intent and cart from controlled commerce's
   `state/last-run.json`, on the server, and passes them to the starter template's optional
   `getExistingIntent` and `getOrder` hooks. The starter checks that the intent is still `CREATED` with
   no approval recorded, then runs its usual approval, initiate and authorize steps. A real store would
   look up the signed-in buyer's checked-out cart instead.

4. **Audit it.** Start from the intent ID (D1 prints it, and so does `state/last-run.json`):

   ```bash
   ./audit.sh payment-intent-...
   ```

   It reads, and never changes, the tool Lambda's log line, the intent (`GetPaymentIntent`), the
   AgentCore Payments vended logs, and the Runtime trace and Policy decisions for the session, then
   prints them in time order:

   ```
   Purchase payment-intent-...
     buyer demo-buyer-1, Runtime session 9f5caff8-...
     Now: status CAPTURED, buyerApprovalStatus BUYER_APPROVAL_CONFIRMED, captureStrategy INSTANT,
          partnerIntentReference pi_..., capturedAmount 40.00 USD
   Timeline (UTC):
     18:42:50  AgentCore Policy       ALLOW  (by cccart_permit_search_catalog)
     18:42:52  AgentCore Policy       ALLOW  (by cccart_permit_add_to_cart)
     18:42:54  AgentCore Policy       ALLOW  (by cccart_permit_checkout)
     18:42:55  AgentCore Payments     CreatePaymentIntent -> CREATED
     18:42:55  Backend (tool Lambda)  payment_intent_created  (buyerId demo-buyer-1, amount 40.00, ...)
     22:05:55  AgentCore Payments     StartBuyerApproval -> BUYER_APPROVAL_IN_PROGRESS
     22:06:13  AgentCore Payments     AcceptBuyerApproval -> BUYER_APPROVAL_CONFIRMED
     22:06:14  AgentCore Payments     InitiatePaymentIntent -> INITIATED
     22:06:38  AgentCore Payments     AuthorizePaymentIntent -> CAPTURED
   ```

   To go the other way, from an agent session to its purchases, search the tool Lambda's log group for
   the session ID; each line names the intent.

## CloudWatch Logs Insights queries

Run these on the Payments log group (`/aws/vendedlogs/bedrock-agentcore/payments/<project>`). Each
event is a JSON document, so the patterns match only the ID and status characters; a pattern such as
`\S+` would also take the rest of the line.

How many intents reached each status:

```
filter @message like "Payment intent state changed"
| parse @message /paymentIntentId=(?<intent>payment-intent-[A-Za-z0-9_-]+)/
| parse @message /(paymentIntentStatus|buyerApprovalStatus)=(?<status>[A-Z_]+)/
| stats count_distinct(intent) as intents by status
```

The timeline of one intent:

```
filter @message like "Payment intent state changed" and @message like "payment-intent-REPLACE_ME"
| parse @message /operation=(?<operation>[A-Za-z]+)/
| parse @message /(paymentIntentStatus|buyerApprovalStatus)=(?<status>[A-Z_]+)/
| sort @timestamp asc
| display @timestamp, operation, status
```

Seconds from creation to capture, per intent:

```
filter @message like "Payment intent state changed"
| parse @message /paymentIntentId=(?<intent>payment-intent-[A-Za-z0-9_-]+)/
| parse @message /paymentIntentStatus=(?<status>[A-Z_]+)/
| filter status in ["CREATED", "CAPTURED"]
| stats (max(@timestamp) - min(@timestamp)) / 1000 as seconds, count(*) as steps by intent
| filter steps = 2
```

Policy decisions at the gateway, on `aws/spans`:

```
filter name like /AuthorizeAction/ and ispresent(attributes.aws.agentcore.policy.authorization_decision)
| stats count(*) as calls by attributes.aws.agentcore.policy.authorization_decision as decision
```

The dashboard `<project>-purchase-audit` charts intents and approvals by status, failed Payments calls,
payments that moved money, and the Policy decisions.

## Clean up

```bash
./observability.sh off
```

It deletes the dashboard, the three deliveries and the Payments log group, and keeps anything it couldn't
delete in `state/observability.json` for a rerun. The payment intents stay in test mode; controlled
commerce's `./cleanup.sh` removes that sample's resources. Stop the two `npm run dev:*` processes.

## Data handling

The logs and spans hold buyer IDs, session IDs, intent IDs and amounts, never card data. The checkout
never logs the buyer approval URL or a provider's client secret. Review what you log against your own
data-handling requirements before you use these patterns with real buyers.

## Learn more

- [Observability with Amazon CloudWatch](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-observability.html)
  for AgentCore Payments
- [AgentCore generated payments observability data](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-payments-metrics.html)
- [Agentic commerce](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html)
  in the AgentCore developer guide
