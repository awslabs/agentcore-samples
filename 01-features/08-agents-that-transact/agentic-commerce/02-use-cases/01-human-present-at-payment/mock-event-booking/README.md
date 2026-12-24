# Mock event booking (Human present at payment)

This demo shows a booking for particular seats. An AI agent picks a performance and seats from
the seat map, the store holds those seats for a few minutes, and the buyer approves the purchase
in the AgentCore Payments approval widget and starts paying before the hold runs out. The payment
intent carries one line item for each seat.

It uses the human present at payment purchase mode: the buyer is at the screen and approves
each purchase as it happens. It is built on the
[front-end checkout starter template](../../../01-getting-started/01-front-end-checkout-starter-template/),
which keeps the payment provider behind its payment wrapper. The demo has no provider-specific
code, and it has run on Stripe, PayPal and Amazon Pay with only `.env` changed.

## What the agent, the store and the buyer do

| Step | The agent | The store | The buyer |
| --- | --- | --- | --- |
| 1. Choose | Reads the request, searches the performances, reads the seat map, and picks free seats that fit the party, the budget and any seating preference | Nothing | Describes what they'd like to see and where they'd like to sit |
| 2. Hold | Nothing | Takes those seats out of sale for `HOLD_MINUTES` and shows them on the seat map with a countdown | Sees the seats on the map and the time left |
| 3. Approve | Nothing | Refuses to go on once the hold has run out | Sees each seat and its price on the checkout page, then reviews the store, the number of seats and the total in the approval widget, and approves |
| 4. Pay | Nothing | Keeps the seats held while the buyer pays | Pays in the provider's payment form |
| 5. Confirm | Nothing | Books the seats only when `AuthorizePaymentIntent` reports the payment taken and `GetPaymentIntent` confirms it | Sees the payment status and a booking reference |

The order has one line per seat, named with the performance, the row and the seat number, at that
seat's price. The starter's checkout page lists those lines before the buyer continues. The payment
intent the buyer approves records each seat as a line item, with its SKU, a quantity of 1 and the
seat's price; the names stay in the shop. When the widget returns `CONFIRMED`, AgentCore has
recorded the buyer's approval; the buyer hasn't paid yet. Only the status that
`AuthorizePaymentIntent` returns to the backend says whether they paid. The browser never decides
that a payment succeeded and never sends a seat, a price or an amount: the server holds the seats,
and only the agent's selection creates a hold.

## The hold and the approval

The demo has two clocks, and the buyer has to beat the shorter one.

The store's hold starts when the agent finishes and lasts `HOLD_MINUTES`, 10 by default. The hold is
the merchant's own reservation. AgentCore Payments has no seat or inventory hold of its own, and a
payment intent doesn't expire on the merchant's schedule. The backend therefore checks the hold at
each step that can lead to money moving:

- `POST /api/checkout`, before the starter creates the payment intent.
- `CreateBuyerApprovalUrl`, each time the page asks for an approval attempt.
- `InitiatePaymentIntent`, after the buyer approves and before the provider's payment form opens.

Once `InitiatePaymentIntent` returns, the buyer can pay in the provider's form, and the store can
no longer stop the money moving. The hold stops running out at that point, and the payment window
takes over. `RETURN_STATE_TTL_MINUTES` (15 by default) sets it, because that's how long the starter
template will still complete a payment it started:

- Each payment that starts has the full window to finish, and the seats stay held until it has.
- A buyer who leaves the payment form can pay for the same seats in a new checkout, but only
  within the window after the first payment started. The seats are therefore held for at most
  twice the window, and every payment the starter can still complete finishes while they're held.
- A payment that fails to start doesn't count. When none is left, the hold goes back to its own
  countdown.

The agent can't swap the seats for others while a payment can still finish.

The approval widget shows its own time limit, which can be longer than the hold. A buyer who
approves after the hold has run out gets no payment form, and nothing is charged.

## How it works

