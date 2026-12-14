# Amazon Pay

Agent checkout with Amazon Pay as the only payment option, using Amazon Bedrock AgentCore
Payments. The buyer approves the purchase in the AgentCore widget, then signs in and pays in
Amazon Pay's window, and comes back to the store.


> This guide uses Amazon Pay Sandbox only. No real payments are made.

## What the reader will have at the end

The starter template's checkout, running at `https://localhost:5173` on your computer with Amazon
Pay as its only payment option. It creates a PaymentIntent against an Amazon Pay payment connector,
captures buyer approval in the AgentCore widget, lets the buyer pay with an Amazon Pay Sandbox test
buyer, and shows the status that `AuthorizePaymentIntent` returns. A completed payment ends in
`CAPTURED`. Sandbox moves no real money.

The buyer's path:

1. On the cart, the buyer chooses **Continue to checkout**.
2. The buyer approves the purchase in the AgentCore widget.
3. The buyer chooses the **Amazon Pay** button. Amazon Pay opens its checkout in its own window,
   which the browser shows as a pop-up or a new tab depending on the window size. For some regions,
   for example EU, Amazon Pay uses the checkout tab itself. The buyer signs in, checks the payment
   method and the order total, and chooses **Pay now**.
4. Amazon Pay closes its window and loads the result in the checkout tab. The checkout page shows
   the order again and `Payment status: CAPTURED`.

