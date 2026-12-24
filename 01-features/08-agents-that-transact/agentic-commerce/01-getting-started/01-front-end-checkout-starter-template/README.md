# Front End Checkout Starter Template

The shared front end for every tutorial in this section: a React checkout page, a Node merchant
backend, and a provider-neutral payment wrapper. Copy it, point it at your AgentCore payment
manager and your PSP or wallet connector, and you have a working agent checkout.

## What's here

| Path | What it does |
| --- | --- |
| `src/client/checkout/CheckoutPage.tsx` | The flow, its buttons, and its status messages |
| `src/client/checkout/real-runtime.ts` | The only module that imports the Buyer Approval SDK |
| `src/client/checkout/useExclusiveRun.ts` | One run at a time: abort, settle, dispose |
| `src/client/checkout/backend.ts` | The page's calls to the merchant backend |
| `src/client/checkout/approval.ts` | Maps SDK results and errors to page outcomes |
| `src/payments/core/` | The wrapper contract: adapter registry, events, errors, script loading |
| `src/payments/enabled-adapters.ts` | The one place a provider is wired in |
| `src/payments/<provider>/` | One provider's browser integration (stripe, paypal, amazon-pay) |
| `src/server/routes/index.ts` | Backend routes, the session, and the checks on every call |
| `src/server/agentcore/aws.ts` | AgentCore calls through the AWS SDK for JavaScript v3 |
| `src/server/config/index.ts` | The cart, and which connector serves each payment method |
| `src/server/payment-routing/index.ts` | One PSP or wallet, or several, and which connector a checkout uses |
| `src/shared/money.ts` | Cart arithmetic in integer cents, shared by the backend and the page |
| `docs/iam/` | Trust and permission policies for the payment manager's service role |

`index.html`, `package.json`, `tsconfig.json`, `vite.config.ts` and `env-sample.txt` come with `src/` because it cannot type-check, build, or run without them.

## The checkout in four phases

1. **Create the PaymentIntent.** The backend picks the connector and creates the PaymentIntent
   with the server-owned cart and total.
2. **Buyer approval.** The backend asks AgentCore for a single-use approval URL bound to the
   page's origin. `captureBuyerApproval` mounts the AgentCore widget and returns the buyer's
   decision.
3. **Payment.** After `CONFIRMED`, the backend initiates the payment, AgentCore creates the
   provider's payment, and the buyer pays in the provider's widget.
4. **Authoritative status.** The backend calls `AuthorizePaymentIntent` and the page shows what it
   returns.

`CONFIRMED` is a recorded approval, not a completed payment. Only the backend's status counts.

## The cart

