# Mock e-commerce (Human present at payment)

This demo shows the simplest agent checkout with AgentCore Payments: an AI agent builds a
shopping cart, the buyer approves it in the AgentCore Payments approval widget, and the payment is
captured straight away.

It uses the human present at payment purchase mode: the buyer is at the screen and approves
each purchase as it happens. It is built on the
[front-end checkout starter template](../../../01-getting-started/01-front-end-checkout-starter-template/),
which keeps the payment provider behind its payment wrapper. The demo has no provider-specific
code, and it has run on Stripe, PayPal and Amazon Pay with only `.env` changed.

## How the payment works

The agent only builds the cart. It never calls AgentCore Payments and never sees the payment.
When the buyer checks out, the starter template's checkout routes make the AgentCore Payments
calls, and the backend prints each one in its terminal as it happens.

| Step | Who acts | AgentCore Payments call | Where |
| --- | --- | --- | --- |
| 1. Build the cart | The agent, from the shopper's request | None | [`src/server/agent.ts`](src/server/agent.ts) |
| 2. Check out | The backend sends the cart's line items and total | `CreatePaymentIntent` | The starter's `POST /api/checkout` |
| 3. Approve | The buyer, in the approval widget | `CreateBuyerApprovalUrl` | The starter's `POST /api/buyer-approval-url` |
| 4. Pay | The buyer, in the provider's payment form | `InitiatePaymentIntent` | The starter's `POST /api/payments/initiate` |
| 5. Confirm | The backend asks AgentCore for the result | `AuthorizePaymentIntent` | The starter's `POST /api/payments/complete` |

The starter's routes are in
[`src/server/routes/index.ts`](../../../01-getting-started/01-front-end-checkout-starter-template/src/server/routes/index.ts).
The cart reaches them in [`src/server/app.ts`](src/server/app.ts), which gives the starter a
`getOrder` function that returns the agent's cart. A checkout that goes through prints:

```
AgentCore Payments: CreatePaymentIntent     58.00 USD, 2 line items, INSTANT capture -> CREATED, BUYER_APPROVAL_REQUIRED
AgentCore Payments: CreateBuyerApprovalUrl  approval widget link, expires 2026-11-25T14:10:33.494Z
AgentCore Payments: InitiatePaymentIntent   the buyer approved, payment started with the provider
AgentCore Payments: AuthorizePaymentIntent  CAPTURED
```

[`src/server/payment-steps.ts`](src/server/payment-steps.ts) prints these lines. It wraps the
starter's AgentCore client and prints amounts and statuses only, never the approval URL, client
tokens or IDs.

When the widget reports `CONFIRMED`, AgentCore has recorded the buyer's approval, but the buyer
hasn't paid yet. Only the status that `AuthorizePaymentIntent` returns says whether they paid. The
browser never sends an amount: the server holds the cart, and only the agent's tool changes it.

## What's in this folder

| Path | What it is |
| --- | --- |
| `src/server/agent.ts` | The agent: a Strands agent on Amazon Bedrock (Claude Haiku 5.5) with one tool, `add_to_cart` |
| `src/server/catalog.ts`, `src/server/cart.ts` | The store's products, and the cart the agent fills (at most 10 of each product) |
| `src/server/payment-steps.ts` | Prints each AgentCore Payments call |
| `src/server/app.ts` | Puts the agent route in front of the starter's checkout routes and gives the starter the cart to charge |
| `src/server/shop-routes.ts`, `src/server/request-checks.ts` | `POST /api/agent/shop`, and the origin, JSON and size checks it makes |
| `src/client/shop/StorefrontPage.tsx` | The storefront: ask the agent, review the cart, go to checkout |
| `src/client/App.tsx` | The storefront, then the starter's checkout page |

The demo imports the starter's checkout page, payment wrapper and server routes instead of
copying them, through the `@starter` alias in `vite.config.ts` and
[`src/server/starter.ts`](src/server/starter.ts). Every browser that opens the store shares one
cart, so treat the demo as serving one shopper at a time.

## Prerequisites