Unlike Stripe and PayPal, Amazon Pay finishes by reloading the checkout tab. The template keeps what
it needs in that tab and completes the payment as the page loads. See
[How the Amazon Pay adapter works](#how-the-amazon-pay-adapter-works).

## Prerequisites

**Your computer**

- Node.js 20.19 or later, with npm 11 or later. Check with `npm --version`; npm 10, which comes
  with Node.js 22, can fail during `npm install`.
- [mkcert](https://github.com/FiloSottile/mkcert), or another way to serve `https://localhost`.

**Amazon Pay**

- An Amazon Pay merchant account, with basic registration complete. This guide uses a US merchant
  (Amazon Pay region **NA**, ledger currency USD). See
  [Register an Amazon Pay merchant account](merchant-registration.md).
  [Set up Amazon Pay Sandbox](#set-up-amazon-pay-sandbox) covers what you need from it.
- An Amazon Pay Sandbox test buyer for that merchant. See Amazon Pay's
  [Creating Sandbox test buyer accounts](https://developer.amazon.com/docs/amazon-pay-checkout/amazon-pay-sandbox-accounts.html).

You don't need Amazon Pay keys. AgentCore signs every Amazon Pay request and the button payload
with its own key. You authorize AgentCore once in Seller Central, and give AgentCore the MWS auth
token that Seller Central issues.

**AWS**

- An AWS account, in an AWS Region where AgentCore Payments is available. See
  [Supported AWS Regions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html).
- Python 3.10 or later, for the setup script.
- AWS credentials that allow the actions that the setup script calls:

| Command | Actions |
| --- | --- |
| `create` | `bedrock-agentcore:CreatePaymentCredentialProvider`, `bedrock-agentcore:GetPaymentCredentialProvider`, `iam:GetRole`, `iam:CreateRole`, `iam:PutRolePolicy`, `iam:PassRole` on the service role, `bedrock-agentcore:ListPaymentManagers`, `bedrock-agentcore:CreatePaymentManager`, `bedrock-agentcore:GetPaymentManager`, `bedrock-agentcore:CreatePaymentConnector`, `bedrock-agentcore:GetPaymentConnector` |
| `delete` | `bedrock-agentcore:GetPaymentCredentialProvider`, `bedrock-agentcore:ListPaymentManagers`, `bedrock-agentcore:ListPaymentConnectors`, `bedrock-agentcore:DeletePaymentConnector`, `bedrock-agentcore:GetPaymentConnector`, `bedrock-agentcore:DeletePaymentManager`, `bedrock-agentcore:GetPaymentManager`, `iam:GetRole`, `iam:ListAttachedRolePolicies`, `iam:ListRolePolicies`, `iam:GetRolePolicy`, `iam:DeleteRolePolicy`, `iam:DeleteRole`, `bedrock-agentcore:DeletePaymentCredentialProvider`, `secretsmanager:DescribeSecret`, and `secretsmanager:DeleteSecret` if the token secret stays behind |

[IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html)
has complete example policies.

## Set up Amazon Pay Sandbox
The script needs three values from your Amazon Pay merchant account: the merchant ID, the store ID,
and an MWS auth token. [Set up Amazon Pay](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-amazon-pay.html)
in the AgentCore Developer Guide explains where to find each value in Seller Central, and which
values not to use.

1. If you don't have an Amazon Pay merchant account yet, register one. Basic registration is enough
   for Sandbox. [Register an Amazon Pay merchant account](merchant-registration.md) lists what each
   page asks for. If you already have one, see
   [If you already have an Amazon Pay merchant account](merchant-registration.md#if-you-already-have-an-amazon-pay-merchant-account).
2. In Seller Central, in **Production** view, note your **Merchant ID** and **Store ID**
   (`amzn1.application-oa2-client.…`) from **Integration** → **Integration Central**.
3. Still in **Production** view, authorize AgentCore Payments under **MWS Authorizations**, with
   developer ID `1000000003070` for a US (`NA`) merchant or `1000000003071` for an EU merchant, and
   copy the **MWS Auth Token** (`amzn.mws.…`). See
   [Grant AgentCore payments access to your merchant account](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-amazon-pay.html#payments-amazon-pay-grant-access).
4. Switch Seller Central to **Amazon Pay (Sandbox View)**. Under **Integration**, choose
   **Test Accounts**, and create a test buyer with an email address and password that differ from
   your Production account's. You sign in as this buyer to pay. See Amazon Pay's
   [Creating Sandbox test buyer accounts](https://developer.amazon.com/docs/amazon-pay-checkout/amazon-pay-sandbox-accounts.html).

The MWS auth token is a credential. It goes only into the credential provider. Keep it out of the
template's files, `.env`, your shell history, and source control. Use the token from your own
merchant's authorization of AgentCore Payments: a token issued to another developer doesn't work.

## Create the AgentCore resources
The AgentCore resources come from [`amazon_pay_resources.py`](amazon_pay_resources.py), a Boto3
script in this folder. It creates four resources, in this order:

1. **A credential provider** for your Amazon Pay merchant: your merchant ID, store ID, Amazon Pay
   region, and MWS auth token. AgentCore keeps the token in AWS Secrets Manager.
2. **A service role** that the payment manager assumes to read the token. Its trust policy lets
   only AgentCore assume it, for this payment manager in your account and Region.
3. **A payment manager**, with the `AWS_IAM` authorizer and the service role.
4. **An Amazon Pay payment connector** on the payment manager, with the credential provider.
   AgentCore checks your MWS auth token with Amazon Pay when it creates the connector.

The resources use fixed AnyCompany names, such as `AnyCompanyAmazonPayManager`.

1. From the root of your clone, go to this guide's folder, create a virtual environment, and
   install Boto3:
   ```bash
   cd 01-getting-started/02-single-psp-usage-guides/amazon-pay
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Run the script with your AWS Region, your merchant's Amazon Pay region, and the merchant ID
   and store ID from [Set up Amazon Pay Sandbox](#set-up-amazon-pay-sandbox):
   ```bash
   python amazon_pay_resources.py create --region us-east-1 --amazon-pay-region NA \
     --merchant-id <merchant-id> --store-id <store-id>
   ```
   `--amazon-pay-region` is your merchant's Amazon Pay region: `NA` for a US merchant, `EU` for an
   EU merchant. It's not the AWS Region.

   The script uses your usual AWS credentials, for example the profile in `AWS_PROFILE`. It asks
   for the MWS auth token without showing it, and never prints the token or writes it to a file.
   To set the token in advance instead, run the following and paste the token. Don't type it on
   the command line, which saves it in your shell history.
   ```bash
   read -rs AMAZON_PAY_MWS_AUTH_TOKEN && export AMAZON_PAY_MWS_AUTH_TOKEN
   ```
3. The script creates the four resources and waits until the payment manager and the connector
   are `READY`. A new IAM role can take about 2 minutes to work, so the script retries the payment
   manager until the role works. It ends by printing three lines for the template's `.env`:
   ```text
   AGENTCORE_PAYMENT_MANAGER_ARN=arn:aws:bedrock-agentcore:us-east-1:<account-id>:payment-manager/<payment-manager-id>
   AMAZON_PAY_PAYMENT_CONNECTOR_ID=<payment-connector-id>
   AMAZON_PAY_REGION=NA
   ```

If a step fails, the script lists what it already created and the `delete` command that removes
it. If the script says that your Boto3 can't create Amazon Pay connectors, run
`pip install --upgrade -r requirements.txt` and run it again.

A `READY` connector means AgentCore accepted your token. Run one Sandbox payment, as in
[Test it](#test-it), before you rely on the setup.

## Configure and run the starter template

1. Install the template's packages, and the two AgentCore packages that it loads at run time:

   ```bash
   cd 01-getting-started/01-front-end-checkout-starter-template
   npm install
   npm install @aws-sdk/client-bedrock-agentcore
   npm install --save-exact @aws/buyer-approval-sdk-agentcore-payments@0.3.0
   ```

   The backend calls the AgentCore data plane (`CreatePaymentIntent`, `CreateBuyerApprovalUrl`,
   `InitiatePaymentIntent`, `AuthorizePaymentIntent`, and `GetPaymentIntent`) with the AWS SDK for
   JavaScript, `@aws-sdk/client-bedrock-agentcore`, and your AWS credentials. The checkout page
   shows the AgentCore buyer approval widget with `@aws/buyer-approval-sdk-agentcore-payments`.

2. In the template's folder, create your settings file:

   ```bash
   cp env-sample.txt .env
   ```

   In `.env`, remove the `#` in front of the two Amazon Pay lines, and set these values from the
   script's output:

   | Setting | Value | Where it goes |
   | --- | --- | --- |
   | `AGENTCORE_PAYMENT_MANAGER_ARN` | The payment manager's ARN | Stays in the backend |
   | `AMAZON_PAY_PAYMENT_CONNECTOR_ID` | The connector's ID | Stays in the backend |
   | `AMAZON_PAY_REGION` | `NA` or `EU`, the same value as `--amazon-pay-region` | Reaches the browser, where it selects Amazon Pay's `checkout.js` for that region |

   Leave `STRIPE_PAYMENT_CONNECTOR_ID` empty, so that Amazon Pay is the only payment option and
   the page skips the payment-method screen. `.env` holds no Amazon Pay token or key.
   `src/server/config/index.ts` already maps the `AMAZON_PAY` payment method to
   `AMAZON_PAY_PAYMENT_CONNECTOR_ID`, so you change no code.

3. Check the code, create a local certificate, and start the backend and the client, each in its
   own terminal, from the template's folder:

   ```bash
   npm run verify
   mkcert -install && mkcert -cert-file localhost.pem -key-file localhost-key.pem localhost
   AWS_PROFILE=<your-profile> npm run dev:server     # terminal 1: backend on 127.0.0.1:8787
   npm run dev:client                                # terminal 2: https://localhost:5173
   ```

   The backend uses your AWS credentials from the standard credential chain, for example
   `AWS_PROFILE`, and reaches AgentCore in the payment manager ARN's Region.
   `npm run verify` finishes without errors. It type-checks and builds the template.

   When the backend starts, it prints its settings. With Amazon Pay set up, they read:

   ```text
   ecommerce-agent-checkout backend listening on :8787
     AgentCore payment manager: <region>
     Payment methods: AMAZON_PAY -> AMAZON_PAY
     Checkout flow: use case 1, one PSP (no payment-method prompt)
     Amazon Pay region: NA
     Merchant sites: https://localhost:5173, https://localhost:5174
   ```

   The second site is a default in the template's settings code. You use only the first.

   Amazon Pay Sandbox doesn't check your store's JavaScript origins, so the button works at
   `https://localhost:5173` whether or not that address is approved. If you add a local address in
   Seller Central and Amazon Pay declines it, Sandbox checkout still works.

   The backend listens on `127.0.0.1:8787` only. Vite listens on `localhost:5173`.
   Don't add `--host` to the Vite command, because that opens it to your network.

4. Keep `.env`, `node_modules/`, and the certificate files out of every commit. This
   repository's ignore rules don't cover them yet.

## How the Amazon Pay adapter works

The [Amazon Pay adapter](../../01-front-end-checkout-starter-template/src/payments/amazon-pay/index.ts)
declares processor `AMAZON_PAY` and supported payment methods `["AMAZON_PAY"]`. It accepts this
bootstrap and nothing else:

| Field | Where it comes from | Safe in the browser |
| --- | --- | --- |
| `buttonPayload` | AgentCore's `partnerIntentData` from `InitiatePaymentIntent`: the Amazon Pay checkout session payload, with the amount and the return URL | Yes |
| `signature`, `algorithm` | `partnerIntentData`: AgentCore's signature of `buttonPayload`, and `AMZN-PAY-RSASSA-PSS-V2`, the only algorithm the adapter accepts | Yes. The signing key stays with AgentCore |
| `publicKeyId`, `merchantId`, `ledgerCurrency`, `productType`, `placement` | `partnerIntentData` | Yes |
| `sandbox` | `partnerIntentData`, as a Boolean | Yes |
| `region` | `AMAZON_PAY_REGION`, added by the backend in [`src/server/routes/index.ts`](../../01-front-end-checkout-starter-template/src/server/routes/index.ts), because AgentCore doesn't return it | Yes |

The backend's `AMAZON_PAY_REGION` takes precedence over a `region` that AgentCore returns. The
adapter rejects every other field.

The adapter loads `checkout.js` for the region (`static-na.payments-amazon.com` for NA) and makes
this call:

```ts
window.amazon.Pay.renderButton(`#${buttonId}`, {
  merchantId, publicKeyId, ledgerCurrency, productType, placement,
  sandbox, // true
  createCheckoutSessionConfig: {
    payloadJSON: buttonPayload,
    signature,
    algorithm, // AMZN-PAY-RSASSA-PSS-V2. Without it, Amazon Pay checks the signature with the older algorithm
    publicKeyId,
  },
});
```

### The redirect and the return

With a card or PayPal, the checkout page stays open and learns how the payment ended from the
adapter's events. Amazon Pay has no such event: it ends by loading a URL in the checkout tab, so
the checkout page completes the payment when it loads again:

1. **Before the button appears.** The adapter sends a `REDIRECT_PENDING` event. The checkout page
   then saves the one-time return state from `InitiatePaymentIntent`, its CSRF token, and the order
   summary in `sessionStorage`, for this browser tab only. A window that Amazon Pay opens from the
   tab gets a copy.
2. **On Amazon Pay.** The buyer signs in and pays. Amazon Pay processes the checkout, closes its
   window if it opened one, and loads the `returnUrl` that the backend set in `CreatePaymentIntent`
   in the checkout tab: `https://localhost:5173/checkout/return?amazonCheckoutSessionId=<id>`. The
   backend uses this return path for Amazon Pay only.
3. **Back on the checkout page.** As the page loads,
   [`redirect-return.ts`](../../01-front-end-checkout-starter-template/src/client/checkout/redirect-return.ts)
   reads and checks `amazonCheckoutSessionId`, and changes the address back to
   `https://localhost:5173/`. The checkout page shows the saved order summary, sends the ID and the
   saved state to `/api/payments/complete` once, and removes the saved state.
4. **On the backend.** The route checks the ID, uses up the one-time return state, and calls
   `AuthorizePaymentIntent` with the ID as `partnerCallbackResult`. Amazon Pay requires it.

Only the status from `AuthorizePaymentIntent` counts as the payment's result. Coming back from
Amazon Pay doesn't mean the payment succeeded. The `amazonCheckoutSessionId` comes from the
browser's address bar, and the template checks only its format. AgentCore checks that the Amazon
Pay checkout session belongs to the payment intent before it completes anything.

The saved state stays until the backend answers, so if the request to `/api/payments/complete`
fails on the way, **Try again** sends the same return again. If the first request did reach the
backend, the state is used up, and **Try again** shows the payment's status instead.
If the buyer reloads the page before the backend answers, the page resumes the return in the same
way, for up to 15 minutes after Amazon Pay returned. If the backend reports an error whose result
is unknown, such as a timeout, the page keeps the state too: a reload and **Try again** only read
the payment's status, because the first payment can still complete. After 15 minutes, or once
AgentCore has refused the payment, for example because Amazon Pay declined it, a reload shows the
cart and **Try again** starts a new checkout. **Start over**
forgets the saved state, so a payment still open in Amazon Pay's window can no longer complete.
If the browser can't save the state, for example because storage is turned off, the page shows
`Something went wrong: REDIRECT_STATE_UNAVAILABLE` instead of the Amazon Pay button.

The template uses the INSTANT capture strategy, so a completed payment ends in `CAPTURED`.

> **Serve the return path.** Amazon Pay loads `/checkout/return` in the buyer's tab, and the
> payment completes only if that path serves the checkout page. In development, Vite does this. If
> you serve the client another way, add a single-page app fallback for `/checkout/return`.
> Otherwise the buyer sees a 404 page and the payment isn't completed.

The adapter's events:

| Event | Cause | What the page does next | What the buyer sees |
| --- | --- | --- | --- |
| `REDIRECT_PENDING` | The adapter is about to show the button, which ends by reloading the tab | Saves the return state for the return | Nothing |
| `READY` | The adapter rendered the button | Waits for the buyer | The **Amazon Pay** button |
| `ERROR` | `checkout.js` didn't load (`SDK_LOAD_FAILED`), or the button didn't render (`MOUNT_FAILED`) | Ends the payment run | `Something went wrong:` and the code, with **Try again** and **Start over** |

The adapter never sends `PROCESSOR_FLOW_RETURNED` or `BUYER_CANCELED`: the return takes the place
of the first. When the buyer cancels, Amazon Pay closes its window and reloads the page that showed
the button, `https://localhost:5173/`, also with `amazonCheckoutSessionId` added. Only the path
tells a cancel from a payment. `redirect-return.ts` removes the ID from the address bar and forgets
the saved return state, and the page shows `Checkout canceled.`, as it does for a PayPal cancel.

## Test it

### A completed payment

1. Open `https://localhost:5173` in a private browser window.
2. Choose **Continue to checkout**. The cart totals 42.00 USD.
3. Approve in the AgentCore widget.
4. Choose the **Amazon Pay** button. Amazon Pay opens in a pop-up or a new tab. Sign in as your
   Sandbox test buyer. Amazon Pay shows a **Sandbox** badge, your store's name, the payment method (for
   example a Visa test card) with **Change**, and **Order Total: $42.00**. There's no shipping
   address, because the order is `PayOnly`.
5. Choose **Pay now**. Amazon Pay closes its window and reloads the checkout tab. The page shows
   "Example Store A — 42.00 USD", "Confirming your payment…", then `Payment status: CAPTURED`, and
   the address is `https://localhost:5173/` again. The backend's terminal shows
   `POST /api/payments/complete -> 200`.
6. To see the payment as the merchant, open Seller Central in **Sandbox** view. Open the menu
   (**☰**), then choose **Orders** → **Manage Transactions**, and find the 42.00 USD payment.

### A buyer who cancels

1. Choose **Start over**, then **Continue to checkout**, and approve in the AgentCore widget.
2. Choose the **Amazon Pay** button. On Amazon Pay, choose **Cancel and return to merchant's
   website**.
3. Amazon Pay closes its window and reloads the checkout tab, which shows `Checkout canceled.`,
   with **Try again** and **Start over**. The backend's terminal shows no
   `POST /api/payments/complete`, so nothing was authorized.
4. Choose **Try again** to check out again. Each checkout creates a new PaymentIntent and needs a
   new approval in the AgentCore widget.

### A declined payment
1. Choose **Start over**, then **Continue to checkout**, and approve in the AgentCore widget.
2. Choose the **Amazon Pay** button. On Amazon Pay, choose **Change** next to the payment method,
   and choose the Sandbox test card that ends in **3434**. It simulates a decline. See Amazon Pay's
   [Use Sandbox simulations](https://developer.amazon.com/docs/amazon-pay-checkout/sandbox-simulations.html).
3. Choose **Pay now**. Amazon Pay returns to the checkout tab, which shows
   `Payment not completed (status: INITIATED). Choose Try again to pay again.`, with **Try again**
   and **Start over**. The backend's terminal shows `AgentCore AuthorizePaymentIntent failed:
   ValidationException` and `POST /api/payments/complete -> 402`. Nothing was charged.
4. Choose **Try again**. The page starts a new checkout, with a new approval, so the buyer can pay
   with another payment method.

### Tests that don't apply to Amazon Pay

- **3-D Secure.** Amazon Pay runs any card checks on its own page.

## Limits
These are limits of this sample, not of AgentCore Payments. For what AgentCore Payments supports
with Amazon Pay, such as regions, currencies and capture strategies, see
[Set up Amazon Pay](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-amazon-pay.html).

- The sample uses Amazon Pay Sandbox only. Live payments need your store's HTTPS domain approved
  as a JavaScript origin in Seller Central, and approval can take up to 48 hours.
- The template keeps payment details on Amazon Pay's own pages: the buyer chooses and confirms
  how to pay on Amazon Pay, and the template's backend never receives card or bank details. When
  you adapt the template, you are responsible for your own compliance, for example PCI DSS scope
  and privacy obligations such as GDPR for EU buyers. See the
  [AWS shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/).
- The template's cart is in USD, which suits a US (`NA`) merchant. An EU merchant charges in its
  ledger currency, so change the cart's currency to EUR in `src/server/config/index.ts`.
- The template charges at checkout (`INSTANT`). It has no capture-later flow.
- After approval, the buyer must finish on Amazon Pay and come back within 15 minutes
  (`RETURN_STATE_TTL_MINUTES`), and within the starter's checkout session (`SESSION_TTL_MINUTES`,
  30 minutes from **Continue to checkout** by default).
- Amazon Pay must return to the browser tab that started the checkout, because the return state is
  kept per tab. It does unless the buyer copies the URL elsewhere.
- If the backend's answer is lost while Amazon Pay is authorizing, the first payment can still
  complete. The page then only reads the status, for up to 15 minutes. Check the payment's status
  before you choose **Start over**, or **Try again** after those 15 minutes: both start a new
  payment. A production backend would retry completion with the same `clientToken` instead of
  starting a new payment.
- The setup script supports one AWS Region at a time, because the service role's name is fixed
  and IAM roles are global. Run `delete` before you run `create` in another Region.
- The template is a local sample for your computer, not for deployment. If you serve the client
  yourself, `/checkout/return` must serve the checkout page. See
  [The redirect and the return](#the-redirect-and-the-return).
- To offer Amazon Pay next to other PSPs and wallets, see [Multiple PSPs and wallets](../../03-multi-psp/).

## Troubleshooting

The page shows a short code when a step fails, and the backend's terminal shows each request with
its HTTP status.

| Symptom | Cause | Fix |
| --- | --- | --- |
| `AccessDeniedException` "This payment connector type is not available for this account." when you create the connector | Your AWS account isn't enabled for Amazon Pay payment connectors in this Region. Connectors you created earlier keep working | Use a Region where AgentCore Payments e-commerce is available, or contact AWS Support |
| `ValidationException` "Amazon Pay did not accept the credential provider's authorization token" when you create the connector | The MWS auth token isn't from your merchant's authorization of AgentCore Payments, or the developer ID doesn't match your merchant's region | Run `delete`. Authorize the developer ID for your region in Seller Central, then run `create` with the new token |
| `InternalServerException` "Failed to verify the Amazon Pay authorization token. Please retry." when you create the connector | The new service role can't read the token secret yet | Run `delete`, wait 2 minutes, and run `create` again |
| The backend stops at startup with `AMAZON_PAY_REGION must be "NA" or "EU"` | `AMAZON_PAY_REGION` is empty or isn't a supported region code | Set it to the `AMAZON_PAY_REGION` line that the script printed, `NA` or `EU`, and start the backend again |
| After Amazon Pay, the checkout page shows `Something went wrong: PROVIDER_REDIRECT_STATE_INVALID` | The return URL opened in a different tab or browser, more than 15 minutes after approval, or a second time | Choose **Start over**, check out in one tab, and finish on Amazon Pay within 15 minutes. On **Try again** after a network failure, the page shows the payment's status instead of this error, because the first request may have completed the payment |
| After Amazon Pay, the checkout page shows `Checkout is unavailable, so your payment isn't confirmed yet.` | The page loaded, but the browser couldn't download the rest of its code when Amazon Pay reloaded the tab, for example because the development server restarted | Choose **Reload**, or reload the page. It finishes the payment, or shows its status if the payment already completed |
| After Amazon Pay, the checkout page shows `Payment not completed (status: INITIATED)` | AgentCore refused the payment with a `ValidationException`, for example because Amazon Pay declined it. Nothing was charged | Choose **Try again** and pay with another payment method |
| After Amazon Pay, the checkout page shows `Payment status: INITIATED`, and **Try again** shows it again | The backend's terminal shows another AgentCore error, such as a timeout, so the first payment's result is unknown and can still complete | Choose **Try again** after a few seconds. If the status still isn't final after 15 minutes, **Try again** starts a new checkout |
| After Amazon Pay, the checkout page shows `Something went wrong: CHECKOUT_SESSION_ID_INVALID` | The return URL opened without a valid `amazonCheckoutSessionId`, for example from a bookmark | Choose **Start over** |
| Amazon Pay's window doesn't open after the buyer chooses the button | The browser blocked Amazon Pay's pop-up | Allow pop-ups for `https://localhost:5173`, then choose the button again |
| After approval, the page shows `Something went wrong: REDIRECT_STATE_UNAVAILABLE` instead of the Amazon Pay button | The browser can't save the return state, for example because site data or storage is turned off | Allow site data for `https://localhost:5173`, then choose **Try again** |
| Amazon Pay emails that a JavaScript origin such as `https://127.0.0.1:5173` "is not valid" | Amazon Pay approves only public HTTPS domains as origins | Nothing to do for this guide: Sandbox checkout still works. For live payments, add your store's HTTPS domain |
| The button doesn't appear and the browser console shows a `checkout.js` error about the currency or the merchant | `AMAZON_PAY_REGION` doesn't match the merchant, or the order currency isn't the merchant's ledger currency | Set the merchant's region, and use its ledger currency |
| `npm install` stops with `Cannot read properties of null (reading 'edgesOut')` | npm 10, which comes with Node.js 22, can't install the template's packages | Use npm 11 or later |
| `AccessDeniedException` from an AgentCore command | Your credentials lack a permission that the command needs | Check the account's access, and the permissions in [Prerequisites](#prerequisites) |

## Clean up
1. Stop the backend and the Vite server: press Ctrl+C in each terminal.
2. In this guide's folder, with the virtual environment active, delete the four resources:
   ```bash
   python amazon_pay_resources.py delete --region us-east-1
   ```
   The script finds the resources by name, lists them, and asks you to type `delete`. `--yes`
   skips that question, so use it only when you're sure of the Region. The script deletes them in
   reverse order and waits for each one to go. It stops before deleting anything that `create`
   didn't make or that something else still uses: for example, other connectors on the payment
   manager, a connector on another payment manager that uses the credential provider, or a service
   role made for another Region. AgentCore deletes the token's secret with the credential
   provider. If the secret is still there after 2 minutes, the script deletes it; if it can't, it
   prints the secret's ARN to delete in the AWS Secrets Manager console. If a deletion fails, run
   `delete` again: it skips what's already gone.
3. In Seller Central, in **Production** view, under **☰** → **Integration** →
   **Integration Central** → **MWS Authorizations**, you can remove the authorization for
   AgentCore Payments.

## Reference

- Setup script: [`amazon_pay_resources.py`](amazon_pay_resources.py)
- Starter template: [`../../01-front-end-checkout-starter-template/`](../../01-front-end-checkout-starter-template/)
- Adapter: [`../../01-front-end-checkout-starter-template/src/payments/amazon-pay/index.ts`](../../01-front-end-checkout-starter-template/src/payments/amazon-pay/index.ts)
- Return handling: [`../../01-front-end-checkout-starter-template/src/client/checkout/redirect-return.ts`](../../01-front-end-checkout-starter-template/src/client/checkout/redirect-return.ts)
- [Getting started](../../README.md) and the [single PSP and wallet usage guides](../README.md)
- Amazon Pay: [Checkout v2 integration guide](https://developer.amazon.com/docs/amazon-pay-checkout/introduction.html),
  [Add the Amazon Pay button](https://developer.amazon.com/docs/amazon-pay-checkout/add-the-amazon-pay-button.html),
  [Get set up for integration](https://developer.amazon.com/docs/amazon-pay-checkout/get-set-up-for-integration.html),
  and [Amazon Pay Sandbox accounts](https://developer.amazon.com/docs/amazon-pay-checkout/amazon-pay-sandbox-accounts.html)
- AWS: [Set up Amazon Pay](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-amazon-pay.html),
  [Create a payment manager and connector](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-create-manager.html)
  and [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html)
