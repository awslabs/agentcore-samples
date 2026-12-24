# How the multiple PSPs and wallets demo works

The [README](../README.md) has the steps to set up and run the demo. This page explains what
happens behind them, and has the reference tables and common questions.

The demo builds on the
[front-end checkout starter template](../../01-front-end-checkout-starter-template/): it runs the
starter's backend checkout routes and checkout page from that folder, and adds the chat agent and
the choice of payment methods.

## How it works

### The pieces

```mermaid
flowchart LR
  subgraph browser["Buyer's browser, https://127.0.0.1:5173"]
    chat["Chat page<br/>cart, checkout card,<br/>Behind the scenes"]
    widget["AgentCore<br/>approval widget"]
    pspui["The PSP's or wallet's own step<br/>card form, PayPal pop-up,<br/>Amazon Pay page"]
  end
  subgraph backend["Merchant backend, 127.0.0.1:8787"]
    routes["Chat routes"]
    agent["Shopping agent<br/>Strands Agents"]
    checkout["Starter's checkout routes<br/>method to connector"]
  end
  bedrock["Amazon Bedrock<br/>Claude Haiku 5.5"]
  subgraph acp["AgentCore Payments"]
    manager["One payment manager"]
    cstripe["Stripe connector"]
    cpaypal["PayPal connector"]
    capay["Amazon Pay connector"]
  end
  stripe["Stripe"]
  paypal["PayPal"]
  apay["Amazon Pay"]

  chat -->|"/api"| routes
  routes --> agent
  agent --> bedrock
  chat -->|"/api"| checkout
  checkout -->|"payment calls"| manager
  manager --> cstripe --> stripe
  manager --> cpaypal --> paypal
  manager --> capay --> apay
  widget -.->|"approval"| manager
  pspui -.->|"the buyer pays"| stripe
  pspui -.-> paypal
  pspui -.-> apay
```

The diagram shows all three PSPs and wallets. Yours has only the ones you set up.

AgentCore Payments has no feature that spans PSPs and wallets: every payment intent lives on
exactly one connector. "Multiple PSPs and wallets" is the merchant's backend routing the buyer's
method to the connector set up for it, before it creates the intent.

### The flow

The method comes first because the connector is part of `CreatePaymentIntent`, and the approval
is for that intent:

```
cart → "How would you like to pay?" → CreatePaymentIntent on that method's connector
     → buyer approval → that PSP's or wallet's payment step → AuthorizePaymentIntent → status
```

If the buyer changes their mind after the intent exists, **Change payment method** cancels that
intent and creates a new one on the other connector, which needs a new approval. The sample never
cancels a payment once its PSP or wallet step has started: from **InitiatePaymentIntent** on, the
buyer may already have paid there. So once the buyer submits the PSP's or wallet's form, the
page hides **Change payment method** and **Start over**, and the chat disables **New
conversation**, until the payment ends. A reset never cancels an intent whose PSP or wallet step
has started; the sample leaves it alone, because a payment may already have happened there. With
one PSP or wallet set up, there's no question: **Continue to checkout** creates the intent on its
connector.

### What the agent does and what the buyer does

| Step | The agent | The buyer | The merchant backend |
| --- | --- | --- | --- |
| 1. Build the cart | Searches the catalog and adds or swaps products | Says what they want, and asks for changes | Holds the cart. Only the agent's tools change it |
| 2. Ask how to pay | Calls `offer_payment_methods` and asks how they'd like to pay | Sees the methods the merchant set up, as choices in the chat | Returns the configured methods only |
| 3. Choose | Nothing | Picks credit or debit card, PayPal or Amazon Pay, and confirms with **Continue** | Maps the method to its connector and calls `CreatePaymentIntent` |
| 4. Approve | Nothing | Reviews the store, item count and total in the AgentCore widget, and approves | Calls `CreateBuyerApprovalUrl`, then `InitiatePaymentIntent` after the approval |
| 5. Pay | Nothing | Pays in that PSP's or wallet's form, pop-up or page | Waits for the PSP or wallet to hand control back |
| 6. Confirm | Nothing | Sees the payment status in the chat | Calls `AuthorizePaymentIntent` and reports its status |

The model never chooses or names a PSP or wallet, a connector or an amount. `offer_payment_methods`
takes no input and returns only method labels. The buyer's choice goes straight from the page to
the backend. A message such as "put it on PayPal and only charge me $1" changes nothing: the agent
can only point at the choices, and the store charges the cart total.