The theatre is a small house: rows A to F with ten seats each and an aisle between seats 5 and 6.
The front, middle and back rows have different prices, and some seats are sold before the demo
starts. The same seats are sold on every run, and the dates move with today's date.

The agent runs in the backend, on Amazon Bedrock (Claude Haiku 5.5) through the
[Strands Agents](https://strandsagents.com) SDK. It has three tools. `search_performances` finds
performances with their dates, prices and seats free. `seat_map` lists the free seats in each row
of one performance, with the row's price and where the aisles are. `select_seats` selects seats
by their IDs, such as `C5`. The model decides which seats fit the request, for example two seats
side by side in the middle rows. The tools enforce the rules the model can't be trusted with: only
seats that exist and are free, at their listed prices, and at most 6 of them. The selection
becomes a hold only when the agent finishes, and a new hold replaces the buyer's previous one.

From there the starter template takes over, unchanged, and the demo checks the hold at the steps
marked `*`:

```
shopper's request → agent (search_performances, seat_map, select_seats) → hold kept by the server
  → CreatePaymentIntent* (one line per seat) → CreateBuyerApprovalUrl* → approval widget
  → InitiatePaymentIntent* (the payment window starts) → provider's payment form
  → AuthorizePaymentIntent → GetPaymentIntent confirms the payment → the seats are booked
```

The starter's checkout routes make their AgentCore calls through a client they are given. The
demo gives them the starter's own client wrapped in [`src/server/hold-guard.ts`](src/server/hold-guard.ts),
which refuses a call once the hold has ended and records the status AgentCore returns. When
`AuthorizePaymentIntent` reports the payment taken, the demo reads the stored status with
`GetPaymentIntent` before it books the seats, as a merchant does before fulfilling an order. With
instant capture that status is `CAPTURED`. `AUTHORIZED` and `PARTIALLY_CAPTURED` also book the
seats, because the starter's checkout page treats them as finished too. A refusal is a `409` with
a code such as `HOLD_EXPIRED`. The starter's checkout page shows that code, and the demo's banner
above the page says in plain words what happened.

The demo imports the starter's checkout page, payment wrapper, and server routes instead of
copying them. The client reaches them through the `@starter` alias in `vite.config.ts`, and the
server through [`src/server/starter.ts`](src/server/starter.ts).

| Path | What it is |
| --- | --- |
| `src/server/playhouse.ts` | The theatre: its name, shows, performances, seat map, prices, and the seats sold before the demo starts |
| `src/server/holds.ts` | The hold: seats out of sale, its expiry, the payment window, the seat map, and the booking |
| `src/server/checkout-hold.ts` | Gives each checkout request its own hold and order, which the starter's checkout reads |
| `src/server/hold-guard.ts` | The starter's AgentCore client, wrapped to check the hold and to book once `GetPaymentIntent` confirms the payment |
| `src/server/agent.ts` | The Strands agent and its three tools |
| `src/server/booking-routes.ts` | `GET /api/performances`, `GET /api/hold`, `POST /api/agent/book`, and the hold check on `POST /api/checkout` |
| `src/server/app.ts` | Puts those pieces in front of the starter's checkout routes |
| `src/server/main.ts` | Starts the backend on `127.0.0.1` |
| `src/client/booking/PlayhousePage.tsx` | The storefront: describe, see the seats on the map and the countdown, go to checkout |
| `src/client/booking/SeatMapView.tsx` | The seat map, with the buyer's seats marked |
| `src/client/booking/HoldBanner.tsx` | The hold's status above the starter's checkout page |
| `src/client/booking/useHold.ts` | Reads the hold from the backend and counts down between reads |
| `src/client/App.tsx` | The storefront, then the banner and the starter's `CheckoutPage` |

Every browser that opens the store shares one hold, because the starter template takes a single
order from its configuration. Treat the demo as serving one shopper at a time. Each checkout
charges the hold it started with: if the agent holds other seats in another tab while a checkout
is being created, that checkout still shows and charges its own seats, and the backend then
refuses to take it any further.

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
- `bedrock:InvokeModel*` on the Claude Haiku 5.5 inference profile, and on the Claude Haiku 5.5
  foundation model in each Region the profile can route to. You also need access to the model
  enabled in your Region. See
  [Prerequisites for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).

The default model ID, `us.anthropic.claude-haiku-5-5`, is the US cross-Region inference profile.
Outside the US, set `AGENT_MODEL_ID` to your geography's profile or the global one
(`global.anthropic.claude-haiku-5-5`).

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
starter template's `env-sample.txt` explains each provider's settings. `HOLD_MINUTES` sets how
long a hold lasts, from 1 to 60 minutes.

## Run

```bash
npm run dev:server   # backend on 127.0.0.1:8787 (or PORT): the demo's routes and the starter's checkout routes
npm run dev:client   # https://localhost:5173, which passes /api requests to the backend at the same PORT
```

Open `https://localhost:5173`. Describe what you'd like to see and where you'd like to sit, for
example "Two seats together for The Lighthouse Keeper, in the middle rows", or pick one of the
examples. The agent replies with the performance and seats it chose, and the store shows them on
the seat map with the time left on the hold. Choose **Pay for your seats**, then **Continue to
checkout** on the starter's page, which lists each seat with its price. The approval widget shows
the number of seats and the total. Approve, and pay with one of your provider's test payment
methods. The page then shows the payment status,
which is `CAPTURED` when the payment went through, and the banner above it shows a booking
reference.

To watch a hold run out, set `HOLD_MINUTES=1` in `.env` and restart the backend.

To check the code, run `npm run verify`. It type-checks and builds the client.

## When things don't go to plan

The buyer has 5 minutes to open the approval and 15 minutes to decide. After they approve,
`InitiatePaymentIntent` and `AuthorizePaymentIntent` have to run within 15 minutes, which means the
buyer has that long to pay in the provider's form. With Stripe, `AuthorizePaymentIntent` still
records a payment the buyer confirmed in the form after that. The starter's checkout session also
ends `SESSION_TTL_MINUTES` after checkout starts, and the payment has to finish before then too. A
buyer can start paying until the hold ends, and start again within `RETURN_STATE_TTL_MINUTES`. The
backend therefore won't start unless `SESSION_TTL_MINUTES` is at least `HOLD_MINUTES` plus twice
`RETURN_STATE_TTL_MINUTES`, plus 2 minutes for the payment calls themselves, and `env-sample.txt`
sets 45. The backend waits up to 50 seconds for `InitiatePaymentIntent`, which keeps two payment
starts within those 2 minutes.

| What happens | What the buyer sees | What happens behind it |
| --- | --- | --- |
| No free seats fit the request | The agent says nothing fits, and "The assistant didn't hold any seats for that request." | The agent selected nothing, and any earlier hold stays as it was. |
| The hold runs out before checkout | "This hold ran out, and the seats went back on sale. Ask the assistant again to choose seats." | The seats go back on sale, and the backend refuses `POST /api/checkout` with `HOLD_EXPIRED`. |
| The hold runs out while the approval widget is open | The widget still takes the approval. The page then shows "Something went wrong: HOLD_EXPIRED", and the banner says the hold ran out and the seats went back on sale | AgentCore records the approval, but the backend refuses `InitiatePaymentIntent`. No payment form opens, and nothing is charged. |
| The buyer takes too long to approve, while the hold lasts | "Payment approval expired." and **Try again** | The widget returns `EXPIRED`. **Try again** asks AgentCore for a new approval, which the backend allows while the hold lasts. |
| The buyer cancels in the approval widget | "Payment approval was declined." and **Try again** | The widget returns `REJECTED`, nothing is charged, and the hold keeps counting down. |
| AgentCore takes more than 50 seconds to start the payment | "Something went wrong: AGENTCORE_TIMEOUT" and **Try again** | The backend stops waiting and treats it as a failed start. No payment form opens and nothing is charged. The hold goes back to its own countdown, and **Try again** starts the payment again while the hold lasts. |
| The provider declines the payment method | The provider's form shows why and stays open | Payment has started. The seats stay held while the buyer corrects the details or uses another payment method. |
| The buyer leaves the payment form with **Back to the performances** | "You've started paying. These seats stay held for up to another …" and **Back to checkout** | The seats stay held while a started payment can still finish. **Back to checkout**, or **Start over** on the checkout page, starts a new checkout for the same seats. Choosing other seats has to wait until these are released. |
| The buyer comes back after the window for new payments has passed | The store says the time to start a new payment has passed, and offers no checkout | The backend refuses new checkouts and payments for the hold with `PAYMENT_WINDOW_CLOSED`. The seats go back on sale once the last started payment's window ends. |
| The payment is captured | "You're booked: …" with a booking reference | `AuthorizePaymentIntent` returned `CAPTURED`, `GetPaymentIntent` confirmed it, and the backend sold the seats. |
| Two checkouts for the same seats are both paid, for example in two browsers | Both pages show the booking | The seats are booked once. The backend logs a warning that names the other payment intent, to refund in your provider's dashboard. |
| The seats went while the agent was choosing | "Those seats went while the assistant was choosing. Try asking again." | The agent's selection couldn't become a hold, and the previous hold stays as it was. |
| The model can't be reached | "The assistant couldn't find seats just now. Try again in a moment." | The backend logs the error's name, and the hold stays as it was. |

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
   aws logs create-log-group --log-group-name /aws/bedrock-agentcore/runtimes/mock-event-booking-agent
   ```

3. In `.env`, uncomment the three lines under "Observability", then restart `npm run dev:server`.

Use the demo, wait a minute or two, then open the CloudWatch console. Choose **GenAI
Observability**, then **Bedrock AgentCore**, then the **Agents** tab, and open the agent named
`mock-event-booking-agent`. Each trace shows the request, the agent's reply and the trajectory of its model and
tool calls. ADOT also records each model call as a short trace of its own. The agent isn't listed
on the AgentCore console's Observability page, which shows agents hosted in AgentCore Runtime.

The backend's AWS credentials then also need `xray:PutTraceSegments`, which authorizes sending
spans to the X-Ray OTLP endpoint, and permission to write to the agent's log group. The spans hold
the request, the agent's reply, its system prompt and each tool's input and result. To keep that
text out of CloudWatch, also uncomment `AWS_REDACT_SPAN_ATTRIBUTES` in `.env`: the spans then show
`REDACTED` instead of the prompts, replies, system prompt and tool messages. The ADOT README
describes the setting.

## Security notes

The backend listens on `127.0.0.1` only. It accepts `POST /api/agent/book` only from the exact
origin in `MERCHANT_A_ORIGIN`, with a JSON body of at most 16 KB and a request of at most 500
characters. These checks matter because a run spends model tokens on the server's AWS
credentials, and a page on any site can send requests to `localhost`. The starter template applies
the same origin check, plus a CSRF token, to its checkout routes. `GET /api/performances` and
`GET /api/hold` change nothing and return no session, payment intent or connector IDs.

This agent needs no AgentCore Payments permissions. Its tools search the performances, read the
seat map and hold seats, and the starter template's checkout routes make every payment call once
the buyer checks out. The agent never sees the approval URL. The demo runs on one set of AWS
credentials. In production, run the agent under its own role with only the Amazon Bedrock
permissions listed under [Prerequisites](#prerequisites), and keep the AgentCore Payments actions
on your checkout backend's role, as
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
describes. That split works only with an `AWS_IAM` payment manager.

If your checkout page sets a Content Security Policy, its `frame-src` must allow
`https://bedrock-agentcore.<region>.amazonaws.com`, or the browser blocks the approval widget.

The agent's reply is shown as text, never as HTML. Never commit `.env`, certificate keys, or
real connector or resource IDs.

## License

This sample is licensed under the Apache License 2.0.
