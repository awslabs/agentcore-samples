# Stripe

Run the front end checkout starter template with Stripe as the only payment service provider
(PSP). This sample shows **card processing via Stripe**. The buyer approves the purchase in the
AgentCore approval widget, then pays by card in Stripe's Payment Element, and the backend
reports the status AgentCore returns. AgentCore's Stripe integration also supports other payment
methods; see
[Set up Stripe](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-stripe.html)
in the AgentCore developer guide.

## Quick start

1. In Stripe, create a sandbox and a restricted key, copy the publishable key, and turn off every
   payment method except cards, which is all this sample's adapter handles
   ([step 1](#1-set-up-stripe)).
2. Install Boto3 1.44.15 or later ([step 2](#2-set-up-the-script)).
3. Run `python stripe_resources.py create --region us-east-1` and put the three lines it prints in
   the starter template's `.env` ([steps 3 and 4](#3-create-the-agentcore-resources)).
4. Start the starter and pay with a test card from
   [Stripe's testing documentation](https://docs.stripe.com/testing) ([step 5](#5-run-the-checkout)).
5. When you've finished, run `python stripe_resources.py delete --region us-east-1`
   ([Clean up](#clean-up)).

## What you'll have at the end

The starter template's checkout running at `https://localhost:5173` against your own Stripe
sandbox and your own AgentCore Payments resources. A test card pays, a declined card is refused
in place, and a card that needs 3-D Secure shows Stripe's challenge. Each successful payment ends
with the status from `AuthorizePaymentIntent`, which for this checkout is `CAPTURED`.

You don't write any code. The starter already includes the Stripe adapter, enables it in
`src/payments/enabled-adapters.ts`, and maps `STRIPE_PAYMENT_CONNECTOR_ID` to the `CARD` payment
method in `src/server/config/index.ts`. This guide creates the Stripe and AWS resources the
starter needs and shows what happens on each path.

## Before you start

- The starter template installed as its [README](../../01-front-end-checkout-starter-template/README.md)
  describes, including its HTTPS certificate for `localhost`. Don't fill in `.env` yet.
- An AWS account and one of the Regions with payment connectors: US East (N. Virginia), US East
  (Ohio), US West (Oregon), Europe (Ireland) or Europe (Paris). See
  [Regions and currencies](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html#payments-agentic-commerce-regions).
- Python 3.10 or later.
- AWS credentials that can create and delete an IAM role and AgentCore Payments credential
  providers, payment managers and payment connectors, and delete a Secrets Manager secret. The
  [administrator policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-admin)
  lists the AgentCore Payments actions.
- A Stripe account. Everything in this guide runs in a Stripe sandbox, where no real money moves.

## 1. Set up Stripe

### Create a sandbox

A separate sandbox keeps this checkout's test data and keys apart from anything else you run on
Stripe.

1. In the [Stripe Dashboard](https://dashboard.stripe.com/), open the account menu at the top
   left and choose **Switch to sandbox** (**Switch sandbox** if you're already in one), then
   **Create sandbox**.
2. Give it a name, for example `AgentCore Payments`. Turn off **Copy live account to sandbox** so
   the sandbox starts with Stripe's default settings, then choose **Create sandbox**.

### Create a restricted key

AgentCore Payments calls Stripe for you with a
[restricted key](https://docs.stripe.com/keys/restricted-api-keys): a Stripe API key that can do
only what you allow. AgentCore accepts restricted keys (`rk_test_…` or `rk_live_…`) and rejects
secret keys (`sk_…`) and publishable keys (`pk_…`).

1. Go to **Developers**, then **API keys**.
2. Under **Restricted keys**, choose **Create restricted key**.
3. When Stripe asks how you'll use the key, choose **Providing this key to a third-party
   application**, then **Continue**.
4. Enter a name and URL for the application that will hold the key, for example
   `AWS AgentCore Payments` and `https://aws.amazon.com/bedrock/agentcore/`. These are labels for
   your records.
5. Tick **Customize permissions for this key**, then choose **Continue**. Left unticked, Stripe
   creates the key with its broad default permissions.
6. Stripe opens the permissions list with many permissions already set. Set **Customers** and
   **Payment Intents** to **Write**, and every other permission to **None**. Type in **Filter
   resources** to find a permission. Before you continue, clear the filter and check that nothing
   else is set.

   AgentCore needs both. Before it creates the Stripe PaymentIntent, it looks up the Stripe
   customer for your buyer and creates one if there isn't one yet. Without Customers access,
   `InitiatePaymentIntent` fails.

   These two cover the starter's pay-now checkout. Saving a card for later payments also needs
   **Checkout Sessions** at **Write** and **SetupIntents** at **Read**, and cancelling a saved card
   needs **PaymentMethods** at **Write**.
7. Choose **Create key**. The key appears under **Restricted keys**, and its token starts with
   `rk_test_`.

Keep the token out of code, chat and email. You give it to the script in step 3, and AgentCore
keeps it in AWS Secrets Manager. If it is ever exposed, choose **Rotate key** from the **...**
menu on the key's row.

If you change the key's permissions later, Stripe may email you a verification code before it
saves them.

### Copy your publishable key

On the same page, the **Standard keys** table shows the sandbox's publishable key
(`pk_test_…`). Stripe designs publishable keys for use in web pages, and this one isn't a secret.
The script asks for it in step 3 and prints it with the other `.env` lines.

### Restrict this sandbox to cards

This sample's Stripe adapter handles cards only and has no return page for redirect-based
methods. A new Stripe sandbox enables other methods by default. Some add steps to Stripe's form,
and others redirect the buyer off your page. AgentCore and Stripe both support those methods, but
this sample doesn't. Disable them in the sandbox for this walkthrough.

1. Go to **Settings**, then **Payments**, then **Payment methods**.
2. For each method that's turned on except **Cards**, choose its row, then **Disable** in the
   panel that opens. Link (called Onelink in the UK) asks you to confirm and give a reason:
   choose **Next**, pick a reason, then confirm that you want to turn it off.
3. Check that **Cards** is the only method turned on.

The adapter decides none of this in the browser. Stripe picks the methods the Payment Element
shows from your account's payment method configuration, and with more than one turned on, the
form shows them as an accordion.

## 2. Set up the script

The AgentCore resources come from [`stripe_resources.py`](stripe_resources.py), a Boto3 script in
this folder. It needs Boto3 1.44.15 or later, the first release that can create a Stripe connector.

From the root of your clone, go to this guide's folder, create a virtual environment, and install
Boto3:

```bash
cd 01-getting-started/02-single-psp-usage-guides/stripe
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the script in this folder, with the virtual environment active, in the next step and in
[cleanup](#clean-up). Each time it runs, it checks that Boto3 can create a Stripe connector before
it calls AWS.

## 3. Create the AgentCore resources

Run the script with your Region:

```bash
python stripe_resources.py create --region us-east-1
```

The script uses your usual AWS credentials, for example the profile in `AWS_PROFILE`. It asks for
your restricted key, which doesn't show as you type or paste it, and then for your publishable key.
It never prints or saves the restricted key. Before it creates anything, the script checks that
none of the resources exist yet, and stops if one does.

To skip the prompts, set both keys first. Don't type the restricted key on the command line,
because your shell history would keep it. After `read -rs`, paste the key and press Enter: it
doesn't show the key or save it.

```bash
read -rs STRIPE_RESTRICTED_KEY && export STRIPE_RESTRICTED_KEY
export STRIPE_PUBLISHABLE_KEY=<your-pk_test-key>
```

The script creates four resources, in this order:

1. A credential provider, `AnyCompanyStripeSandbox`, which holds your restricted key. AgentCore
   keeps the key in a Secrets Manager secret that it creates, and deletes the secret with the
   credential provider. In production you can keep the key in a secret you own instead and point
   the credential provider at it. The key then never passes through an AgentCore API call.
2. A service role, `AnyCompanyStripeServiceRole`, which AgentCore assumes when it needs your key.
   Its trust policy lets only AgentCore assume it, and only for the payment manager in the next
   step. Its permissions let it read this credential provider and its secret, and no other.
   [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-service-role)
   explains each statement, and `trust_policy` and `permissions_policy` in the script have the
   exact policies.
3. A payment manager, `AnyCompanyStripeManager`, which your backend names in every AgentCore
   Payments call. Its `AWS_IAM` authorizer means callers sign their requests with AWS credentials,
   as the starter's backend does. A new IAM role can take about 2 minutes to work. The script tries
   again every 10 seconds for up to 3 minutes, then waits until the payment manager is `READY`.
4. A Stripe connector, `AnyCompanyStripeConnector`, which links the payment manager to the
   credential provider. The script waits until it's `READY`.

To use your own names, pass `--credential-provider-name`, `--role-name`, `--manager-name` or
`--connector-name`, and pass the same names to `delete` in [cleanup](#clean-up). Payment manager and
connector names start with a letter and use only letters and digits.

At the end, the script prints the three lines the starter needs:

```text
AGENTCORE_PAYMENT_MANAGER_ARN=<payment-manager-arn>
STRIPE_PAYMENT_CONNECTOR_ID=<payment-connector-id>
STRIPE_PUBLISHABLE_KEY=<your-pk_test-key>
```

If a step fails, the script stops. If it had already created something, it lists what, and prints
the `delete` command that removes it. Run that command, then run `create` again.

## 4. Configure the starter

In the starter template's folder, copy `env-sample.txt` to `.env`, and replace its
`AGENTCORE_PAYMENT_MANAGER_ARN`, `STRIPE_PAYMENT_CONNECTOR_ID` and `STRIPE_PUBLISHABLE_KEY` lines
with the three lines the script printed.

`.env` now holds your real resource IDs. Keep it out of version control.

Leave every other connector variable unset. With one connector set, the checkout goes straight
from the cart to approval without asking the buyer for a payment method.

No Stripe secret goes in `.env`. AgentCore creates the Stripe PaymentIntent with the restricted
key it reads from Secrets Manager, and the browser receives only two values that Stripe designs
for web pages: your publishable key, from the backend, and the PaymentIntent's client secret, from
AgentCore. The backend refuses to start if `STRIPE_PUBLISHABLE_KEY` isn't a sandbox publishable
key (`pk_test_…`). This sample is sandbox-only: before you use a live key, change the check in
the starter's `src/server/config/index.ts` and review the starter for production.

The backend's AWS credentials need these actions on your payment manager:
`CreatePaymentIntent`, `CreateBuyerApprovalUrl`, `InitiatePaymentIntent`, `AuthorizePaymentIntent`
and `GetPaymentIntent`. The starter's backend also creates the payment intent, which in an agent's
checkout is the job of the agent's tools.
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
shows how to split these actions between the agent's tools and your backend. The split works only
with an `AWS_IAM` payment manager, like the one the script creates.

## 5. Run the checkout

Start the backend and the client as the starter's README shows under **Run it**, then open
`https://localhost:5173`.

1. Choose **Continue to checkout**. The backend calls `CreatePaymentIntent` with your Stripe
   connector and the cart from its own configuration.
2. The AgentCore approval widget shows the merchant, the cart and the total. Choose **Approve and
   continue**.

   ![The AgentCore approval widget in the checkout page](images/01-approve.png)

3. The backend calls `InitiatePaymentIntent`. AgentCore finds or creates the Stripe customer,
   creates the Stripe PaymentIntent with your restricted key, and returns its client secret. The
   page shows Stripe's card form.

   ![Stripe's card form with a test card entered](images/02-card-form.png)

4. Pay with a test card from the next section. The backend then calls `AuthorizePaymentIntent`
   and the page shows the status it returns.

The buyer has 5 minutes to open the approval and 15 minutes to decide, and the widget shows the
time left. After they approve, `InitiatePaymentIntent` and `AuthorizePaymentIntent` have to run
within 15 minutes, which gives the buyer that long to pay in Stripe's form. `AuthorizePaymentIntent`
still records a payment the buyer confirmed in the form after that. The starter's
checkout session also ends `SESSION_TTL_MINUTES` after you choose **Continue to checkout**, 30
minutes by default, and the payment has to finish before then too.

## Test cards

Stripe lists its test card numbers in its [testing documentation](https://docs.stripe.com/testing).
Use the cards below by the names on that page, with any future expiry date, any three-digit
security code and, if the form asks for one, any postal code.

| Card on Stripe's testing page | What it tests | What the page shows |
| --- | --- | --- |
| **Visa**, under "Simulate a payment by card brand" | A successful payment | `Payment status: CAPTURED` |
| **Generic decline**, under "Simulate a declined payment" | A decline | `Your card was declined.` under the card number and `Your card has been declined.` under the form, which stays open. Pay again with the Visa card |
| **Authenticate unless set up**, under "Test 3D Secure authentication" | A 3-D Secure challenge | Stripe's **3D Secure 2 Test Page** over the checkout. Choose **Complete** and the page shows `Payment status: CAPTURED` |

A card that Stripe declines in the form never reaches AgentCore. Stripe refuses the card in the browser, the adapter shows
Stripe's message, and the same PaymentIntent waits for another card. The backend calls
`AuthorizePaymentIntent` only after a card goes through.

![A declined test card, with Stripe's message under the card number and the form](images/03-declined.png)

3-D Secure also completes in the page. The adapter asks Stripe to redirect only for payment
methods that require it, and cards don't.

![Stripe's 3D Secure 2 Test Page over the checkout](images/04-3d-secure.png)

After a successful payment, the page shows the status from `AuthorizePaymentIntent`:

![The checkout showing Payment status: CAPTURED](images/05-captured.png)

## How the Stripe adapter works

The adapter is `src/payments/stripe/index.ts` in the starter. It declares
`processor: "STRIPE"` and `supportedPaymentMethods: ["CARD"]`. The wrapper uses it for card
payments on a Stripe connector.

### The bootstrap

`InitiatePaymentIntent` returns `partnerIntentData`, the values the page needs to open the
provider's form. For Stripe, AgentCore returns the PaymentIntent's `clientSecret`. The backend adds
`publishableKey` from `STRIPE_PUBLISHABLE_KEY` unless AgentCore has already included one. The
adapter accepts exactly these fields:

| Field | Required | What it is |
| --- | --- | --- |
| `publishableKey` | Yes | Your `pk_` key, which loads Stripe.js for your account |
| `clientSecret` | Yes | The client secret of the PaymentIntent that AgentCore created |
| `returnUrl` | No | Where Stripe sends the buyer after a redirect. The starter doesn't set it, and the adapter falls back to the checkout page |

The adapter rejects any other field. If a server secret ever ended up in `partnerIntentData`
by mistake, the checkout fails with an error instead of handing it to Stripe.js.

### Mounting the card form

The adapter loads Stripe.js with your publishable key and mounts a
[Payment Element](https://docs.stripe.com/payments/payment-element) with the client secret and
one **Pay** button. The Payment Element shows the payment methods turned on in your Stripe
Dashboard, which for this walkthrough is cards only.

When the buyer chooses **Pay**, the adapter calls `stripe.confirmPayment` with
`redirect: "if_required"`. A card error or a validation error appears under the form and the
buyer can try again. When Stripe returns without an error, the adapter emits
`PROCESSOR_FLOW_RETURNED`, and the page asks the backend for the status.

## The status comes from AgentCore

`PROCESSOR_FLOW_RETURNED` means only that Stripe's form handed control back to the page. It
isn't proof of payment: code in a browser can be changed, and Stripe can still be processing.
The page therefore calls the backend's `POST /api/payments/complete`, and the backend calls
`AuthorizePaymentIntent`. For Stripe, AgentCore checks the PaymentIntent with Stripe itself and
returns the PaymentIntent's status. The page shows that status and nothing else.

| Status | What it means here | What the page offers |
| --- | --- | --- |
| `CAPTURED` | Stripe charged the card. The starter always uses instant capture | **Start over** |
| `FAILED` | The payment can't complete | **Start over** |
| `INITIATED` | The buyer approved and the payment has started with Stripe, but Stripe hasn't confirmed it yet | **Try again** or **Start over** |

The approval widget's `CONFIRMED` result is not a payment status either. It means AgentCore
recorded the buyer's approval, before any card was entered.

## Troubleshooting

| What you see | Likely cause |
| --- | --- |
| The script says your Boto3 version can't create a Stripe connector | Boto3 is older than 1.44.15. With the virtual environment active, run `pip install --upgrade boto3` |
| The script says `Already exists` and creates nothing | You ran `create` before. Run `delete` with the same names, or choose other names |
| The backend stops at startup with an error about `STRIPE_PUBLISHABLE_KEY` | The value isn't a sandbox publishable key. Copy the `pk_test_…` key from **Standard keys**, not the restricted key or a live `pk_live_…` key |
| `No payment methods are configured.` | `STRIPE_PAYMENT_CONNECTOR_ID` isn't set in `.env` |
| `Something went wrong: AGENTCORE_ERROR` after you approve, and `InitiatePaymentIntent failed: InternalServerException` in the backend's console | The restricted key is missing a permission. Stripe's request logs (in Workbench, under **Logs**) show a `403` with the permission it needs. See [Create a restricted key](#create-a-restricted-key) |
| `Something went wrong: AGENTCORE_ERROR` when checkout starts, and `ValidationException` in the backend's console | A wrong payment manager ARN or connector ID |
| The card form shows other payment methods, or an accordion | More than one payment method is turned on in Stripe. See [Restrict this sandbox to cards](#restrict-this-sandbox-to-cards) |
| Stripe.js or the card form doesn't load, and the browser console reports a Content Security Policy error | Your page's Content Security Policy blocks Stripe. See Stripe's [Content Security Policy guidance](https://docs.stripe.com/security/guide#content-security-policy) |
| The approval widget doesn't load | The page's origin must match `MERCHANT_A_ORIGIN` exactly, over HTTPS (or HTTP on localhost for local testing). If your page sets a Content Security Policy, its `frame-src` must allow `https://bedrock-agentcore.<region>.amazonaws.com`. The widget also doesn't start in a browser that automation software controls, such as WebDriver, Playwright or Puppeteer: use your own browser |
| `Payment approval expired.` | The approval wasn't opened within 5 minutes, or wasn't decided within 15. **Try again** asks AgentCore for a new approval |

## Clean up

1. Stop the backend and the client: press Ctrl+C in each terminal.
2. In this guide's folder, with the virtual environment active, run the script with the same Region
   as before, and the same names if you chose your own:

   ```bash
   python stripe_resources.py delete --region us-east-1
   ```

   The script finds the four resources by name and lists them. It stops without deleting anything
   if they don't look like the ones `create` made, for example if the payment manager has another
   connector, or another payment manager uses the role or the credential provider. Type `delete` to
   confirm. The script deletes the connector, the payment manager, the service role and the
   credential provider, in that order, and waits for each deletion to finish before the next.
   AgentCore deletes the key's secret with the credential provider. If a resource is already gone,
   the script says so and goes on, which also makes `delete` the way to clean up after a failed
   `create`.
3. In the Stripe Dashboard, open the restricted key's **...** menu and choose **Expire key**, or
   delete the whole sandbox.

You can then run `deactivate`, and delete the `.venv` folder in this guide's folder.

## Reference

- Setup script: [`stripe_resources.py`](stripe_resources.py)
- Starter template: [`../../01-front-end-checkout-starter-template/`](../../01-front-end-checkout-starter-template/)
- Adapter: [`src/payments/stripe/index.ts`](../../01-front-end-checkout-starter-template/src/payments/stripe/index.ts)
- [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html)
- [Stripe Payment Element](https://docs.stripe.com/payments/payment-element)
- [Stripe testing](https://docs.stripe.com/testing)
- [Stripe restricted API keys](https://docs.stripe.com/keys/restricted-api-keys)
- [Stripe Content Security Policy guidance](https://docs.stripe.com/security/guide#content-security-policy)