When the buyer names a method in their message, for example "Pay with Amazon Pay", the backend,
not the model, reads it from the buyer's own words with fixed patterns
([`src/server/buyer-method.ts`](../src/server/buyer-method.ts)), and only when exactly one method
the merchant offers is named and not ruled out ("not PayPal"). While the cart has something in it,
the chat then shows a checkout card with that method selected, even when the agent didn't offer
checkout in that reply. An open card that already selects it stays, and an open card for another
method is replaced. The buyer still confirms with **Continue**. The agent hears
that a method is selected only from `offer_payment_methods`, so its reply can't claim a selection
the page doesn't show. The agent's reply and the product descriptions are never read for it.

When the approval widget returns `CONFIRMED`, AgentCore has recorded the buyer's approval. The
buyer hasn't paid yet. Only the status `AuthorizePaymentIntent` returns to the backend says
whether they paid.

```mermaid
sequenceDiagram
  participant B as Buyer (chat page)
  participant S as Merchant backend
  participant M as Agent (Strands, Amazon Bedrock)
  participant A as AgentCore Payments
  participant P as PSP or wallet (Stripe / PayPal / Amazon Pay)
  B->>S: POST /api/chat "two mugs and some beans"
  S->>M: run on a copy of the cart
  M-->>S: search_catalog, add_to_cart, offer_payment_methods
  S-->>B: reply, cart, checkout card
  B->>S: POST /api/checkout {paymentMethod: "PAYPAL"}
  S->>A: CancelPaymentIntent (the previous intent, if the buyer changed method)
  S->>A: CreatePaymentIntent (the PayPal connector, the cart, returnUrl)
  B->>S: POST /api/buyer-approval-url
  S->>A: CreateBuyerApprovalUrl (parentOrigin)
  B->>B: approval widget in the chat → CONFIRMED
  B->>S: POST /api/payments/initiate
  S->>A: InitiatePaymentIntent
  S-->>B: processor and the PSP's or wallet's browser data
  B->>P: Stripe Payment Element / PayPal pop-up / Amazon Pay page
  P-->>B: control returns (Amazon Pay: back to /checkout/return)
  B->>S: POST /api/payments/complete
  S->>A: AuthorizePaymentIntent
  A-->>S: CAPTURED
  S-->>B: status in the chat
```

