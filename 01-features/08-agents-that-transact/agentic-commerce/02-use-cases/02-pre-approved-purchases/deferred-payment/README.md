# Deferred payment (Pre-approved purchases)

This demo shows a purchase the buyer authorizes now and pays for later, with nobody at the screen.
The buyer asks an AI agent to buy a product when its price drops, or when it's back in stock, and
says the most they'll pay. They pre-approve that amount in the AgentCore Payments approval widget
and save a card, and nothing is charged. When the product is in stock at or below their
limit, the shop charges the saved card on its own.

It uses the pre-approved purchase mode: the buyer agrees to terms in advance, a trigger fires later, and the
payment has to stay within what the buyer allowed. It uses the SETUP capture strategy, which saves
a card now and charges it off-session later, up to an approved ceiling.

SETUP works with Stripe connectors only, so the demo runs with a Stripe connector, and it saves a
card. Instant and future capture work with the other providers too: the
[getting-started guides](../../../01-getting-started/02-single-psp-usage-guides/) cover instant
capture, and the [future capture demo](../../01-human-present-at-payment/future-capture/) covers capturing later.

## Why a merchant uses a deferred payment

The buyer commits now and the merchant charges when the moment comes: the price drop, the
restock, the item shipping from a pre-order. Nothing is held on the buyer's card in the meantime,
which suits a wait of unknown length. The approval sets a ceiling, and AgentCore refuses any
charge above it: the merchant can charge less than the limit but never more.

## What the agent, the shop and the buyer do

| Step | The agent | The shop | The buyer |
| --- | --- | --- | --- |
| 1. Ask | Reads the request, searches the shop, and chooses the product and the limit | Nothing | Says what to buy and the most they'll pay |
| 2. Approve | Nothing | Creates a SETUP payment intent with the limit as its ceiling | Sees the limit as the maximum total in the approval widget and chooses **Pre-approve** |
| 3. Save a card | Nothing | Opens the provider's save-card page, then reads the intent when the buyer is back | Saves a card on the provider's page. Nothing is charged |
| 4. Watch | Nothing | Checks the watch whenever a price or the stock changes, and on a timer | Can close the page, or stop the watch |
| 5. Buy | Nothing | When the product is in stock at or below the limit, charges the saved card once, at that price | Isn't there |

The agent sets the watch up and stops. It doesn't decide later whether to buy: the shop's rules
do, in [`src/server/watches.ts`](src/server/watches.ts). Unattended, the shop won't charge more
than the limit (AgentCore refuses that too), won't charge a product other than the one watched,
and won't charge twice. Each watch makes one charge, and every attempt at it sends the same
`clientToken`. A retry after a timeout therefore returns the first charge instead of making
another.

## What the buyer agrees to, and the status at each stage

The approval widget is titled "Pre-approve a future purchase". It shows the shop's name and the
limit as the maximum total, and tells the buyer they're charged only if the purchase happens. When
it returns `CONFIRMED`, AgentCore has recorded the buyer's approval of that ceiling for this
payment intent. The page passes the confirmed intent and version back, and the backend checks they
match the approval it asked for before it opens the save-card page.

The widget shows only the limit and the shop's name. A real shop also shows its own terms on its
checkout page before the buyer saves a card: when it charges, how often, and how it sets the
amount. It keeps a record of the buyer's agreement to them. This demo shows no terms. See
[Save a payment method for later charges](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-save-payment-method.html).

The buyer has 5 minutes to open the approval and 15 minutes to decide. After they approve,
`InitiatePaymentIntent` has to run within 15 minutes, and the page opens the save-card page straight
away. Once the card is saved, AgentCore sets no time limit on charging it. How long the shop keeps
watching is the shop's choice, set by `WATCH_MINUTES`.

Every status comes from AgentCore to the backend. The browser isn't involved when the money
moves, because nobody is watching it.