You need Node.js 22 or later, and [mkcert](https://github.com/FiloSottile/mkcert) or another way
to serve `https://localhost`.

In AWS you need a payment manager and a payment connector for your provider's test account. The
[getting-started guides](../../../01-getting-started/) show how to create them.

The backend uses the standard AWS credential chain. Those credentials need two sets of
permissions:

- The AgentCore Payments operations the starter template calls: `CreatePaymentIntent`,
  `CreateBuyerApprovalUrl`, `InitiatePaymentIntent`, `AuthorizePaymentIntent` and
  `GetPaymentIntent`. The
  [merchant backend policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout-backend)
  covers the last four. It leaves out `CreatePaymentIntent` because in the developer guide the
  agent's tool creates the payment intent, and here the starter's backend does.
- `bedrock:InvokeModel*` on the Claude Haiku 5.5 inference profile and the foundation model in
  each Region the profile can route to. See
  [Prerequisites for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).

The default model ID, `us.anthropic.claude-haiku-5-5`, is the US cross-Region inference profile.
Outside the US, set `AGENT_MODEL_ID` to your geography's profile or to
`global.anthropic.claude-haiku-5-5`.

## Install

The demo runs the starter template's own source files, and Node and Vite resolve those files'
imports from the starter's folder. That means both folders need installing:

1. In [`01-front-end-checkout-starter-template`](../../../01-getting-started/01-front-end-checkout-starter-template/),
   follow its README to install its dependencies, including the Buyer Approval SDK and the
   AgentCore JavaScript client.
2. In this folder, run `npm install`.

## Configure

```bash
cp env-sample.txt .env
mkcert -install && mkcert -cert-file localhost.pem -key-file localhost-key.pem localhost
```

In `.env`, set `AGENTCORE_PAYMENT_MANAGER_ARN` and the connector settings for your provider. The
starter template's `env-sample.txt` explains each provider's settings.

## Run

```bash
npm run dev:server   # backend on 127.0.0.1:8787 (or PORT): the demo's routes and the starter's checkout routes
npm run dev:client   # https://localhost:5173, which passes /api requests to the backend at the same PORT
```

Open `https://localhost:5173`. Describe what you want, for example "I'm getting into trail
running and have about $150 to spend". The agent replies with what it chose and shows the cart.
Choose **Go to checkout**, then **Continue to checkout** on the starter's page, approve in the
widget, and pay with one of your provider's test payment methods. The page then shows the payment
status, which is `CAPTURED` when the payment went through. Watch the `dev:server` terminal to see
each AgentCore Payments call.

To check the code, run `npm run verify`. It type-checks and builds the client.

## When things don't go to plan

The buyer has 5 minutes to open the approval and 15 minutes to decide. After they approve,
`InitiatePaymentIntent` and `AuthorizePaymentIntent` have to run within 15 minutes, which means the
buyer has that long to pay in the provider's form. With Stripe, `AuthorizePaymentIntent` still
records a payment the buyer confirmed in the form after that. The starter's checkout session also
ends `SESSION_TTL_MINUTES` after checkout starts, 30 minutes by default, and the payment has to
finish before then too.

| What happens | What the buyer sees | What happens behind it |
| --- | --- | --- |
| The buyer cancels in the approval widget | "Payment approval was declined." and **Try again** | The widget returns `REJECTED` and nothing is charged. **Try again** asks AgentCore for a new approval for the same payment intent. |
| The buyer takes too long to approve | "Payment approval expired." and **Try again** | The widget returns `EXPIRED`. **Try again** works as it does after a cancellation. |
| The provider declines the payment method | The provider's form shows why and stays open | The buyer can correct the details or use another payment method. The backend isn't asked for a status until the provider's form hands control back. |
| The buyer closes or cancels the provider's form | "Checkout canceled." and **Try again** | The page ends that payment attempt, and the closed form can't complete it later. **Try again** reopens payment with the approval already given. |
| The payment isn't complete | "Payment status: INITIATED" (or another unfinished status) and **Try again** | The page shows only what `AuthorizePaymentIntent` returned. It never treats a browser event as proof of payment. |
| Nothing in the store fits the request | "Nothing in the store matched that request." | The cart stays empty, so there's nothing to check out. The starter also refuses a checkout for an empty cart. |
| The model can't be reached | "The assistant couldn't build a cart just now." | The backend logs the error's name, and the cart stays as it was. |

## Observability

AgentCore Payments records its own calls in CloudWatch.
[Observability with Amazon CloudWatch](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-observability.html)
shows how to deliver its logs to a log group, and with Transaction Search turned on, calls that are
part of a sampled trace also produce spans.

The demo can also trace the agent. The Strands agent records a span for the agent run, each model
call and each tool call, and [ADOT for JavaScript](https://github.com/aws-observability/aws-otel-js-instrumentation),
which `npm install` installs, sends them to CloudWatch. It's off unless you turn it on:

1. Turn on
   [CloudWatch Transaction Search](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html#observability-configure-builtin),
   once for each account and Region.
2. Create a log group for the agent:

   ```bash
   aws logs create-log-group --log-group-name /aws/bedrock-agentcore/runtimes/mock-e-commerce-agent
   ```

3. In `.env`, uncomment the three lines under "Observability", then restart `npm run dev:server`.

Use the demo, wait a minute or two, then open the CloudWatch console. Choose **GenAI
Observability**, then **Bedrock AgentCore**, then the **Agents** tab, and open the agent named
`mock-e-commerce-agent`. Each trace shows the request, the agent's reply and the trajectory of its model and
tool calls. ADOT also records each model call as a short trace of its own. The agent isn't listed
on the AgentCore console's Observability page, which shows agents hosted in AgentCore Runtime.

The backend's AWS credentials then also need `xray:PutTraceSegments`, which authorizes sending
spans to the X-Ray OTLP endpoint, and permission to write to the agent's log group. The spans hold
the request, the agent's reply, its system prompt and each tool's input and result. To keep that
text out of CloudWatch, also uncomment `AWS_REDACT_SPAN_ATTRIBUTES` in `.env`: the spans then show
`REDACTED` instead of the prompts, replies, system prompt and tool messages. The ADOT README
describes the setting.

## Security notes

The backend listens on `127.0.0.1` only. It accepts `POST /api/agent/shop` only from the exact
origin in `MERCHANT_A_ORIGIN`, with a JSON body of at most 16 KB and a request of at most 500
characters, because a run spends model tokens on the server's AWS credentials and a page on any
site can send requests to `localhost`. The starter template applies the same origin check, plus a
CSRF token, to its checkout routes.

The agent needs no AgentCore Payments permissions and never sees the approval URL. In production,
run it under its own role with only the Amazon Bedrock permissions, and keep the AgentCore
Payments actions on your checkout backend's role, as
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
describes. That split works only with an `AWS_IAM` payment manager.

If your checkout page sets a Content Security Policy, its `frame-src` must allow
`https://bedrock-agentcore.<region>.amazonaws.com`, or the browser blocks the approval widget.

The agent's reply is shown as text, never as HTML. Never commit `.env`, certificate keys, or
real connector or resource IDs.

## License

This sample is licensed under the Apache License 2.0.