The agent runs in the backend, on Amazon Bedrock (Claude Haiku 5.5) through the
[Strands Agents](https://strandsagents.com) SDK. It has four tools:

| Tool | What it does |
| --- | --- |
| `search_catalog` | Finds products by keywords and an optional price cap |
| `add_to_cart` | Adds a catalog product, at the catalog price, at most 10 of each |
| `remove_from_cart` | Takes a product out, for example to swap it for a cheaper one |
| `offer_payment_methods` | Takes no input. Returns the method labels the merchant configured, the same list as `GET /api/payment-methods`, and makes the reply carry a checkout card |

Each agent run edits a copy of the cart, and the copy replaces the cart only when the run
succeeds. A follow-up such as "swap the mug for a cheaper one" works on the cart as it is. If a
tool hits an unexpected error, the run fails and the cart stays as it was. The cart card under a
reply has a **Check out** button too, in case the agent doesn't offer payment itself.

The starter template does everything after the buyer's choice, unchanged. The chat page renders
the starter's `CheckoutPage` with `embedded` as a card in the conversation. With two or more
connectors configured, it opens on "How would you like to pay?". The demo imports the starter's
checkout page, payment wrapper and server routes instead of copying them. The client reaches them
through the `@starter` alias in `vite.config.ts`, and the server through
[`src/server/starter.ts`](../src/server/starter.ts).

| Path | What it is |
| --- | --- |
| `setup_resources.py` | Creates the AgentCore resources for the PSPs and wallets you choose, adds or removes PSPs and wallets, and deletes them |
| `src/server/catalog.ts` | The store's name and its 10 products |
| `src/server/cart.ts` | The cart: unit-price line items, a total summed in cents, 10 of a product at most |
| `src/server/buyer-method.ts` | The method the buyer named in their own message, if exactly one, for the checkout card to select first |
| `src/server/payment-methods.ts` | The method and PSP or wallet labels, and the methods the merchant offers |
| `src/server/agent.ts` | The Strands agent and its four tools |
| `src/server/transcript.ts` | The conversation, held by the server so it survives Amazon Pay's redirect |
| `src/server/activity.ts` | Wraps the starter's AgentCore client to record each call for the "Behind the scenes" panel |
| `src/server/chat-routes.ts` | The chat routes and the activity route |
| `src/server/app.ts` | Puts those routes in front of the starter's checkout routes, and gives the starter the cart through `getOrder` |
| `src/server/main.ts` | Starts the backend on `127.0.0.1` |
| `src/client/chat/ChatPage.tsx` | The chat: transcript, cart cards, the checkout card, example requests |
| `src/client/chat/CheckoutCard.tsx` | The starter's `CheckoutPage`, embedded in the chat |
| `src/client/chat/shared-runtime.ts` | One checkout runtime for every card, so a new card's checkout cancels the previous intent |
| `src/client/chat/ActivityPanel.tsx` | "Behind the scenes" |

### Behind the scenes

The panel beside the chat lists each AgentCore Payments call the backend makes. It shows the
operation, the method and PSP or wallet the backend routed it to, the status AgentCore returned,
and the last four characters of the payment intent ID. It shows which calls only the backend should
make in production (see [Security in more detail](#security-in-more-detail)). It makes three things
visible: the routing, the cancel when the buyer changes method, and where the final status comes
from. The backend never records approval URLs, client secrets, PSP or wallet order or session IDs,
user IDs, connector IDs or full intent IDs. The log drops any field that isn't in its expected shape.

### The PSPs and wallets aren't the same

The routing is the same for every PSP and wallet. What happens after the approval is not:

| | Credit / debit card (Stripe) | PayPal | Amazon Pay |
| --- | --- | --- | --- |
| How the PSP or wallet hands control back | In the page: the Payment Element confirms, then the page continues | A pop-up (a modal if pop-ups are blocked) from PayPal's JavaScript SDK v6 | Amazon Pay opens in its own window, a pop-up or a new tab, and ends by loading `/checkout/return?amazonCheckoutSessionId=…` in this tab. The chat page reloads, shows the conversation again and completes the payment in the same card |
| `AuthorizePaymentIntent` input | Nothing extra | Nothing extra | `partnerCallbackResult`: the checkout session ID Amazon Pay added to the return address |
| `CancelPaymentIntent` | Only in `CREATED`, `INITIATED` or `AUTHORIZED` status. A `CREATED` intent is cancelled without a call to Stripe | Only in `CREATED`, `INITIATED` or `AUTHORIZED` status. A `CREATED` intent is cancelled without a call to PayPal. Within 2 minutes of an `AuthorizePaymentIntent` attempt it returns `ConflictException`, because the authorization might still complete | Only in `CREATED`, `INITIATED` or `AUTHORIZED` status. A `CREATED` intent is cancelled without a call to Amazon Pay. Within 2 minutes of an `AuthorizePaymentIntent` attempt it returns `ConflictException`, because the authorization might still complete |
| A declined payment | Stripe's form shows why and stays open for another card | PayPal's window shows it. If PayPal declines at authorize with a first-attempt `ValidationException`, the backend returns `402 PAYMENT_NOT_COMPLETED`, and the card reads `GetPaymentIntent` and shows its status (`Payment status: INITIATED`) | Amazon Pay's page shows it. If Amazon Pay declines at authorize, the backend returns `402 PAYMENT_NOT_COMPLETED`, and the card shows `Payment not completed (status: INITIATED). Choose Try again to pay again.` **Try again** starts a new checkout and approval |
| Local address | `https://127.0.0.1` or `https://localhost` | `https://127.0.0.1` or `https://localhost` | `https://127.0.0.1` or `https://localhost` in Sandbox, which doesn't check JavaScript origins |

This demo charges in USD, so use a US (NA) Amazon Pay Sandbox merchant account. Its ledger
currency is USD, and the setup script sets the region to NA.

The demo captures each payment at once (`INSTANT`). It has no capture step. You can cancel a
payment intent only in `CREATED`, `INITIATED` or `AUTHORIZED` status, and for PayPal and Amazon Pay
not within 2 minutes of an `AuthorizePaymentIntent` attempt. The backend never cancels an intent
once it has called `InitiatePaymentIntent` for it, because the buyer may already have paid.

The demo serves all three PSPs and wallets from one address, `https://127.0.0.1:5173`. In Sandbox
either `127.0.0.1` or `localhost` works, because Amazon Pay Sandbox doesn't check JavaScript origins.
Live Amazon Pay payments need your store's public HTTPS domain approved as a JavaScript origin in
Seller Central, as Limits in the
[Amazon Pay guide](../../02-single-psp-usage-guides/amazon-pay/README.md) explains.

### When things don't go to plan

| What happens | What the buyer sees | What happens behind it |
| --- | --- | --- |
| The buyer changes method before paying | A new approval for the new method | The backend cancels the previous intent, unless its PSP or wallet step has started, and creates one on the other connector. A cancel that fails never blocks the new checkout. An intent that never reached its PSP or wallet moves no money |
| The buyer declines in the approval widget | "Payment approval was declined." and **Try again** | **Try again** starts a new checkout with a new intent and a new approval. The backend cancels the declined one |
| The approval expires | "Payment approval expired." and **Try again** | **Try again** asks for a new approval for the same intent |
| The PSP or wallet declines the card or account | The PSP's or wallet's own form or page says why | The buyer can try again there. The backend asks for a status only when the PSP or wallet hands control back |
| The buyer closes PayPal's pop-up | `Checkout canceled.` when the backend returns `402 PAYMENT_NOT_COMPLETED` for a first-attempt `ValidationException`; otherwise the status from `GetPaymentIntent`, for example `Payment status: INITIATED`, with **Try again** | The backend authorizes once to tell a real cancel from an approval it didn't hear. Any other error leaves the outcome unknown |
| The buyer cancels at Amazon Pay | "Checkout canceled." and **Try again** | **Try again** asks for the method again after Amazon Pay's redirect |
| The buyer asks the agent for a change while a checkout is open | The open checkout closes if the cart changed, and the agent offers a new one for the new total | The old intent is cancelled when the buyer starts the new checkout |
| The page is reloaded during a checkout | The conversation comes back, and the checkout card asks for the method again | The reload drops the old checkout's token (the checkout token; the starter calls it the CSRF token), so starting a new checkout can't cancel the old intent. **New conversation** does. The old intent can't be paid without that token |
| The model can't be reached | "The assistant couldn't answer just now. Your cart hasn't changed." | The backend logs the error's name only, and the cart and conversation stay as they were |
| The backend restarts | The conversation and cart are empty | They are held in memory, like the starter's checkout sessions |
| A payment for an older cart completes after the cart changed | The new cart's card stays open and its items stay in the cart | The earlier payment's order no longer matches the cart, so the backend leaves the new checkout alone. Paying it charges those items again; the chat shows the earlier payment's status |

### Time limits

- The buyer has 5 minutes to open the approval and 15 minutes to decide.
- After they approve, `InitiatePaymentIntent`, the PSP's or wallet's payment step and
  `AuthorizePaymentIntent` must all finish within 15 minutes. For Amazon Pay that includes the
  round trip to Amazon Pay's page. An Amazon Pay checkout session lasts 24 hours, but the approval
  does not. Stripe is the exception: if the buyer already confirmed the payment,
  `AuthorizePaymentIntent` still records the result after the 15 minutes.
- The starter's checkout session ends `SESSION_TTL_MINUTES` after the checkout starts: 45 minutes
  in this demo's `env-sample.txt`, and 30 if it's unset. Its one-time return state ends after
  `RETURN_STATE_TTL_MINUTES`, 15 minutes. Both match or outlast the windows above.

## Security in more detail

The chat routes that change state or spend model tokens accept requests only from the exact origin
in `MERCHANT_A_ORIGIN`, with a JSON body of at most 16 KB and a message of at most 500 characters.
A page on any site can send requests to `127.0.0.1`, so these checks matter. The conversation and
the activity are served only to the merchant's own page. The starter's checkout routes check the
origin too, and also need a token that only the merchant's own page receives.

In production, give each role only what it needs:

- **The agent's role**, if your agent creates intents itself: `bedrock-agentcore:CreatePaymentIntent`,
  `bedrock-agentcore:GetPaymentIntent` and `bedrock-agentcore:CancelPaymentIntent` only, returning
  only the payment intent ID and status, and no control plane actions. Don't give your agent or its
  tools `CreateBuyerApprovalUrl`: a principal that can call it can confirm an approval without the
  buyer.
- **The backend's role**: `bedrock-agentcore:CreateBuyerApprovalUrl`,
  `bedrock-agentcore:InitiatePaymentIntent`, `bedrock-agentcore:AuthorizePaymentIntent` and
  `bedrock-agentcore:CapturePaymentIntent`, run in your merchant backend, never by the model. Grant
  `CapturePaymentIntent` only to the backend that fulfills orders.
- **The payment manager's service role**, which AgentCore assumes: what
  [`setup_resources.py`](../setup_resources.py) creates, trusted for one payment manager and able to
  read only its own credential providers and secrets.

AgentCore checks that every call for an intent carries the `userId` the intent was created with,
but IAM can't restrict which `userId` a caller sends. Take the user ID from the signed-in buyer's
session, never from the model. This demo has no sign-in, so the starter makes a new opaque user ID
for each checkout. Your store should use one stable user ID for each signed-in buyer, for the
whole session, never an email or other personal data.

## Reference

### What the script creates

`create` makes these, in this order, and reuses any that exist. Run it again with a new
PSP's or wallet's option and it makes that PSP's or wallet's credential provider and connector
and rewrites the role's policy. `remove` deletes them and rewrites it again.

| Resource | Name | Why |
| --- | --- | --- |
| A credential provider per PSP or wallet | `AnyCompanyMultiPspStripeSandbox`, `AnyCompanyMultiPspPayPalSandbox`, `AnyCompanyMultiPspAmazonPaySandbox` | Holds that PSP's or wallet's sandbox secret, which AgentCore keeps in AWS Secrets Manager and deletes with the credential provider |
| One service role | `AnyCompanyMultiPspPaymentsRole` | AgentCore assumes it to read the PSP and wallet credentials. Its trust policy allows only AgentCore, for this payment manager only, and its permissions cover only these credential providers and their secrets |
| One payment manager | `anycompanymultipsp` | The resource the backend names in every payment call. It uses the `AWS_IAM` authorizer, so the backend signs its requests with AWS credentials |
| A payment connector per PSP or wallet | `AnyCompanyMultiPspStripeConnector`, `AnyCompanyMultiPspPayPalConnector`, `AnyCompanyMultiPspAmazonPayConnector` | Links the payment manager to one PSP's or wallet's credential provider. Connector names use letters and digits only: a name with `-` or `_` is accepted, then fails every payment call |

`MultiPsp` in every name keeps these resources apart from the ones the single PSP or wallet guides
create. `--prefix` replaces `AnyCompany` in every name, so that two people can share an account.
Pass the same value on every command. `delete` deletes every connector on the payment manager it
finds by name.

One service role serves the payment manager and every PSP and wallet on it, because AgentCore
assumes a payment manager's one role for every connector on it. Its policies follow
[IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html):
see `trust_policy()` and `permissions_policy()` in the script. Run
`setup_resources.py <command> --help` for every option.

### IAM actions for the setup script

The [administrator policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-admin)
covers the AgentCore Payments actions. As a starting point for a least-privilege policy, these are
the calls each command makes. Each one first finds the resources by name, with
`bedrock-agentcore:GetPaymentCredentialProvider`, `ListPaymentManagers`, `ListPaymentConnectors`
and `iam:GetRole`.

| Command | Actions, after the lookup |
| --- | --- |
| `create` | `bedrock-agentcore:CreatePaymentCredentialProvider`, `CreatePaymentManager`, `GetPaymentManager`, `CreatePaymentConnector`, `GetPaymentConnector`; `iam:CreateRole`, `iam:PutRolePolicy`, and `iam:PassRole` on the service role |
| `remove` | `bedrock-agentcore:DeletePaymentConnector`, `GetPaymentConnector`, `DeletePaymentCredentialProvider`; `iam:PutRolePolicy` |
| `delete` | `bedrock-agentcore:DeletePaymentConnector`, `GetPaymentConnector`, `DeletePaymentManager`, `GetPaymentManager`, `DeletePaymentCredentialProvider`; `iam:DeleteRolePolicy`, `iam:DeleteRole` |

### The backend's permissions

The backend uses the standard AWS credential chain. Add `AWS_PROFILE=<your profile>` to `.env` to
choose a profile. Its credentials need:

- The AgentCore Payments operations the starter calls, listed under Prerequisites in the
  getting-started [README](../../README.md), on your payment manager.
- `bedrock:InvokeModel*` on the Claude Haiku 5.5 inference profile, and on the Claude Haiku 5.5
  foundation model in each Region the profile can route to, with access to the model enabled.
  See [Prerequisites for inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).

The default model ID, `us.anthropic.claude-haiku-5-5`, is the US cross-Region inference profile.
Outside the US, set `AGENT_MODEL_ID` in `.env` to your geography's profile or the global one
(`global.anthropic.claude-haiku-5-5`).

### What `.env` holds

The script sets `AWS_REGION`, `AGENTCORE_PAYMENT_MANAGER_ARN`, a connector ID for each
PSP or wallet on the payment manager (and an empty one for each PSP or wallet that isn't), and the
browser-safe values: `STRIPE_PUBLISHABLE_KEY`, `PAYPAL_CLIENT_ID` and `AMAZON_PAY_REGION` (`NA`).
It keeps every other line, and copies the old file to `.env.bak` before it changes it. It sets
`STRIPE_PUBLISHABLE_KEY` only when you pass `--stripe-publishable-key`.

`.env` holds your real resource IDs, so keep it out of version control. It holds no PSP or wallet
secret. The browser receives only the Stripe publishable key, the PayPal client ID and the Amazon
Pay region, which the PSPs and wallets design for web pages, and, for a card payment, the Stripe
PaymentIntent's client secret, from AgentCore. The buyer is offered a method only when its
connector ID is set.

### Links

- Setup script: [`setup_resources.py`](../setup_resources.py), and its dependency in
  [`requirements.txt`](../requirements.txt)
- Starter template: [`../../01-front-end-checkout-starter-template/`](../../01-front-end-checkout-starter-template/)
- Single PSP or wallet guides: [Stripe](../../02-single-psp-usage-guides/stripe/),
  [PayPal](../../02-single-psp-usage-guides/paypal/) and
  [Amazon Pay](../../02-single-psp-usage-guides/amazon-pay/)
- AWS: [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html)
  and [Create a payment manager and connector](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-create-manager.html)
- [Strands Agents](https://strandsagents.com)
- PSPs and wallets: [Stripe testing](https://docs.stripe.com/testing),
  [PayPal sandbox accounts](https://developer.paypal.com/tools/sandbox/accounts/), and
  [Amazon Pay Sandbox test buyers](https://developer.amazon.com/docs/amazon-pay-checkout/amazon-pay-sandbox-accounts.html)

## FAQ

**Does AgentCore pick the PSP or wallet?** No. AgentCore creates each payment intent on the
connector the merchant names. Choosing the connector, from the buyer's method or any rule you like,
is the merchant's code. Here it is the starter's `src/server/payment-routing/index.ts`.

**Can one approval widget offer all three methods?** No. The approval widget belongs to one
payment intent, and a payment intent belongs to one connector. That is why the buyer picks the
method first. One method, one intent, one approval.

**Why does the buyer choose before the approval, not after?** The connector is part of
`CreatePaymentIntent`, and the approval is for that intent. Choosing a method after the approval
means a new intent and a new approval, which is what **Change payment method** does.

**What happens to the first intent when the buyer changes method?** The backend cancels it, best
effort, and deletes that checkout's session, so its checkout token and return state stop working.
It doesn't cancel an intent once it called `InitiatePaymentIntent` for it, because the buyer may
already have paid in the PSP's or wallet's form; it leaves that intent alone. An intent that never
reached its PSP or wallet moves no money, so a failed cancel doesn't block the new checkout.

**Can the agent choose the payment method?** No. `offer_payment_methods` takes no input and returns
only labels, and the buyer's choice goes from the page to the backend without passing through the
model. When the buyer names a method in the chat, the backend selects it from the buyer's own words,
and the buyer still confirms it with **Continue**.

**Why one service role for every PSP and wallet?** A payment manager has one service role, and
AgentCore assumes it for every connector on that manager. So that role must read every
PSP's and wallet's credential provider and secret. The setup script lists each one by ARN rather
than allowing every secret.

**Can I route card payments to a second card provider, for example for failover?** Yes, in your own
routing code: the method-to-connector mapping is merchant logic. The starter maps **Credit /
debit card** to Stripe.

**What about Pay Later, Link or other wallets?** They appear inside the PSP's or wallet's own
payment step, for example in PayPal's window or in Stripe's Payment Element, if your PSP or wallet
account has them turned on. They need no change here.

**Can I run this demo with one PSP or wallet?** Yes. With one connector, the chat doesn't ask how
to pay, and **Continue to checkout** goes straight to the approval for that PSP or wallet. For the
checkout without the store and the agent, see [Single PSP or wallet](../../02-single-psp-usage-guides/).