The cart is server-owned (by default `config.order` in `src/server/config/index.ts`; see
[Charge your own cart](#charge-your-own-cart)): the browser never supplies an amount or a
connector. The backend sends its lines to AgentCore as `lineItems` with `sku`, `quantity`, and
`amount`, where **`amount` is the unit price**. AgentCore requires the line totals
(`amount × quantity`), plus shipping and tax and minus discount when you send `amountBreakdown`,
to equal `totalAmount`, and rejects the PaymentIntent with `ValidationException` otherwise. This
template sends no `amountBreakdown`. `cartOf` computes the total that way, and the page shows
each line's total.

## Install the SDKs

`npm install` installs both from npm, at the exact versions in `package.json`:

- The Buyer Approval SDK, `@aws/buyer-approval-sdk-agentcore-payments` 0.3.0, runs in your
  checkout page and mounts the approval widget. Upgrade it deliberately.
- The AgentCore client, `@aws-sdk/client-bedrock-agentcore` 3.1181.0, makes the AgentCore
  Payments calls from the backend. Releases before 3.1181.0 don't have the payment operations.

## Set up AgentCore Payments

Use the AWS CLI v2, set up as each provider guide shows. For every provider you need the payment
manager's role, which AgentCore (not your backend) assumes at payment time. `docs/iam/` has the
trust policy and permissions. Replace `REGION`, `ACCOUNT_ID`, `MANAGER_NAME` (the name you give
the payment manager, in lowercase), and `STRIPE_SECRET_NAME` (drop that statement if you don't use
Stripe), then:

```bash
aws iam create-role --role-name AgentCorePaymentsManagerRole \
  --assume-role-policy-document file://docs/iam/payment-manager-trust-policy.json
aws iam put-role-policy --role-name AgentCorePaymentsManagerRole --policy-name AgentCorePayments \
  --policy-document file://docs/iam/payment-manager-permissions.json
```

The role must be able to tag its workload identity (`bedrock-agentcore:TagResource`), or
`CreatePaymentManager` fails with `AccessDeniedException`, and to read the secrets AgentCore
stores for a provider (the last statement), or PayPal fails at `InitiatePaymentIntent` with
`InternalServerException`.

You also need a payment manager with the `AWS_IAM` authorizer and that role, and one credential
provider and one payment connector per provider, following that provider's guide. Use letters and
digits only in connector names: a name with `-` or `_` is accepted, then fails every payment call.
The backend needs the payment manager ARN and one connector id per provider.

## Run it

```bash
npm install                      # includes both SDKs
cp env-sample.txt .env           # fill in the payment manager ARN, connector id, publishable key
mkcert -install && mkcert -cert-file localhost.pem -key-file localhost-key.pem localhost
npm run dev:server               # Node backend on :8787
npm run dev:client               # https://localhost:5173, proxying /api
```

The AgentCore endpoint follows from the ARN's Region, so there are no AgentCore URLs to configure.
AWS credentials come from the standard credential chain, for example `AWS_PROFILE`.

Check the code with `npm run verify` (type-check and production build).

## Payment status

| Status | Meaning | What the page offers |
| --- | --- | --- |
| `CAPTURED` | Paid | **Start over** |
| `AUTHORIZED` | Funds held; capture later | **Start over** |
| `PARTIALLY_CAPTURED` | Part of a held amount captured | **Start over** |
| `FAILED`, `CANCELLED` | Not paid | **Start over** |
| `CREATED`, `INITIATED` | Not finished, for example the buyer has not completed the payment | **Try again** (pays with the existing approval) |

`CAPTURE_PENDING` is a capture status, not a payment status, and the backend does not pass it to the
page. If the provider accepted an `INSTANT` capture but hasn't settled it, the payment intent stays
`INITIATED`, so the page shows `Payment status: INITIATED` and offers **Try again**. A real store
must track the capture server-side before it offers another checkout. To refresh a pending `INSTANT`
capture, call `AuthorizePaymentIntent` again with the same `clientToken`; this sample doesn't, because
it uses a one-time return state and a new token per attempt. For an Amazon Pay or PayPal `FUTURE`
capture that is still settling, call `GetPaymentIntent` later to see the final capture status.

An Amazon Pay decline, or a PayPal buyer cancel that AgentCore refuses with a first-attempt
`ValidationException`, comes back as `402 PAYMENT_NOT_COMPLETED`. For Amazon Pay, the page says
`Payment not completed (status: INITIATED). Choose Try again to pay again.` **Try again** starts a
new checkout with a new PaymentIntent and approval. The old intent stays `INITIATED` and is not
cancelled. For a PayPal cancel, the page says `Checkout canceled.`; see the PayPal cancel handling
below.

## Backend routes

| Route | Guards | Does |
| --- | --- | --- |
| `GET /api/cart` | – | The server-owned cart: lines and total |
| `GET /api/payment-methods` | – | The methods offered, and whether to ask for one (`promptForMethod`: several PSPs or wallets) |
| `POST /api/checkout` | exact Origin | Picks the connector (the only one, or the buyer's method's) and creates the PaymentIntent with the server-owned cart. Replaces the buyer's previous checkout (see below) |
| `POST /api/buyer-approval-url` | session, Origin, CSRF | A new approval attempt for the exact request origin; returns only the opaque URL |
| `POST /api/payments/initiate` | session, Origin, CSRF | Checks the SDK's `paymentIntentId` and version, initiates payment, returns the provider bootstrap |
| `POST /api/payments/complete` | session, Origin, CSRF, one-time return state | Calls `AuthorizePaymentIntent` and returns the status |
| `GET /api/payments/status` | session | Recovery read (`GetPaymentIntent`) |

Every AgentCore call names the buyer with `userId`. This template has no sign-in, so it makes a new
opaque user ID for each checkout. A real store uses one stable user ID for each signed-in buyer,
never an email or other personal data. AgentCore reuses one Stripe customer per `userId`, so never
share one `userId` between buyers.

### Changing payment method

AgentCore fixes the connector when it creates the PaymentIntent, and won't change it after
approval. So with several PSPs and wallets, **Change payment method** ends the current run (the
widget or the PSP's or wallet's form unmounts) and the next checkout creates a new intent, which
needs a new approval.

When a new checkout arrives with the previous checkout's cookie, the same site and that session's
CSRF token, the backend:

1. Marks the previous checkout as being replaced, then creates the new intent. While that create
   is pending, the old checkout's Initiate is refused with `409 CHECKOUT_BEING_REPLACED`. If
   `CreatePaymentIntent` fails, the mark is removed and the previous checkout and its intent are
   unchanged until a later checkout succeeds.
2. Calls `CancelPaymentIntent` on the previous intent, best effort, **only** when it never reached
   a PSP or wallet: it was never initiated, or every Initiate was definitely refused on its first
   attempt (`ValidationException`, `AccessDeniedException` or `ResourceNotFoundException`). A
   success, a timeout, a 5xx, a throttle or a refused retry means an earlier attempt may have run,
   so that intent is left alone. A failed cancel never blocks the new checkout.
3. Ends the previous session once the cancel settles, so its CSRF token and one-time return state
   stop working.

While the cancel is pending, the old session is still there: a second checkout with the same
cookie is refused with `409 CHECKOUT_IN_PROGRESS`, and an Initiate on the old checkout with
`409 CHECKOUT_BEING_REPLACED`.

An intent whose `AuthorizePaymentIntent` was refused, for example a real PayPal cancel, stays
`INITIATED` too: the backend never cancels after an Authorize attempt, because the buyer has
already been to the provider and back. AgentCore didn't authorize it; it ends with AgentCore's
payment window. The same applies when the Authorize outcome is unknown.

A real PayPal buyer cancel is assumed to surface as a first-attempt `ValidationException`. Only
that definite refusal (`402 PAYMENT_NOT_COMPLETED`) shows `Checkout canceled.`. If the cancel's
Authorize call fails any other way, the page reads `GetPaymentIntent` and shows that status (for
example `Payment status: INITIATED`) instead of claiming a cancellation. The
[PayPal guide](../02-single-psp-usage-guides/paypal/README.md) shows a browser cancel ending as
`Checkout canceled.`, but it doesn't record the AgentCore error code for that cancel.

The page offers **Change payment method** while the PSP's or wallet's form is showing. Once the
buyer submits that form (Stripe's **Pay** or the PayPal button; Amazon Pay's button leaves the
page), it hides **Change payment method** and **Start over** until the payment ends: with a status,
an error, or a cancel. If Stripe keeps the form open for a declined card, both come back.

The sample runs one checkout per browser: every tab shares one checkout cookie, so a checkout
started in a second tab replaces the first tab's session, and a form already issued in the first
tab can no longer complete there. That is the remaining multi-tab limitation; the backend refuses
an Initiate that is still in flight when the replacement mark is set, but it cannot retract a form
the buyer already has.

`cancelPaymentIntent` is optional on `AgentCoreClient`. A client that leaves it out still works;
the old intent is then simply abandoned.

The backend reads the order (`getOrder`, or `config.order` by default) once per checkout, so the
intent's line items, its total and the amount the page shows always come from the same cart.

### Embedding the checkout

`<CheckoutPage />` with no props is the full page above. A host that already showed the cart, such
as an agent's chat, can pass:

| Prop | Effect |
| --- | --- |
| `embedded` | No heading and no cart table. With several PSPs and wallets it opens on "How would you like to pay?"; with one, a single **Continue to checkout** button. The buyer's click there starts the approval, never a mount |
| `onStatus(status)` | Called with each authoritative status from the backend, for example to tell the agent the order is paid |
| `onPaymentInProgress(inProgress)` | Called with `true` when the buyer submits the PSP's or wallet's form, and `false` once the payment has a status, an error or a cancel. In between, offer nothing that would unmount the page, such as a chat's New conversation |
| `preferredMethod` | `CARD`, `PAYPAL` or `AMAZON_PAY`, selected first on "How would you like to pay?", for example the method the buyer named in a chat. Ignored unless the merchant offers it. It only selects the option: the buyer still confirms with **Continue** |

The approval widget's approve button stays disabled until the whole widget is on screen and the
tab is in front, so a scrolling host must bring the payment area fully into view.

## Troubleshooting

The backend's console names the AgentCore operation and exception, for example
`AgentCore CreatePaymentIntent failed: ValidationException`. The page shows the backend's error
code. Provider-specific rows are in each provider's guide.

| You see | Likely cause |
| --- | --- |
| No payment methods are configured. | No provider connector id is set. |
| Checkout is unavailable. | The backend is not running, or the Buyer Approval SDK is not installed. |
| Something went wrong: `AGENTCORE_NOT_CONFIGURED` | `AGENTCORE_PAYMENT_MANAGER_ARN` is not set. |
| Something went wrong: `AGENTCORE_CLIENT_MISSING` | `@aws-sdk/client-bedrock-agentcore` is not installed. |
| Something went wrong: `AGENTCORE_ERROR`, console `ValidationException` on `CreatePaymentIntent` | A wrong connector id or ARN, a connector name with `-` or `_`, or line items that don't add up to the total (`amount` is the unit price). |
| Something went wrong: `AGENTCORE_ERROR`, console `AccessDeniedException` | The backend's AWS credentials can't call the payment operations, or AgentCore payments isn't available in the payment manager's Region. |
| Something went wrong: `AGENTCORE_ERROR`, console `ExpiredTokenException` | The AWS credentials expired; refresh them and restart the backend. |
| Something went wrong: `NOT_FOUND` right after **Continue to checkout** | `MERCHANT_A_ORIGIN` does not match the page's address exactly (scheme, host, and port). |
| Something went wrong: `WIDGET_LOAD_FAILED` | The page uses neither HTTPS nor HTTP on `localhost`, `127.0.0.1` or `[::1]`, or your Content Security Policy is missing the AgentCore `frame-src`. |
| Something went wrong: `INVALID_BOOTSTRAP` | The provider data did not pass the adapter's checks; the browser console says which field. |
| The approve button in the widget stays disabled | Scroll inside the widget; give its container more height. |
| Something went wrong: `CONFLICT` well after approving | The 15-minute payment window, or the checkout session (`SESSION_TTL_MINUTES`), ended. **Start over**. |
| `vite` stops with "Port 5173 is in use" | Another dev server holds the port. The backend's origin check needs exactly `https://localhost:5173`, so the client won't move to another port. |
| The backend stops at startup | A value failed validation; the message names the variable (`AGENTCORE_PAYMENT_MANAGER_ARN`, `STRIPE_PUBLISHABLE_KEY`, `PAYPAL_CLIENT_ID`). |

## Add or remove a provider

- **Add:** write an adapter under `src/payments/<provider>/`, add one line to `enabledAdapters` in
  `src/payments/enabled-adapters.ts`, and map a connector to it in `src/server/config/index.ts`.
- **Remove:** delete that line, the provider's folder, its dependency, its lines in
  `env-sample.txt`, and its connector mapping. The wrapper core is unchanged.

## Charge your own cart

The backend charges `config.order`, a fixed example cart. To charge each buyer's own cart, pass
a `getOrder` function to `createRequestHandler`:

```ts
const handler = createRequestHandler(config, undefined, {
  // Your own lookup, for example by the buyer's session cookie in req.cookies.
  getOrder: (req) => store.cartFor(req),
});
```

`GET /api/cart` and `POST /api/checkout` each call it once with the request. A checkout creates
the PaymentIntent and shows the amount from a copy of that one result, even if the cart changes
while the checkout runs. A missing cart gets `409 CART_EMPTY` on both routes, and so does an
empty one at checkout, before any AgentCore call. A cart with line items but no positive total
gets `500 INVALID_ORDER`. To refuse a request for another reason, `getOrder` can throw an error
response such as `{ status: 409, json: { error: "OUT_OF_STOCK" } }`, which the backend returns
with that status and body only. `req.path` tells a checkout from a cart read. Every API response
is sent with `Cache-Control: no-store`, so a shared cache can't serve one buyer's cart to another.

## Pay an intent your backend already created

When another part of your backend creates the PaymentIntent, for example an agent's checkout tool,
pass a `getExistingIntent` function. It returns that intent's ID and the `userId` it was created
with, looked up on the server; the browser never names an intent:

```ts
const handler = createRequestHandler(config, undefined, {
  getOrder: (req) => store.checkedOutCartFor(req),
  getExistingIntent: (req) => store.intentFor(req), // { paymentIntentId, userId } or undefined
});
```

`POST /api/checkout` then reads the intent with `GetPaymentIntent` and uses it instead of creating
one. It must be `CREATED`, with no approval recorded yet, on a connector this site offers;
otherwise the route answers `409 INTENT_NOT_PAYABLE`. The buyer doesn't pick a payment method,
because the connector was fixed when the intent was created. `getOrder` must return the cart that
intent was created for, so the page shows its amount. A second checkout of the same intent, for
example after a reload, doesn't cancel it. Returning `undefined` creates a new intent as usual.
For Amazon Pay, create the intent with a `returnUrl` on this site.

## Not included, deliberately

Capture-later and refund flows, provider discovery or plug-ins, saved payment methods,
subscriptions, Stripe payment methods other than cards, and anything about fulfillment.
AgentCore payments offers the payment methods that you turn on in your Stripe Dashboard (see
[Set up Stripe](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-stripe.html)),
and this sample turns on cards only. The only redirect return is Amazon Pay's: the checkout page
completes it when it loads on `/checkout/return`. See the
[Amazon Pay usage guide](../02-single-psp-usage-guides/amazon-pay/README.md).

## Source

Adapted from the `src/` tree of the AgentCore Buyer Approval sample ("Agent checkout with the
AgentCore Buyer Approval SDK"), Apache License 2.0.

## License

This sample is licensed under the Apache License 2.0. See the
[LICENSE](https://github.com/awslabs/agentcore-samples/blob/main/LICENSE) file.
