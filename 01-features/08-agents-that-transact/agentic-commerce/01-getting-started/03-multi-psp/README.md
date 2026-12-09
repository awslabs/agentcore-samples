# Multiple PSPs and wallets: let the buyer choose how to pay

Run an agent checkout for a store that offers the wallets and payment service providers (PSPs)
you choose: any one, two or all three of credit and debit cards through Stripe, PayPal and Amazon
Pay. An AI shopping agent builds a cart in a chat. The buyer picks how to pay, approves once in the
AgentCore approval widget, and pays in that PSP's or wallet's own step. Every PSP and wallet
runs in its sandbox, so no real money moves.

## Builds on the starter template

This demo adds a chat agent and a choice of payment methods on top of the
[front-end checkout starter template](../01-front-end-checkout-starter-template/). It reuses the
starter's backend checkout routes and checkout page, and it runs the starter's source from that
folder. So you install the starter first, in the same clone, but don't run it on its own.

## What you'll have at the end

The demo running at `https://127.0.0.1:5173` against your own PSP and wallet sandboxes and
AgentCore Payments resources. The steps set up credit / debit card through Stripe first, then you
can [add PayPal or Amazon Pay](#add-paypal-or-amazon-pay):

- **One PSP or wallet:** the checkout card shows **Continue to checkout** and goes straight to
  that PSP or wallet.
- **Two or three PSPs and wallets:** the agent asks "How would you like to pay?", and the card
  lists them.
- A completed card or PayPal payment ends in `Payment status: CAPTURED`. A "Behind the scenes"
  panel shows each AgentCore Payments call and its connector.

![The agent's cart in the chat, and the checkout card asking how the buyer would like to pay](images/01-how-would-you-like-to-pay.png)

## Before you start

- These tools: Node.js, npm, Python, AWS CLI v2 and [mkcert](https://github.com/FiloSottile/mkcert).
  Check each one and your AWS credentials. Each comment is what you should see:

  ```bash
  node --version                  # v22 or later
  npm --version                   # 11 or later. If older, run npm install -g npm@11
  python3 --version               # Python 3.10 or later
  aws --version                   # aws-cli/2 and more details
  mkcert -version                 # a version number
  aws sts get-caller-identity     # your account and ARN, not an error
  ```

- An AWS account that can use AgentCore Payments in your Region, as Prerequisites in the
  getting-started [README](../README.md) describes. For the set-up, your credentials need the
  AgentCore Payments actions in the
  [administrator policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-admin),
  plus IAM actions. The backend needs the starter's payment calls and
  `bedrock:InvokeModel*` on Claude Haiku 5.5, with model access enabled.
  [How it works](docs/how-it-works.md) lists each action. This asks the model for one token and
  prints `model ready`, or the error:

  ```bash
  aws bedrock-runtime converse --region us-west-2 --model-id us.anthropic.claude-haiku-5-5 --messages '[{"role":"user","content":[{"text":"Hi"}]}]' --inference-config maxTokens=1 > /dev/null && echo 'model ready'
  ```

The commands use `us-west-2`; change it in each for another Region. The agent's default model,
`us.anthropic.claude-haiku-5-5`, is a US cross-Region inference profile that works only in US
Regions. Outside the US, set `AGENT_MODEL_ID` in `.env` (see `env-sample.txt`) to your geography's
profile or the global one, such as `global.anthropic.claude-haiku-5-5`, and use that ID in the
command above.

## 1. Install

Clone this repository and open `01-getting-started/03-multi-psp` in a terminal.

1. Install the starter template's packages, in its folder. This installs the Buyer Approval SDK
   and the AgentCore JavaScript client from npm:

   ```bash
   cd ../01-front-end-checkout-starter-template
   npm install
   ```

2. Back in this folder, install the demo's packages, Boto3 for the setup script, and a
   certificate for `https://127.0.0.1`:

   ```bash
   cd ../03-multi-psp
   npm install
   python3 -m venv ~/agentcore-payments-samples/venv
   ~/agentcore-payments-samples/venv/bin/pip install -r requirements.txt
   mkcert -install && mkcert -cert-file 127.0.0.1.pem -key-file 127.0.0.1-key.pem 127.0.0.1
   ```

## 2. Set up Stripe

The [Stripe guide](../02-single-psp-usage-guides/stripe/) explains each step. The script creates
every AgentCore and IAM resource, so you don't need that guide's AWS steps.

1. **Create a sandbox.** In the [Stripe Dashboard](https://dashboard.stripe.com/), open the
   account menu at the top left and choose **Switch to sandbox**, then **Create sandbox**. Turn
   off **Copy live account to sandbox**, then choose **Create sandbox**.
2. **Create a restricted key.** Go to **Developers**, then **API keys**, and under **Restricted
   keys** choose **Create restricted key**. Choose **Providing this key to a third-party
   application**, enter a name and URL for your records, tick **Customize permissions for this
   key**, and choose **Continue**. Set **Customers**, **PaymentIntents**, **SetupIntents** and
   **Checkout Sessions** to **Write**, and **Charges** and **PaymentMethods** to **Read**. (Write
   on PaymentMethods is needed only if you cancel `SETUP` payment intents after the buyer saves a
   payment method; this demo doesn't use `SETUP`.) Then choose **Create key**. The key starts
   with `rk_test_`.
3. **Copy the publishable key** (`pk_test_…`) under **Standard keys**. It's designed for web
   pages, so it isn't a secret.
4. **Offer cards only.** In **Settings**, **Payments**, **Payment methods**, turn off every method
   except **Cards**.

## 3. Create the AgentCore resources

From this folder, run [`setup_resources.py`](setup_resources.py). Replace `pk_test_...` with your
Stripe publishable key:

```bash
~/agentcore-payments-samples/venv/bin/python setup_resources.py create --region us-west-2 --stripe --stripe-publishable-key pk_test_...
```

The card form won't load with the `pk_test_...` placeholder.

The script prints your account and Region, then asks for the restricted key at a hidden prompt. It
sends each secret only to AgentCore, which keeps it in AWS Secrets Manager, and never
prints or writes one. It creates a credential provider, a service role, a payment manager and a
connector, waits until the payment manager and connector are `READY`, and writes this folder's
`.env` from `env-sample.txt`, in about 15 seconds.

If a step fails, fix the cause and run `create` again: it reuses what's there.

## 4. Run the demo and pay

Start the backend and the client in two terminals:

```bash
npm run dev:server   # the backend, on 127.0.0.1:8787
npm run dev:client   # https://127.0.0.1:5173, passing /api to the backend
```

The backend's first lines show each method and its PSP or wallet:

```text
AnyCompany Coffee backend listening on 127.0.0.1:8787
  Agent model: us.anthropic.claude-haiku-5-5 in us-west-2
  AgentCore: us-west-2
  Payment methods: Credit / debit card -> Stripe connector
    One method, so the chat checks out with it and doesn't ask "How would you like to pay?"
  Merchant site: https://127.0.0.1:5173
```

Then, in your own browser, not one that automation software controls:

1. Open `https://127.0.0.1:5173`. Ask for something, for example "Two ceramic mugs and a bag of
   house blend, please", or choose one of the example requests. The agent builds the cart and
   shows a checkout card.
2. Choose **Continue to checkout**. The backend calls `CreatePaymentIntent` on the Stripe
   connector, then `CreateBuyerApprovalUrl`, and "Behind the scenes" shows both.
3. The AgentCore approval widget opens in the chat with the store, the item count and the total.
   Choose **Approve and continue**.
4. Stripe's card form appears in the checkout card. Pay with Stripe's **Visa** test card (see
   [Test data](#test-data)), any future expiry date and any three-digit security code.
5. The backend calls `AuthorizePaymentIntent`, and the card shows the status it returns:
   `Payment status: CAPTURED`.

**New conversation** empties the cart and cancels any intent whose PSP or wallet step never started.
It is disabled from the moment you submit the PSP's or wallet's form until the payment's status
shows.

## Add PayPal or Amazon Pay

With two or more PSPs and wallets, the buyer chooses how to pay. Set up each PSP or wallet you
add, then run `create` again.

### Set up PayPal

1. Sign in to the [PayPal Developer Dashboard](https://developer.paypal.com/dashboard/).
2. In **Testing Tools → Sandbox Accounts**, note the sandbox **Personal** account. You pay with
   it.
3. In **Apps & Credentials**, select **Sandbox**, and choose **Create App**. Choose **Merchant** as
   the type and the sandbox Business account, then choose **Create App**.
4. Keep the app's page open: it shows the **Client ID** and the **Secret**.

The script asks for the client ID, and for the secret at a hidden prompt.

### Set up Amazon Pay

Amazon Pay needs an Amazon Pay merchant account registered for your business. With one, these
steps take about an hour. Without one, use cards and PayPal. The
[Amazon Pay guide](../02-single-psp-usage-guides/amazon-pay/README.md) explains each step, under
Set up Amazon Pay Sandbox.

1. Register an Amazon Pay merchant account, as
   [Register an Amazon Pay merchant account](../02-single-psp-usage-guides/amazon-pay/merchant-registration.md)
   describes, and test in its Sandbox view. This demo charges in USD, so use a US (NA) Amazon Pay
   Sandbox merchant account. A Sandbox-only developer account doesn't work with AgentCore.
2. In Seller Central, in **Production** view, go to **Integration → Integration Central**. Note
   the **Merchant ID**. Under **Manage client ID/store ID(s)**, choose **View client ID/store
   ID(s)** and note the **Store ID** (`amzn1.application-oa2-client.…`).
3. Still in **Production** view, in **MWS Authorizations**, choose **Authorize new developer**.
   Enter `AgentCore payments` and the developer ID for a US (NA) merchant, `1000000003070`. Copy
   the **MWS Auth Token** (`amzn.mws.…`).
4. Switch to **Sandbox View**. In **Integration → Test Accounts**, create a test buyer. You pay
   with it.

The script asks for the merchant ID and the store ID, and for the MWS auth token at a hidden
prompt, and sets the Amazon Pay region to NA. To skip the two ID prompts, pass them as options:

```bash
~/agentcore-payments-samples/venv/bin/python setup_resources.py create --region us-west-2 --amazon-pay --amazon-pay-merchant-id <Merchant ID> --amazon-pay-store-id <Store ID>
```

Omit either option to be prompted for it.

### Run create again

Run `create` with the new PSP's or wallet's option, then restart `npm run dev:server`. For PayPal:

```bash
~/agentcore-payments-samples/venv/bin/python setup_resources.py create --region us-west-2 --paypal
```

Use `--amazon-pay` for Amazon Pay, or give both options. Without Stripe, run `create` with only
the options of the PSPs and wallets you set up. The payment manager and your other connectors
keep their IDs. The script updates the service role's policy and `.env`, and saves the old `.env`
as `.env.bak`.

### Pay with a choice of methods

1. Ask for something as before. The checkout card asks how you'd like to pay (the picture at the
   top). Pick a method and choose **Continue**. You can also name it in a message, such as "I'll
   pay with PayPal.": the card shows it selected, and you still choose **Continue**.

   ![The checkout card with PayPal selected, because the buyer named it in the request](images/03-method-named-in-chat.png)

   "Behind the scenes" shows the intent on that method's connector:

   ![Behind the scenes: the intent created on the PayPal connector, and the approval link issued](images/04-behind-the-scenes.png)

2. Approve, then pay in that PSP's or wallet's own step, with [test data](#test-data):
   - **PayPal:** choose **Continue with PayPal**, and sign in and pay in PayPal's pop-up window.
   - **Amazon Pay:** choose the **Amazon Pay** button, and pay in Amazon Pay's window. Then the
     chat's tab reloads and finishes the payment in the same card.

Start a checkout again and choose **Change payment method** while the approval widget is showing
(before you approve). The backend cancels the first intent and creates one on the other connector,
which needs a new approval. After you approve, the first intent is no longer cancelled, and once
you submit the PSP's or wallet's form, the button is hidden until that payment ends:

![After Change payment method: the first intent is cancelled, and a PayPal intent asks for a new approval](images/02-approval-after-changing-method.png)

### Remove a PSP or wallet

Run `remove` with the PSP's or wallet's option, then restart `npm run dev:server`, which offers
the method until then. For Amazon Pay:

```bash
~/agentcore-payments-samples/venv/bin/python setup_resources.py remove --region us-west-2 --amazon-pay
```

After you type `remove`, it deletes the PSP's or wallet's connector and credential provider and
clears its connector ID in `.env`.

## Test data

| Method | Use | What the chat shows |
| --- | --- | --- |
| Credit / debit card | **Visa**, under "Simulate a payment by card brand", with any future expiry date and any three-digit security code | `Payment status: CAPTURED` |
| Credit / debit card | **Generic decline**, under "Simulate a declined payment" | Stripe's form says the card was declined and stays open. Pay again with the Visa card |
| Credit / debit card | **Authenticate unless set up**, under "Test 3D Secure authentication" | Stripe's **3D Secure 2 Test Page**. Choose **Complete**, then `Payment status: CAPTURED` |
| PayPal | Your sandbox Personal account, not the Business account | PayPal's window closes, then `Payment status: CAPTURED` |
| PayPal | Close PayPal's window without paying | `Checkout canceled.` with **Try again** and **Start over** |
| Amazon Pay | Your Sandbox test buyer | Back in the chat, `Payment status: CAPTURED` |
| Amazon Pay | **Cancel and return to merchant's website** on Amazon Pay's page | `Checkout canceled.` with **Try again** and **Start over** |
| Amazon Pay | Your Sandbox test buyer, with a decline card ending `3434` | `Payment not completed (status: INITIATED). Choose Try again to pay again.` |

The Stripe cards are named as on [Stripe's testing documentation](https://docs.stripe.com/testing), which lists their numbers.

After an Amazon Pay decline, **Try again** starts a new checkout with a new payment intent and a
new approval. The old intent stays `INITIATED` until AgentCore's payment window ends; the sample
doesn't cancel it, because the buyer may already have paid.

A real PayPal buyer cancel is assumed to surface as a first-attempt `ValidationException`. Only
that definite refusal (`402 PAYMENT_NOT_COMPLETED`) shows `Checkout canceled.`. If Authorize fails
any other way, the card reads `GetPaymentIntent` and shows its status (for example `Payment status:
INITIATED`) instead of claiming a cancellation.

## Troubleshooting

| What you see | Likely cause |
| --- | --- |
| The script stops with "This version of Boto3 can't create … connectors" | Boto3 is older than 1.44.15. Run `~/agentcore-payments-samples/venv/bin/pip install --upgrade -r requirements.txt`, then run the script again |
| The script prints "not created" and "not available for this account" for a connector | AgentCore payments refused that connector type. Stripe, PayPal and Amazon Pay connectors are available only in these five Regions: US East (N. Virginia), US East (Ohio), US West (Oregon), Europe (Ireland), and Europe (Paris). Check that `--region` is one of the [agentic-commerce Regions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html#payments-agentic-commerce-regions). The other connectors work without it |
| `create` stops with `CreatePaymentManager` and an error about the role | IAM hadn't finished setting up the new service role. Run `create` again |
| `create` says a credential provider is "already there, reused", but you meant to change its values | `create` keeps a credential provider's values. Run `remove` for that PSP or wallet, then `create` again |
| The script stops with `ValidationException` "Amazon Pay did not accept the credential provider's authorization token" | The MWS auth token isn't from your merchant's authorization of AgentCore Payments, or the developer ID doesn't match your merchant's region. See Troubleshooting in the [Amazon Pay guide](../02-single-psp-usage-guides/amazon-pay/README.md) |
| The browser shows Vite's error overlay: `Failed to resolve import "@aws/buyer-approval-sdk-agentcore-payments"` | The Buyer Approval SDK isn't installed in the starter template's folder. Install it as in Install, step 1, then restart `npm run dev:client` |
| The chat says "The assistant couldn't answer just now. Your cart hasn't changed." and the backend prints `agent run failed: AccessDeniedException` | The backend's credentials can't invoke the model, access to the model isn't enabled, or `AGENT_MODEL_ID` isn't a profile for your Region. See The backend's permissions in [How it works](docs/how-it-works.md) |
| The approval widget says "This approval page can't be shown in this browser." | Automation software such as Playwright or Selenium controls the browser. Approve in your own browser |
| The backend prints `Payment methods: none` | No connector ID is set in `.env`. Run `create` again |
| The backend prints `NOT SET, so that PSP's or wallet's form can't load:` and a variable | Set that browser-safe value in `.env`: `STRIPE_PUBLISHABLE_KEY`, `PAYPAL_CLIENT_ID` or `AMAZON_PAY_REGION` |
| The checkout card shows `Something went wrong: AGENTCORE_ERROR`, and the backend prints `AccessDeniedException` | The backend's credentials can't call the payment operations on your payment manager, including `bedrock-agentcore:CancelPaymentIntent` |
| **New conversation** shows "A checkout is still starting." | A checkout was still creating its intent (`409 CHECKOUT_IN_PROGRESS`), so the reset would have missed it. Choose **New conversation** again |
| PayPal's window doesn't open | The browser blocked the pop-up. Allow pop-ups for `https://127.0.0.1:5173`, then choose **Try again** |
| `npm run dev:client` stops because port 5173 is in use, or says `MERCHANT_A_ORIGIN must be …` | The backend's origin check and the approval widget need exactly `https://127.0.0.1:5173` (or `https://localhost:5173`), so the client won't move to another port or host |

## Clean up

1. In the chat, choose **New conversation** to cancel any intent whose PSP or wallet step never started. Then
   press Ctrl+C in both terminals.
2. Delete what the script created, with the same Region (and `--prefix`, if you passed one):

   ```bash
   ~/agentcore-payments-samples/venv/bin/python setup_resources.py delete --region us-west-2
   ```

   It lists what it found and asks you to type `delete`, then deletes it all, with the secrets
   AgentCore keeps for the credential providers. If a step fails, run `delete` again: it skips
   what's already gone.
3. At each PSP and wallet: in Stripe, expire the restricted key or delete the sandbox. In PayPal,
   delete the sandbox app. In Seller Central's Production view, remove the AgentCore Payments
   authorization under **MWS Authorizations** if you like.
4. Delete `~/agentcore-payments-samples` when you no longer need the virtual environment, and
   `.env`, `.env.bak` and the two `127.0.0.1*.pem` files in this folder.
5. If you don't use mkcert for anything else, run `mkcert -uninstall`.
6. Delete `node_modules` in this folder and the starter's if you no longer need them.

## How it works

[How it works](docs/how-it-works.md) explains the routing, the agent, how the PSPs and wallets
differ, the setup script's resources and IAM actions, and common questions.

## Security notes

This is a sample for your own computer, not for deployment. The backend listens on `127.0.0.1`
only, and Vite listens only on the host in `MERCHANT_A_ORIGIN`. The routes that change state
accept requests only from the merchant's own page, and the agent's replies are shown as text,
never as HTML.

The agent has no AgentCore Payments permissions: its tools search the catalog, change the cart
and offer the methods. The starter's checkout routes make every payment call, on the backend's
credentials. [How it works](docs/how-it-works.md) lists what each role needs in production.

Never commit `.env`, certificate keys, SDK tarballs, or real connector or resource IDs.

## Tested versions

| Item | Version |
| --- | --- |
| AWS Region | us-west-2 |
| Operating system | macOS 26.7.3 |
| Node.js | 24.21.0, with npm 11.19.0 |
| Python | 3.14.7 with Boto3 1.44.17 (offline setup-script checks) |
| AWS CLI v2 | 2.36.45 |
| Buyer Approval SDK | 0.3.0 |
| AgentCore JavaScript client | `@aws-sdk/client-bedrock-agentcore` 3.1181.0 |
| Strands Agents | `@strands-agents/sdk` 1.19.0, on Claude Haiku 5.5 (`us.anthropic.claude-haiku-5-5`) |
| `@stripe/stripe-js` and `@paypal/paypal-js` | 9.17.0 and 11.1.1 |

| PSP or wallet | Tested in this sample |
| --- | --- |
| Credit / debit card, through Stripe | End to end, with Buyer Approval SDK 0.3.0 |
| PayPal | End to end, with earlier builds of the client and the Buyer Approval SDK |
| Amazon Pay | |

## License

This sample is licensed under the Apache License 2.0. See the
[LICENSE](https://github.com/awslabs/agentcore-samples/blob/main/LICENSE) file.
