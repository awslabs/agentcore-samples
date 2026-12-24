# Future capture (Human present at payment)

This demo shows a purchase the buyer pays for now and is charged for later, with nobody at the
screen. The buyer asks an AI agent to order a product that's out of stock. They approve and pay
once, in the starter template's checkout, and the payment is only authorized: the provider holds
the amount on their card and charges nothing. When the product is back in stock, the shop captures
the held amount on its own. If it isn't back in time, the shop releases the hold.

It uses the human present at payment purchase mode: the buyer is there to approve and pay, and
only the capture happens later. It uses the FUTURE capture strategy, which authorizes a payment now
and captures it later. It is built on the
[front-end checkout starter template](../../../01-getting-started/01-front-end-checkout-starter-template/),
whose checkout the buyer pays in, unchanged. The demo has no provider-specific code, and it runs
with a Stripe connector: the checkout offers only Stripe, whatever else `.env` configures.

## Why a merchant uses future capture

The money is reserved when the buyer orders, so it's there when the product comes back, and the
buyer is charged only for what the shop sends. The buyer approves and pays the way they would for
any purchase, and the shop never charges more than the amount held.

A hold doesn't last for ever. Stripe holds an online card payment for 7 days for most cards
([authorization validity windows](https://docs.stripe.com/payments/place-a-hold-on-a-payment-method#authorization-validity-windows)),
so future capture suits a short wait. For a wait of unknown length, the
[deferred payment demo](../../02-pre-approved-purchases/deferred-payment/) saves a card instead, and nothing is
held in the meantime.

## What the agent, the shop and the buyer do

| Step | The agent | The shop | The buyer |
| --- | --- | --- | --- |
| 1. Ask | Reads the request, searches the shop, and chooses the product | Places the order at today's price | Says what they'd like |
| 2. Approve and pay | Nothing | Runs the starter's checkout with a FUTURE payment intent for the order | Approves in the approval widget, then pays in the provider's payment form. The amount is held, not charged |
| 3. Wait | Nothing | Checks the order whenever the stock changes, and on a timer | Can close the page, or cancel the order |
| 4. Capture | Nothing | When the product is back in stock, captures the held amount, once | Isn't there |
| 5. Or release | Nothing | When the wait ends first, cancels the payment intent, which releases the hold | Isn't there |

The agent places the order and stops. It doesn't decide later whether to charge: the shop's rules
do, in [`src/server/orders.ts`](src/server/orders.ts). Unattended, the shop won't charge more than
the buyer approved, because it captures only what's held. It won't charge for a product other than
the one ordered, and it won't keep two payments for one order. Every try at the capture sends the
same `clientToken`, so a retry after a timeout returns the first capture instead of making another.

## What the buyer agrees to, and the status at each stage

The approval widget is titled "Approve checkout by agent?" and tells the buyer they won't be
charged yet. It shows the shop's name and the order's total. After the buyer approves, the
starter's checkout opens the provider's payment form, and when the buyer pays, the starter's page
shows "Payment status: AUTHORIZED". The note above the checkout tells the buyer that paying only
holds the amount.

The buyer has 5 minutes to open the approval and 15 minutes to decide. After they approve,
`InitiatePaymentIntent` and `AuthorizePaymentIntent` have to run within 15 minutes, which gives the
buyer that long to pay in the provider's form. With Stripe, `AuthorizePaymentIntent` still records
a payment the buyer confirmed in the form after that. The starter's checkout session also ends
`SESSION_TTL_MINUTES` after checkout starts, 30 minutes by default, and the payment has to finish
before then too.

The shop counts the order as paid only when `GetPaymentIntent` also reports `AUTHORIZED`, because a
merchant checks the stored status before acting on it. From then on the capture doesn't depend on
the buyer's checkout session: the shop calls `CapturePaymentIntent` with the payment intent and the
user ID it recorded when the starter created the intent. How long it waits is the shop's choice,
set by `WAIT_MINUTES`, which is at most a day, well inside the provider's hold.

Every status after payment comes from AgentCore to the backend. The browser isn't involved when
the money moves, because nobody is watching it.

| Stage | Payment intent status | Order |
| --- | --- | --- |
| Ordered, waiting for the buyer to pay | `CREATED`, then `INITIATED` while the buyer pays | `PAY` |
| Paid: the amount is held | `AUTHORIZED`, from `AuthorizePaymentIntent` and confirmed with `GetPaymentIntent` | `WAITING` |
| Back in stock | Still `AUTHORIZED` while the capture is in progress, or while the provider settles it (`CAPTURE_PENDING`) | `CAPTURING` |
| Charged | `CAPTURED`, from `CapturePaymentIntent` | `BOUGHT` |
| Released | `CANCELLED`, from `CancelPaymentIntent` | `EXPIRED` or `CANCELLED` |
| Couldn't be charged | `FAILED`, or a capture the provider failed or AgentCore refused three times (then `CANCELLED`, from `CancelPaymentIntent`) | `CAPTURE_FAILED` |

The shop captures once, for the whole amount: it leaves out `captureAmount`, and AgentCore
captures everything that's held. AgentCore can also capture part of the amount, and more than one
capture for a payment needs [Stripe multicapture](https://docs.stripe.com/payments/multicapture) on
your Stripe account. This demo captures once, so it doesn't need multicapture.

## The trigger

The shop's stock lives on the server. The **Store controls** at the bottom of the page stand in for
the merchant's inventory system: choose **Restock** next to a product, or **Sell out**. The backend
checks the order at once and captures if the product is back. If the product is already in stock
when the buyer pays, the shop captures straight away. It also checks on a 15-second timer,
which releases a hold whose wait is over and retries a capture or a release that didn't finish,
whether or not the page is open.

In a real shop the inventory system triggers the check, and shoppers can't reach it.

## How it works

The agent runs in the backend, on Amazon Bedrock (Claude Haiku 5.5) through the
[Strands Agents](https://strandsagents.com) SDK. It has two tools. `search_products` lists the
shop's products with their price and stock, and `order_product` chooses one product. The order is
placed only when the agent finishes, at the shop's price.

```
shopper's request → agent (search_products, order_product) → the order, at today's price
  → the starter's checkout: CreatePaymentIntent (FUTURE) → CreateBuyerApprovalUrl → approval widget
  → InitiatePaymentIntent → the provider's payment form → AuthorizePaymentIntent (AUTHORIZED)
  → GetPaymentIntent (AUTHORIZED) → ... a restock ...
  → CapturePaymentIntent (the buyer isn't there) → BOUGHT
  or, when the wait ends first: CancelPaymentIntent → EXPIRED
```

The buyer pays in the starter template's own checkout page and server routes, imported rather than
copied. The demo gives the starter two settings, the same way the mock storefront demos do:
`captureStrategy` is `FUTURE`, and `order` is the cart of the shop's order. It also gives the starter's checkout a
wrapper around its AgentCore client, in [`src/server/payment-guard.ts`](src/server/payment-guard.ts).
The wrapper lets the checkout create a payment intent only for the order waiting for payment,
records each intent with the user ID the starter made for it, and hands the order the payment once
AgentCore reports it held. A refusal is a `409` with a code such as `ORDER_CLOSED`, which the
starter's checkout page shows.

The starter's checkout ends at authorization. Capturing and releasing are calls it doesn't make, so
the demo makes them itself, in [`src/server/payments.ts`](src/server/payments.ts), with the AgentCore
client it loads from the starter's folder. Every reach into the starter goes through
[`src/server/starter.ts`](src/server/starter.ts) and the `@starter` alias in `vite.config.ts`.

| Path | What it is |
| --- | --- |
| `src/server/catalog.ts` | The shop's name and products, with the stock the store controls change |
| `src/server/orders.ts` | The order: its states, the one capture, the wait, releasing and cancelling |
| `src/server/payment-guard.ts` | Ties the starter's checkout calls to the order |
| `src/server/checkout-order.ts` | Gives each checkout request its own order, which the starter's checkout reads |
| `src/server/payments.ts` | The calls after the buyer has gone: read, capture, cancel |
| `src/server/agent.ts` | The Strands agent and its two tools |
| `src/server/routes.ts` | The shop's routes, including the store controls, in front of the starter's checkout routes |
| `src/server/app.ts` | Puts those pieces together |
| `src/server/main.ts` | Starts the backend on `127.0.0.1`, and checks the order on a timer |
| `src/client/App.tsx` | The shop, then the starter's checkout page |
| `src/client/ShopPage.tsx` | The page: ask the assistant, see the order, the products, and the store controls |
| `src/client/OrderCard.tsx` | The order: pay, then the shop's progress |
| `src/client/StoreControls.tsx` | Restock a product or sell it out |

The demo serves one shopper and keeps one order at a time. An order the buyer hasn't paid for is
replaced by a new one; an order with a payment held has to be cancelled first.

## Prerequisites

You need Node.js 22 or later, and [mkcert](https://github.com/FiloSottile/mkcert) or another way
to serve `https://localhost`.

In AWS you need a payment manager and a Stripe payment connector for a Stripe test account. The
[Stripe guide](../../../01-getting-started/02-single-psp-usage-guides/stripe/) shows how to create
them, and the restricted key it describes can also capture and cancel a payment.

The backend uses the standard AWS credential chain. Those credentials need two sets of
permissions:

- The AgentCore Payments operations this demo calls: `CreatePaymentIntent`,
  `CreateBuyerApprovalUrl`, `InitiatePaymentIntent`, `AuthorizePaymentIntent`, `GetPaymentIntent`,
  `CapturePaymentIntent` and `CancelPaymentIntent`. The
  [merchant backend policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout-backend)
  has five of them. This demo adds `CreatePaymentIntent`, because its backend creates the payment
  intent, and `CancelPaymentIntent`, to release holds.
- `bedrock:InvokeModel*` on the Claude Haiku 5.5 inference profile, and on the Claude Haiku 5.5
  foundation model in each Region the profile can route to. You also need access to the model
  enabled in your Region. See
  [Prerequisites for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).

The default model ID, `us.anthropic.claude-haiku-5-5`, is the US cross-Region inference profile.
Outside the US, set `AGENT_MODEL_ID` to your geography's profile or the global one
(`global.anthropic.claude-haiku-5-5`).

## Install

The demo imports the starter template's checkout and loads the AgentCore client from the starter's
folder, so both folders need installing:

1. In [`01-front-end-checkout-starter-template`](../../../01-getting-started/01-front-end-checkout-starter-template/),
   follow its README to install its dependencies, including the Buyer Approval SDK and the
   AgentCore JavaScript client.
2. In this folder, run `npm install`.

## Configure

```bash
cp env-sample.txt .env
mkcert -install && mkcert -cert-file localhost.pem -key-file localhost-key.pem localhost
```

In `.env`, set `AGENTCORE_PAYMENT_MANAGER_ARN`, `STRIPE_PAYMENT_CONNECTOR_ID` and
`STRIPE_PUBLISHABLE_KEY`. `WAIT_MINUTES` sets how long the shop holds a payment while it waits for
the product, from 1 to 1440 minutes.

## Run

```bash
npm run dev:server   # backend on 127.0.0.1:8787 (or PORT): the demo's routes and the starter's checkout routes
npm run dev:client   # https://localhost:5173, which passes /api requests to the backend at the same PORT
```

Open `https://localhost:5173` and ask, for example, "Get me the stand mixer when it's back in
stock", or pick one of the examples. The agent replies with the product and its price, and the page
shows the order. Then:

1. Choose **Approve and pay $329.00**, then **Continue to checkout**, and **Approve and continue**
   in the widget.
2. Pay with a successful test card from [Stripe's testing documentation](https://docs.stripe.com/testing),
   any future expiry and any CVC. The checkout shows "Payment status: AUTHORIZED". In the Stripe
   Dashboard the payment is uncaptured.
3. Choose **Back to the shop**. The order says your payment is held, with the time left.
4. In **Store controls**, choose **Restock** next to the stand mixer. The shop captures the payment
   at once, and the order shows the amount charged and an order reference.

To watch a hold run out, set `WAIT_MINUTES=2` in `.env`, restart the backend, and pay without
restocking.

To check the code, run `npm run verify`. It type-checks and builds the client.

## When things don't go to plan

| What happens | What the buyer sees | What happens behind it |
| --- | --- | --- |
| The product doesn't come back before the wait ends | "It didn't come back in time. Nothing was charged, and the hold was released." | The shop calls `CancelPaymentIntent` when the wait ends, and the provider releases the hold. |
| The buyer cancels the order | "You cancelled this order. Nothing was charged." | `CancelPaymentIntent`, as above. Once the shop has started capturing, the order can't be cancelled. |
| The buyer asks for something else before paying | The new order replaces the old one. A checkout still open for the old one shows "Something went wrong: ORDER_CLOSED" | The shop cancels the old order's payment intents, and the backend refuses the old checkout's next call. If the buyer pays for the old order anyway, for example in a payment form that was already open, the shop releases that payment at once and the checkout shows "Payment status: CANCELLED". |
| The buyer pays twice for one order, for example in two tabs | The second checkout shows "Payment status: CANCELLED" | The shop keeps the first payment it hears about and releases any other at once. |
| The bank declines the card | The provider's form shows the decline, and the buyer can pay with another card | Nothing is held, and the order is still waiting for payment. Try it with a declined card from [Stripe's testing documentation](https://docs.stripe.com/testing). |
| The buyer pays after the starter's checkout session has ended | "Something went wrong: NOT_FOUND" | The starter no longer knows the checkout, so it doesn't call `AuthorizePaymentIntent`, and the order is still waiting for payment. The provider may still hold the amount. The shop cancels that payment intent, which releases the hold, when the buyer pays in a new checkout, cancels the order, or asks for something else. |
| `AuthorizePaymentIntent` reports `AUTHORIZED` but `GetPaymentIntent` doesn't | The checkout shows the stored status, and the order is still waiting for payment | The backend log warns the merchant to check the payment in the provider's dashboard. |
| The capture times out, or AgentCore doesn't answer | "We're checking whether the payment went through. You won't be charged twice." until it settles | The shop reads the intent. If that fails too, the capture may have happened. The order stays open, and the shop tries again later with the same `clientToken`, which returns the first capture if there was one. It waits 30 seconds, then twice as long each time, up to 5 minutes, and never releases the hold without an answer. The backend log warns the merchant on every try. |
| The provider accepted the capture but AgentCore doesn't report it captured yet | "We're checking whether the payment went through. You won't be charged twice." until it settles | `CapturePaymentIntent` returns the capture as `CAPTURE_PENDING`, or as `CAPTURED` while the intent still reads `AUTHORIZED`. The money may have moved, so the shop never releases the hold. It reads the intent again later and, while it still reads `AUTHORIZED`, asks again with the same `clientToken`, which refreshes the capture. The backend log warns the merchant on every try. |
| The capture can't succeed | "We couldn't take the payment, so the order has ended and the hold was released." | The provider failed the capture, or AgentCore refused three spaced tries with the payment still held, for example with `ConflictException` or `AccessDeniedException`. The shop stops and calls `CancelPaymentIntent`, so the buyer's money isn't held for a capture that won't happen. The backend log warns the merchant on every refused try. If AgentCore refuses that too, a capture may still be going through: the shop reads the intent again, and keeps checking instead of saying the capture failed. A `FAILED` intent holds nothing, and the shop doesn't cancel it. |
| A release fails | The order still ends | The shop logs a warning and tries the release again later, waiting 30 seconds, then twice as long each time, up to 5 minutes, until AgentCore releases the hold or reports that the intent has ended. |
| The backend restarts while a payment is held | The order is gone | The shop keeps orders in memory only, so it no longer knows the hold. `npm run dev:server` restarts the backend whenever you edit a file. Release the hold by calling `CancelPaymentIntent` with the payment intent ID and user ID from the backend's `Payment held` log line, for example with the latest AWS CLI v2: `aws bedrock-agentcore cancel-payment-intent --payment-manager-arn <ARN> --payment-intent-id <ID> --user-id <user ID>`. Otherwise the provider releases it when the hold expires. A real shop keeps its orders in a database. |
| The model can't be reached | "The assistant couldn't help just now. Try again in a moment." | The backend logs the error's name, and the order stays as it was. |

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
   aws logs create-log-group --log-group-name /aws/bedrock-agentcore/runtimes/future-capture-agent
   ```

3. In `.env`, uncomment the three lines under "Observability", then restart `npm run dev:server`.

Use the demo, wait a minute or two, then open the CloudWatch console. Choose **GenAI
Observability**, then **Bedrock AgentCore**, then the **Agents** tab, and open the agent named
`future-capture-agent`. Each trace shows the request, the agent's reply and the trajectory of its model and
tool calls. ADOT also records each model call as a short trace of its own. The agent isn't listed
on the AgentCore console's Observability page, which shows agents hosted in AgentCore Runtime.

The backend's AWS credentials then also need `xray:PutTraceSegments`, which authorizes sending
spans to the X-Ray OTLP endpoint, and permission to write to the agent's log group. The spans hold
the request, the agent's reply, its system prompt and each tool's input and result. To keep that
text out of CloudWatch, also uncomment `AWS_REDACT_SPAN_ATTRIBUTES` in `.env`: the spans then show
`REDACTED` instead of the prompts, replies, system prompt and tool messages. The ADOT README
describes the setting.

## Security notes

The backend listens on `127.0.0.1` only. Every state-changing route of the demo's, including the
agent route and the store controls, accepts only requests from the exact origin in
`MERCHANT_A_ORIGIN`, with a JSON body of at most 16 KB; the agent request is at most 500
characters. These checks matter because a run spends model tokens on the server's AWS credentials,
and a page on any site can send requests to `localhost`. The starter's checkout routes keep their
own checks: the exact origin, a CSRF token and the checkout session. The store controls have no
sign-in because the demo only listens on this computer; a real shop never lets shoppers reach
anything like them.

`GET /api/shop` and `GET /api/order` change nothing and return no payment intent or user IDs. The
backend logs each held payment's payment intent and user ID, because the merchant needs both to
look the payment up later.

This agent needs no AgentCore Payments permissions. Its tools search the shop and choose a product,
and the backend places the order once the agent has finished. The demo runs on one set of AWS
credentials. In production, run the agent under its own role with only the Amazon Bedrock
permissions listed under [Prerequisites](#prerequisites), and keep the AgentCore Payments actions
on your backend's role, as
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
describes. That split works only with an `AWS_IAM` payment manager. This shop captures without the
buyer present, so call `CapturePaymentIntent` only after you fulfill the order, and consider giving
it to a separate fulfillment role.

If your checkout page sets a Content Security Policy, its `frame-src` must allow
`https://bedrock-agentcore.<region>.amazonaws.com`, or the browser blocks the approval widget.

The agent's reply is shown as text, never as HTML. Never commit `.env`, certificate keys, or
real connector or resource IDs.

## License

This sample is licensed under the Apache License 2.0.