| Stage | Payment intent status | Watch |
| --- | --- | --- |
| Set up, waiting for approval | `CREATED` | `APPROVE` |
| Approved, waiting for a card | `SAVE_PENDING` | `SAVE_CARD` |
| Card saved | `SAVED` (read with `GetPaymentIntent` when the buyer is back and on the shop's regular check; there is no webhook) | `WATCHING` |
| Charged | `CAPTURED` at the limit, or `PARTIALLY_CAPTURED` below it, from `CapturePaymentIntent` | `BOUGHT` |
| Couldn't be charged | Three spaced tries turned down with the intent still `SAVED` and no charge pending (then `CANCELLED`, from `CancelPaymentIntent`) | `CHARGE_FAILED` |
| Cancelled | `CANCELLED`, from `CancelPaymentIntent`, which detaches the saved card | `EXPIRED`, `STOPPED` or `REJECTED` |

A `PARTIALLY_CAPTURED` intent has some ceiling left, and AgentCore doesn't let a charged SETUP
intent be cancelled. The shop never charges a watch twice, and the rest goes unused. AgentCore
cancels a SETUP intent only while it's `CREATED`, `SAVE_PENDING` or `SAVED`. After a decline or
`REAUTH_REQUIRED`, the intent is final and can't be charged, and the shop doesn't try to cancel it.

## The trigger

The shop's prices and stock live on the server. The **Store controls** at the bottom of the page
stand in for the merchant's catalogue or inventory system: set a lower price, or tick **In stock**,
and choose **Update**. The backend checks the watch at once and buys if it's ready. It also checks
on a 15-second timer, which ends a watch whose time is up and retries a charge that didn't finish
once its next try is due, whether or not the page is open.

In a real shop the catalogue or inventory system triggers the check, and shoppers can't reach it.

## How it works

The agent runs in the backend, on Amazon Bedrock (Claude Haiku 5.5) through the
[Strands Agents](https://strandsagents.com) SDK. It has two tools. `search_products` lists the
shop's products with today's price and stock, and `watch_product` chooses one product and a limit
from $1.00 up to today's price. The watch is set up only when the agent finishes.

```
shopper's request → agent (search_products, watch_product)
  → CreatePaymentIntent (SETUP, the limit as the ceiling) → CreateBuyerApprovalUrl → approval widget
  → InitiatePaymentIntent → the provider's save-card page → back to the shop
  → GetPaymentIntent (SAVED) → ... a price or stock change ...
  → CapturePaymentIntent (the buyer isn't there) → BOUGHT
```

The starter template's checkout takes an instant payment while the buyer is at the screen, which
this demo doesn't do. The demo therefore makes its own AgentCore calls, in
[`src/server/payments.ts`](src/server/payments.ts). It reuses the starter's configuration and its
exact-origin check, and it loads the AgentCore client and the Buyer Approval SDK from the starter's
folder, where the starter's README installs them, through
[`src/server/starter.ts`](src/server/starter.ts) and the alias in `vite.config.ts`.

| Path | What it is |
| --- | --- |
| `src/server/catalog.ts` | The shop's name and products, with prices and stock the store controls change |
| `src/server/payments.ts` | The SETUP calls: create, approval URL, save-card page, read, charge, cancel |
| `src/server/watches.ts` | The watch: its states, when to buy, the one charge, expiry and cancelling |
| `src/server/agent.ts` | The Strands agent and its two tools |
| `src/server/routes.ts` | The shop's routes, including the store controls |
| `src/server/app.ts` | Puts those pieces together |
| `src/server/main.ts` | Starts the backend on `127.0.0.1`, and checks the watch on a timer |
| `src/client/ShopPage.tsx` | The page: ask the assistant, see the watch, the products, and the store controls |
| `src/client/WatchCard.tsx` | The watch: approve, save a card, then the shop's progress |
| `src/client/approval.ts` | Mounts the approval widget with the Buyer Approval SDK |
| `src/client/StoreControls.tsx` | Change a product's price or stock |

The demo serves one shopper and keeps one watch at a time. A watch the buyer hasn't approved is
replaced by a new one; a watch the buyer has approved has to be stopped first, whether or not they
have saved a card yet.

## Prerequisites

You need Node.js 22 or later, and [mkcert](https://github.com/FiloSottile/mkcert) or another way
to serve `https://localhost`.

In AWS you need a payment manager and a Stripe payment connector for a Stripe test account. The
[Stripe guide](../../../01-getting-started/02-single-psp-usage-guides/stripe/) shows how to create
them. Saving a card needs more from Stripe than an instant payment:

- The restricted key needs **Checkout Sessions: Write** and **SetupIntents: Read**, on top of
  **Payment Intents: Write** and **Customers: Write**.
- Stripe Managed Payments must be off for the account. With it on, Stripe refuses the save-card
  page and `InitiatePaymentIntent` fails.

The backend uses the standard AWS credential chain. Those credentials need two sets of
permissions:

- The six AgentCore Payments operations this demo calls: `bedrock-agentcore:CreatePaymentIntent`,
  `bedrock-agentcore:CreateBuyerApprovalUrl`, `bedrock-agentcore:InitiatePaymentIntent`,
  `bedrock-agentcore:GetPaymentIntent`, `bedrock-agentcore:CapturePaymentIntent` and
  `bedrock-agentcore:CancelPaymentIntent`, on your payment manager's ARN,
  `arn:aws:bedrock-agentcore:<region>:<account>:payment-manager/<payment manager ID>`. The
  [merchant backend policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout-backend)
  has four of them. This demo adds `CreatePaymentIntent`, because its backend creates the payment
  intent, and `CancelPaymentIntent`, to end a watch.
- `bedrock:InvokeModel*` on the Claude Haiku 5.5 inference profile, and on the Claude Haiku 5.5
  foundation model in each Region the profile can route to. You also need access to the model
  enabled in your Region. See
  [Prerequisites for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).

The default model ID, `us.anthropic.claude-haiku-5-5`, is the US cross-Region inference profile.
Outside the US, set `AGENT_MODEL_ID` to your geography's profile or the global one
(`global.anthropic.claude-haiku-5-5`).

## Install

The demo loads the AgentCore client and the Buyer Approval SDK from the starter template's folder:

1. In [`01-front-end-checkout-starter-template`](../../../01-getting-started/01-front-end-checkout-starter-template/),
   follow its README to install its dependencies, including the Buyer Approval SDK and the
   AgentCore JavaScript client.
2. In this folder, run `npm install`.

## Configure

```bash
cp env-sample.txt .env
mkcert -install && mkcert -cert-file localhost.pem -key-file localhost-key.pem localhost
```

In `.env`, set `AGENTCORE_PAYMENT_MANAGER_ARN` and `STRIPE_PAYMENT_CONNECTOR_ID`. `WATCH_MINUTES`
sets how long a watch lasts, from 1 to 1440 minutes.

## Run

```bash
npm run dev:server   # backend on 127.0.0.1:8787 (or PORT)
npm run dev:client   # https://localhost:5173, which passes /api requests to the backend at the same PORT
```

Open `https://localhost:5173` and ask, for example, "Buy the espresso machine for me if it drops
below $200", or pick one of the examples. The agent replies with the product and the limit, and
the page shows the watch. Then:

1. Choose **Approve up to $200.00**, then **Pre-approve** in the widget.
2. On Stripe's page, save Stripe's **Visa** test card from its
   [testing documentation](https://docs.stripe.com/testing) with any future expiry and any CVC.
   Stripe sends you back to the shop, which shows that it's watching.
3. In **Store controls**, set the espresso machine's price to 199 and choose **Update**. The shop
   buys it for you at once, and the watch shows the amount charged and an order reference.

To watch a watch run out, set `WATCH_MINUTES=2` in `.env` and restart the backend.

To check the code, run `npm run verify`. It type-checks and builds the client.

## When things don't go to plan

| What happens | What the buyer sees | What happens behind it |
| --- | --- | --- |
| The price never drops, or the product doesn't come back, before the watch ends | "The watch ended before it was ready to buy. Nothing was charged, and your saved card was removed." | The shop calls `CancelPaymentIntent` when the watch runs out, and AgentCore detaches the saved card. |
| The buyer stops the watch | "You stopped this watch. Nothing was charged." | `CancelPaymentIntent`, as above. |
| The buyer cancels in the approval widget | "You cancelled the approval, and nothing was set up or charged. Ask the assistant again to start a new watch." | The widget returns `REJECTED`. The backend checks with `GetPaymentIntent` that AgentCore reports the approval rejected, then calls `CancelPaymentIntent` and ends the watch. A new request to the assistant sets up a new watch, with a new payment intent, instead of a new approval for the one the buyer turned down. If AgentCore can't be read at that moment, the watch stays open and the page offers **Try again**. |
| The approval times out | "The approval timed out before you approved." and **Try again** | The widget returns `EXPIRED`. **Try again** asks AgentCore for a new approval URL for the same payment intent. |
| The approval widget closes before it reports the buyer's decision, for example when the page reloads | The watch moves on by itself: to **Save a card** after an approval, or to the cancelled message after a cancellation | AgentCore records the decision before the widget reports it. The backend reads it with `GetPaymentIntent` on its 15-second check and before it creates another approval URL, and never asks the buyer to decide again. |
| Stripe's save-card page doesn't open after the buyer approves | "Something went wrong. Try again in a moment.", and the watch asks them to save a card, with **Save a card** | `InitiatePaymentIntent` failed. The approval stays recorded. **Save a card** calls it again with the same `clientToken` instead of asking for a new approval, which AgentCore doesn't make for an approved intent. Initiate has to succeed within 15 minutes of the approval. |
| The buyer leaves Stripe's page without saving a card | The watch still asks them to save a card, with **Save a card** | `GetPaymentIntent` still reports `SAVE_PENDING`. **Save a card** opens the same Stripe page again. |
| The save-card page expires, or is completed without a card | "Your card wasn't saved, and nothing was set up." | `GetPaymentIntent` reports `SAVE_FAILED`, which is final. A card Stripe rejects on its page doesn't do this: the page stays open for another card, and the intent stays `SAVE_PENDING`. |
| The bank declines the charge | "Your bank declined the payment, and nothing was charged." | `CapturePaymentIntent` fails, and `GetPaymentIntent` reports `PAYMENT_DECLINED`. Try it by saving the **Decline after attaching** card from Stripe's [testing documentation](https://docs.stripe.com/testing), which saves but declines charges. |
| The bank wants the buyer to confirm the charge | "Your bank wants you to confirm this payment, which the shop can't do for you." | `GetPaymentIntent` reports `REAUTH_REQUIRED`. Nobody is there to confirm. |
| The charge times out, or AgentCore doesn't answer | "We're checking whether the payment went through. You won't be charged twice." until it settles | The shop reads the intent. If that fails too, the charge may have happened. The watch stays open, the buyer can't start another one, and the shop tries again later with the same `clientToken`, which returns the first charge if there was one. It waits 30 seconds, then twice as long each time, up to 5 minutes, and never ends the watch without an answer. The backend log warns the merchant on every try, with when the outcome became unknown. |
| Stripe accepts the charge but is still processing it | "We're checking whether the payment went through. You won't be charged twice." until it settles | `CapturePaymentIntent` returns the capture as `CAPTURE_PENDING`, and the intent stays `SAVED`. The shop calls it again later with the same `clientToken`, which doesn't charge again, until the capture settles. These tries don't count towards giving up, and the shop doesn't cancel. |
| A try ends with a throttle, a server error, a timeout or a network error, and AgentCore reports the intent still `SAVED` | "We're buying it for you now…" until it settles | The charge may still be in progress. The shop tries again later, waiting longer each time, and these tries don't count towards giving up. The backend log says so on each try. |
| The charge still hasn't gone through after three tries | "We couldn't charge your card, and the watch has ended. Ask the assistant again to start a new watch." | After three spaced tries that end in any other error, such as `ValidationException` or `ConflictException`, or in a plain answer that the intent is still `SAVED` with no charge pending, the shop stops trying and calls `CancelPaymentIntent`, which detaches the saved card. If AgentCore refuses the cancel, a charge may still be going through: the shop reads the intent again, and keeps checking instead of saying the charge failed. |
| The model can't be reached | "The assistant couldn't help just now. Try again in a moment." | The backend logs the error's name, and any watch stays as it was. |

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
   aws logs create-log-group --log-group-name /aws/bedrock-agentcore/runtimes/deferred-payment-agent
   ```

3. In `.env`, uncomment the three lines under "Observability", then restart `npm run dev:server`.

Use the demo, wait a minute or two, then open the CloudWatch console. Choose **GenAI
Observability**, then **Bedrock AgentCore**, then the **Agents** tab, and open the agent named
`deferred-payment-agent`. Each trace shows the request, the agent's reply and the trajectory of its model and
tool calls. ADOT also records each model call as a short trace of its own. The agent isn't listed
on the AgentCore console's Observability page, which shows agents hosted in AgentCore Runtime.

The backend's AWS credentials then also need `xray:PutTraceSegments`, which authorizes sending
spans to the X-Ray OTLP endpoint, and permission to write to the agent's log group. The spans hold
the request, the agent's reply, its system prompt and each tool's input and result. To keep that
text out of CloudWatch, also uncomment `AWS_REDACT_SPAN_ATTRIBUTES` in `.env`: the spans then show
`REDACTED` instead of the prompts, replies, system prompt and tool messages. The ADOT README
describes the setting.

## Security notes

The backend listens on `127.0.0.1` only. Every state-changing route, including the agent route and
the store controls, accepts only requests from the exact origin in `MERCHANT_A_ORIGIN`, with a JSON
body of at most 16 KB; the agent request is at most 500 characters. These checks matter because a
run spends model tokens on the server's AWS credentials, and a page on any site can send requests
to `localhost`. The store controls have no sign-in because the demo only listens on this computer;
a real shop never lets shoppers reach anything like them.

The approval URL and Stripe's save-card URL each let whoever holds them act for the buyer. The
backend sends them to the page and never logs them. It sends the buyer only to a save-card page on
`checkout.stripe.com`. `GET /api/shop` and `GET /api/watch` change nothing and return no payment
intent or user IDs. The backend logs each watch's payment intent and user ID when it's set up,
because the merchant needs both to look the intent up later.

This agent needs no AgentCore Payments permissions. Its tools search the shop and choose a product
and a limit, and the backend sets up the watch once the agent has finished. The page asks the
backend for the approval URL, and the agent never sees it. The demo runs on one set of AWS
credentials. In production, run the agent under its own role with only the Amazon Bedrock
permissions listed under [Prerequisites](#prerequisites), and keep the AgentCore Payments actions
on your backend's role, as
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
describes. That split works only with an `AWS_IAM` payment manager. Any caller with
`CapturePaymentIntent` can charge the saved card up to the limit without the buyer, so grant it
only to the code that charges for orders.

If your checkout page sets a Content Security Policy, its `frame-src` must allow
`https://bedrock-agentcore.<region>.amazonaws.com`, or the browser blocks the approval widget.

The agent's reply is shown as text, never as HTML. Never commit `.env`, certificate keys, or
real connector or resource IDs.

## License

This sample is licensed under the Apache License 2.0.
