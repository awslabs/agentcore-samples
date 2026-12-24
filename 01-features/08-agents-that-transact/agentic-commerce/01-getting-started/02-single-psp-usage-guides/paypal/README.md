# PayPal

Agent checkout with PayPal as the single PSP. The buyer approves the purchase in the AgentCore
widget, then signs in and pays in PayPal's own window.

## What the reader will have at the end

The starter template's checkout, running at `https://localhost:5173` on your computer with PayPal
as its only PSP. It creates a PaymentIntent against a PayPal payment connector, captures buyer
approval in the AgentCore widget, lets the buyer pay with a PayPal sandbox account, and shows the
status that `AuthorizePaymentIntent` returns. A completed payment ends in `CAPTURED`. The sandbox
moves no real money.

The buyer's path:

1. On the cart, the buyer chooses **Continue to checkout**.
2. The buyer approves the purchase in the AgentCore widget.
3. The buyer chooses **Continue with PayPal**. PayPal opens in a pop-up window, where the buyer
   signs in, chooses how to pay, and approves. The checkout page stays open behind the window.
4. PayPal's window closes, and the page shows `Payment status: CAPTURED`.

## Steps

1. [Get PayPal sandbox keys](#get-paypal-sandbox-keys).
2. [Install Boto3](#install-boto3) with `pip install -r requirements.txt`.
3. [Create the AgentCore resources](#create-the-agentcore-resources) with
   `python paypal_resources.py create --region <region>`.
4. [Run the starter template](#run-the-starter-template), and [test it](#test-it).
5. [Clean up](#clean-up) with `python paypal_resources.py delete`.

To use the AWS CLI instead of the script, follow [Use the AWS CLI instead](#use-the-aws-cli-instead)
in place of steps 2, 3, and 5. Both ways create the same four resources, with the same names and
the same service role policies.

## Prerequisites

Start with the [shared prerequisites](../../README.md#prerequisites). PayPal adds the following.

**PayPal**

- A PayPal developer account at [developer.paypal.com](https://developer.paypal.com/).
- A sandbox Business account (the seller) and a sandbox Personal account (the buyer). PayPal
  creates one of each for a new developer account.

**AWS**

- Python 3.10 or later, for this guide's script.
- The AWS CLI, if you use it instead of the script.
- AWS credentials that allow the actions that this guide calls. The script and the AWS CLI steps
  call the same actions:

| Step | Actions |
| --- | --- |
| Create the resources | `bedrock-agentcore:CreatePaymentCredentialProvider`, `iam:CreateRole`, `iam:PutRolePolicy`, `iam:PassRole` on the service role, `bedrock-agentcore:CreatePaymentManager`, `bedrock-agentcore:GetPaymentManager`, `bedrock-agentcore:CreatePaymentConnector`, `bedrock-agentcore:GetPaymentConnector` |
| Clean up | `bedrock-agentcore:DeletePaymentConnector`, `bedrock-agentcore:GetPaymentConnector`, `bedrock-agentcore:DeletePaymentManager`, `bedrock-agentcore:GetPaymentManager`, `iam:DeleteRolePolicy`, `iam:DeleteRole`, `bedrock-agentcore:DeletePaymentCredentialProvider` |

The script, [`paypal_resources.py`](paypal_resources.py), also calls `sts:GetCallerIdentity`, which
needs no permission.

## Get PayPal sandbox keys

1. Sign in to the [PayPal Developer Dashboard](https://developer.paypal.com/dashboard/), or sign
   up.
2. Go to **Testing Tools → Sandbox Accounts**. To see an account's email address and password,
   choose **⋯ → View/Edit account**. You sign in as the Personal account to pay, and as the
   Business account to see the payment arrive. Keep the Business account verified, with no manual
   receiving preferences; otherwise PayPal can hold captures as pending.
3. Go to **Apps & Credentials**, select **Sandbox** (not Live), and choose **Create App**. Enter a
   name, choose **Merchant** as the type, choose the sandbox Business account, and choose
   **Create App**. Use this app for AgentCore Payments only.
4. Copy the app's **Client ID** and **Secret**. PayPal shows both once the app exists. Use the
   sandbox values, because AgentCore uses the PayPal sandbox.

The client ID is public and safe in the browser. You put it in the credential provider and in
`PAYPAL_CLIENT_ID`. The secret goes only into the credential provider. Keep it out of the
template's files, `.env`, your shell history, and source control.

## Install Boto3

From the root of your clone, go to this guide's folder, create a virtual environment, and install
Boto3:

```bash
cd 01-getting-started/02-single-psp-usage-guides/paypal
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the script in this folder, with the virtual environment active.

## Create the AgentCore resources

Run the script with your Region in place of `<region>`:

```bash
python paypal_resources.py create --region <region>
```

The script uses your usual AWS credentials, for example the profile in `AWS_PROFILE`. It asks for
your PayPal app's sandbox client ID, and then for its secret. You can set `PAYPAL_CLIENT_ID` and
`PAYPAL_CLIENT_SECRET` instead. The secret doesn't show as you type or paste it, and the script
doesn't print it or save it.

The script's `create` function makes four resources, in this order:

1. **Credential provider** (`AnyCompanyPayPalSandbox`). It stores your PayPal app's client ID and
   secret, for the PayPal sandbox. AgentCore keeps the secret in AWS Secrets Manager.
2. **Service role** (`AnyCompanyPaymentsServiceRole`). AgentCore assumes this role to read your
   PayPal credentials for the payment manager. Only AgentCore payment managers in your account
   and Region can assume it. For its permissions, see `permissions_policy()` in the script, and
   [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html).
3. **Payment manager** (`AnyCompanyPayPalManager`), with the `AWS_IAM` authorizer and the service
   role. A new IAM role can take about 2 minutes to work, so the script tries again until it does.
4. **PayPal payment connector** (`AnyCompanyPayPalConnector`), on the payment manager, with the
   credential provider.

The script waits until the payment manager and the connector are `READY`. It saves the Region and
the resources' IDs in `paypal_state.json`, for `delete`. The file holds no secret, and git ignores
it. At the end, the script prints the three values that the template needs:

```text
AGENTCORE_PAYMENT_MANAGER_ARN=<payment-manager-arn>
PAYPAL_PAYMENT_CONNECTOR_ID=<payment-connector-id>
PAYPAL_CLIENT_ID=<paypal-client-id>
```

If a step fails, the script stops and tells you to run `delete`, which removes what it created.
Then run `create` again.

## Run the starter template

1. Install the template's packages, as the template's
   [README](../../01-front-end-checkout-starter-template/README.md) describes.

   Use npm 11 or later; check with `npm --version`. With npm 10, which comes with Node.js 22,
   `npm install` stops with `Cannot read properties of null (reading 'edgesOut')`.

2. In the template's folder, create your settings file:

   ```bash
   cd 01-getting-started/01-front-end-checkout-starter-template
   cp env-sample.txt .env
   ```

   In `.env`, remove the `#` in front of the two PayPal lines, and set these values:

   | Setting | Value | Where it goes |
   | --- | --- | --- |
   | `AGENTCORE_PAYMENT_MANAGER_ARN` | `<payment-manager-arn>` | Stays in the backend |
   | `PAYPAL_PAYMENT_CONNECTOR_ID` | `<payment-connector-id>` | Stays in the backend |
   | `PAYPAL_CLIENT_ID` | `<paypal-client-id>`, from the same PayPal app as the credential provider | Reaches the browser. It's the only PayPal value that does |

   Leave `STRIPE_PAYMENT_CONNECTOR_ID` empty, so that PayPal is the only PSP and the page skips the
   payment-method screen. `.env` holds no PayPal secret. `src/server/config/index.ts` already maps
   the `PAYPAL` payment method to `PAYPAL_PAYMENT_CONNECTOR_ID`, so you change no code.

3. Check the code, create the local certificate, and start the backend and the client, as in the
   template's [Run it](../../01-front-end-checkout-starter-template/README.md#run-it).
   `npm run verify` finishes without errors. It type-checks and builds the template.

   When the backend starts, it prints its settings. With PayPal set up, they read:

   ```text
   ecommerce-agent-checkout backend listening on :8787
     AgentCore payment manager: <region>
     Payment methods: PAYPAL -> PAYPAL
     Checkout flow: use case 1, one PSP (no payment-method prompt)
     PayPal client ID: set
     Merchant sites: https://localhost:5173, https://localhost:5174
   ```

   The second site is a default in the template's settings code. You use only the first.

   The backend listens on `127.0.0.1:8787` only. Vite listens on `localhost:5173`.
   Don't add `--host` to the Vite command, because that opens it to your network.

4. Keep `.env`, `node_modules/`, and the certificate files out of every commit. This repository's
   ignore rules don't cover them yet.

## Test it

### A completed payment

1. Open `https://localhost:5173` in a private browser window.
2. Choose **Continue to checkout**. The cart totals 42.00 USD.
3. Approve in the AgentCore widget.
4. Choose **Continue with PayPal**. In PayPal's window, sign in with the sandbox Personal account,
   not the Business account. Choose how to pay, and approve.
5. The page shows `Payment status: CAPTURED`.
6. To see the payment as the seller, sign in at [sandbox.paypal.com](https://www.sandbox.paypal.com/)
   with the sandbox Business account and open **Activity**. The 42.00 USD payment shows as
   **Completed**.

### A buyer who cancels

1. Choose **Start over**, then **Continue to checkout**, and approve in the AgentCore widget.
2. Choose **Continue with PayPal**, then close PayPal's window without paying. In testing, PayPal's
   window had no cancel link, so closing it is how the buyer cancels.
3. The page shows `Checkout canceled.`, with **Try again** and **Start over**.
4. Choose **Try again**. **Continue with PayPal** comes back for the same approval, so the buyer
   doesn't approve in the AgentCore widget a second time. Pay this time, and the page shows
   `Payment status: CAPTURED`. **Start over** would return to the cart instead.

### Tests that don't apply to PayPal

- **A decline.** The PayPal sandbox can't simulate a PayPal decline through AgentCore.
- **3-D Secure.** PayPal runs card checks such as 3-D Secure inside its own window.

## Clean up

1. Stop the backend and the Vite server: press Ctrl+C in each terminal.
2. In this guide's folder, with the virtual environment active, run:

   ```bash
   python paypal_resources.py delete
   ```

   The script reads `paypal_state.json`, deletes the connector, the payment manager, the service
   role, and the credential provider, and then deletes the file. AgentCore deletes the PayPal
   secret in Secrets Manager together with the credential provider. If a step fails, run `delete`
   again. It skips what's already gone.

You can then run `deactivate`, and delete the `.venv` folder in this guide's folder.

## Use the AWS CLI instead

These steps take the place of [Install Boto3](#install-boto3),
[Create the AgentCore resources](#create-the-agentcore-resources), and [Clean up](#clean-up). They
create the same four resources as the script, with the same names and the same service role
policies.

### Set up the AWS CLI

The AWS CLI uses your usual AWS credentials, for example the profile in `AWS_PROFILE`.

Check that the AWS CLI offers the PayPal connector type. The command sends no request to AWS.

```bash
aws bedrock-agentcore-control create-payment-connector --generate-cli-skeleton input | grep -o '"payPal"'
```

It prints `"payPal"`. If it prints nothing, see [Troubleshooting](#troubleshooting) before you go
on.

### Create the resources with the AWS CLI

You create four resources, in this order: a credential provider for your PayPal app, a service
role, a payment manager, and a PayPal payment connector. Replace each placeholder, such as
`<region>` and `<account-id>`, with your own value, and use the same value everywhere. The names
are the ones the script uses.

Make a folder outside your clone for the request files, and run this section's commands in it:

```bash
mkdir -p ~/paypal-setup && cd ~/paypal-setup
```

#### 1. Credential provider

The credential provider stores your PayPal app's client ID and secret. Create the request file and
make it readable only by you:

```bash
touch paypal-provider.json && chmod 600 paypal-provider.json
```

Open the file in a text editor, paste this, and fill in your app's values:

```json
{
  "payPalConfiguration": {
    "clientId": "<paypal-client-id>",
    "clientSecret": "<paypal-secret>",
    "environment": "SANDBOX"
  }
}
```

Create the credential provider, then delete the file, even if the command fails:

```bash
aws bedrock-agentcore-control create-payment-credential-provider \
  --name AnyCompanyPayPalSandbox \
  --credential-provider-vendor PayPal \
  --provider-configuration-input file://paypal-provider.json \
  --region <region>

rm paypal-provider.json
```

AgentCore stores the secret in AWS Secrets Manager and returns only the secret's ARN. Note the
`credentialProviderArn` and the `secretArn` in the output:

```json
{
  "name": "AnyCompanyPayPalSandbox",
  "credentialProviderVendor": "PayPal",
  "credentialProviderArn": "<credential-provider-arn>",
  "providerConfigurationOutput": {
    "payPalConfiguration": {
      "clientId": "<paypal-client-id>",
      "clientSecretArn": { "secretArn": "<client-secret-arn>" },
      "clientSecretSource": "MANAGED",
      "environment": "SANDBOX"
    }
  }
}
```

#### 2. Service role

AgentCore assumes this role to read your PayPal credentials for the payment manager. Save the trust
policy as `trust-policy.json`. It lets only AgentCore payment managers in your account and Region
assume the role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": { "aws:SourceAccount": "<account-id>" },
        "ArnLike": { "aws:SourceArn": "arn:aws:bedrock-agentcore:<region>:<account-id>:payment-manager/*" }
      }
    }
  ]
}
```

Save the permissions policy as `permissions-policy.json`, with `<credential-provider-arn>` and
`<client-secret-arn>` from step 1:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "WorkloadIdentityManagement",
      "Effect": "Allow",
      "Action": ["bedrock-agentcore:CreateWorkloadIdentity", "bedrock-agentcore:DeleteWorkloadIdentity"],
      "Resource": [
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default/workload-identity/*"
      ]
    },
    {
      "Sid": "WorkloadIdentityAccess",
      "Effect": "Allow",
      "Action": ["bedrock-agentcore:GetWorkloadAccessToken"],
      "Resource": [
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default/workload-identity/*"
      ]
    },
    {
      "Sid": "PaymentTokenBaseAccess",
      "Effect": "Allow",
      "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
      "Resource": [
        "arn:aws:bedrock-agentcore:<region>:<account-id>:token-vault/default",
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:<region>:<account-id>:workload-identity-directory/default/workload-identity/*"
      ]
    },
    {
      "Sid": "PaymentCredentialProviderProvisioning",
      "Effect": "Allow",
      "Action": [
        "bedrock-agentcore:CreatePaymentCredentialProvider",
        "bedrock-agentcore:GetPaymentCredentialProvider",
        "bedrock-agentcore:TagResource"
      ],
      "Resource": [
        "arn:aws:bedrock-agentcore:<region>:<account-id>:token-vault/default",
        "arn:aws:bedrock-agentcore:<region>:<account-id>:token-vault/default/paymentcredentialprovider/*"
      ]
    },
    {
      "Sid": "PaymentTokenAccess",
      "Effect": "Allow",
      "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
      "Resource": ["<credential-provider-arn>"]
    },
    {
      "Sid": "SecretsManagerAccess",
      "Effect": "Allow",
      "Action": ["secretsmanager:GetSecretValue"],
      "Resource": ["<client-secret-arn>"],
      "Condition": { "StringEquals": { "aws:ResourceAccount": "<account-id>" } }
    }
  ]
}
```

Create the role and add the policy:

```bash
aws iam create-role \
  --role-name AnyCompanyPaymentsServiceRole \
  --assume-role-policy-document file://trust-policy.json

aws iam put-role-policy \
  --role-name AnyCompanyPaymentsServiceRole \
  --policy-name AgentCorePaymentsPayPal \
  --policy-document file://permissions-policy.json
```

The first command prints the new role. The second prints nothing when it succeeds.

When you create the payment manager yourself, as in this guide, AWS doesn't add these permissions
to the role for you. If the role lacks the workload identity statements or the Secrets Manager
statement, `InitiatePaymentIntent` fails later with a `ValidationException` that names
`GetResourcePaymentToken`.

#### 3. Payment manager

```bash
aws bedrock-agentcore-control create-payment-manager \
  --name AnyCompanyPayPalManager \
  --authorizer-type AWS_IAM \
  --role-arn arn:aws:iam::<account-id>:role/AnyCompanyPaymentsServiceRole \
  --region <region>
```

A new IAM role can take about 2 minutes to work. If the command fails with a
`ValidationException` or an `AccessDeniedException` about the role, wait 10 seconds and run it
again. If it still fails after 2 minutes, compare the role's trust policy with the one above.

Note the `paymentManagerId` and the `paymentManagerArn` in the output. Then run this command until
it prints `READY`:

```bash
aws bedrock-agentcore-control get-payment-manager \
  --payment-manager-id <payment-manager-id> \
  --query status --output text --region <region>
```

Use a payment manager that you create for PayPal, as here. If you add the PayPal connector to a
payment manager that another connector type's quick-create setup made, `InitiatePaymentIntent`
fails with an `InternalServerException`.

#### 4. PayPal payment connector

```bash
aws bedrock-agentcore-control create-payment-connector \
  --payment-manager-id <payment-manager-id> \
  --name AnyCompanyPayPalConnector \
  --type PayPal \
  --credential-provider-configurations '[{"payPal": {"credentialProviderArn": "<credential-provider-arn>"}}]' \
  --region <region>
```

Note the `paymentConnectorId` in the output. Then run this command until it prints `READY`:

```bash
aws bedrock-agentcore-control get-payment-connector \
  --payment-manager-id <payment-manager-id> \
  --payment-connector-id <payment-connector-id> \
  --query status --output text --region <region>
```

If the payment manager or the connector shows a status that ends in `_FAILED`, or isn't `READY`
10 minutes after you created it, stop. Run [Clean up with the AWS CLI](#clean-up-with-the-aws-cli),
then start this section again.

You now have the three values that the template needs. Use them in
[Run the starter template](#run-the-starter-template):

```text
AGENTCORE_PAYMENT_MANAGER_ARN=<payment-manager-arn>
PAYPAL_PAYMENT_CONNECTOR_ID=<payment-connector-id>
PAYPAL_CLIENT_ID=<paypal-client-id>
```

### Clean up with the AWS CLI

Delete what you created, in reverse order. Check each name, ID, and ARN before you run a command,
because the deletions can't be undone.

1. Stop the backend and the Vite server: press Ctrl+C in each terminal.
2. Delete the connector. Then run the second command until it reports a
   `ResourceNotFoundException`:

   ```bash
   aws bedrock-agentcore-control delete-payment-connector \
     --payment-manager-id <payment-manager-id> \
     --payment-connector-id <payment-connector-id> \
     --region <region>

   aws bedrock-agentcore-control get-payment-connector \
     --payment-manager-id <payment-manager-id> \
     --payment-connector-id <payment-connector-id> \
     --query status --output text --region <region>
   ```

3. Delete the payment manager. Then run the second command until it reports a
   `ResourceNotFoundException`:

   ```bash
   aws bedrock-agentcore-control delete-payment-manager \
     --payment-manager-id <payment-manager-id> \
     --region <region>

   aws bedrock-agentcore-control get-payment-manager \
     --payment-manager-id <payment-manager-id> \
     --query status --output text --region <region>
   ```

4. Delete the service role's policy, then the role:

   ```bash
   aws iam delete-role-policy \
     --role-name AnyCompanyPaymentsServiceRole \
     --policy-name AgentCorePaymentsPayPal

   aws iam delete-role --role-name AnyCompanyPaymentsServiceRole
   ```

5. Delete the credential provider:

   ```bash
   aws bedrock-agentcore-control delete-payment-credential-provider \
     --name AnyCompanyPayPalSandbox \
     --region <region>
   ```

   AgentCore deletes the PayPal secret in Secrets Manager together with the credential provider.

You can then delete the `~/paypal-setup` folder.

## How the PayPal adapter works

The [PayPal adapter](../../01-front-end-checkout-starter-template/src/payments/paypal/index.ts)
declares processor `PAYPAL` and supported payment methods `["PAYPAL"]`. It accepts this bootstrap
and nothing else:

| Field | Where it comes from | Safe in the browser |
| --- | --- | --- |
| `orderId` | AgentCore's `partnerIntentData` from `InitiatePaymentIntent`: the PayPal order that AgentCore created | Yes |
| `clientId` | `PAYPAL_CLIENT_ID`, added by the backend in [`src/server/routes/index.ts`](../../01-front-end-checkout-starter-template/src/server/routes/index.ts) | Yes, it's public |
| `environment` | `sandbox`, added by the backend, because AgentCore uses the PayPal sandbox | Yes |

If AgentCore returns a field with the same name, AgentCore's value wins. The adapter rejects every
other field, including `clientToken`, so a token made with the PayPal secret can't reach the page.
The backend refuses to start if `PAYPAL_CLIENT_ID` isn't 20 to 128 letters, digits, hyphens, or
underscores.

The adapter makes these calls to PayPal's JavaScript SDK v6:

```ts
const sdk = await loadCoreSdkScript({ environment: "sandbox" });
const instance = await sdk.createInstance({
  clientId, // PAYPAL_CLIENT_ID
  components: ["paypal-payments"],
  pageType: "checkout",
});
const session = instance.createPayPalOneTimePaymentSession({ onApprove, onCancel, onError });
// From the buyer's click on "Continue with PayPal":
await session.start({ presentationMode: "popup" }, Promise.resolve({ orderId }));
```

### What the buyer sees

1. The cart, with **Continue to checkout**.
2. The AgentCore widget, where the buyer approves the merchant, the cart, and the amount.
3. "Complete your payment below." and a **Continue with PayPal** button.
4. PayPal's window, where the buyer signs in with a sandbox Personal account, chooses how to pay,
   and approves. PayPal offers the buyer's balance, bank, and cards, and Pay Later when the buyer
   is eligible.
5. PayPal's window closes. The page shows "Confirming your payment…", then
   `Payment status: CAPTURED`.

The checkout page stays open behind PayPal's window. With a card, the buyer types the card into a
form inside the page. With PayPal, the buyer pays in PayPal's own window, so the page learns only
how that window ended, through the adapter's events:

| Event | Cause | What the page does next | What the buyer sees |
| --- | --- | --- | --- |
| `READY` | The adapter added its button | Waits for the buyer | **Continue with PayPal** |
| `PROCESSOR_FLOW_RETURNED` | The buyer approved in PayPal's window | Asks the backend to complete the payment. The backend calls `AuthorizePaymentIntent` | "Confirming your payment…", then `Payment status: CAPTURED` |
| `BUYER_CANCELED` | The buyer closed PayPal's window without approving | Ends the payment run | `Checkout canceled.`, with **Try again** and **Start over** |
| `ERROR` | PayPal's SDK didn't load or start (`SDK_LOAD_FAILED`, `MOUNT_FAILED`), or PayPal reported a problem (`PROVIDER_ERROR`) | Ends the payment run | `Something went wrong:` and the code, with **Try again** and **Start over** |

Only the status from `AuthorizePaymentIntent` counts as the payment's result. The template uses
the INSTANT capture strategy, so a completed payment ends in `CAPTURED`.

## Limits

- PayPal runs in the PayPal sandbox only.
- Orders are in USD only. Buyers can still pay from a balance in another currency, which PayPal
  converts.
- `CancelPaymentIntent` isn't supported for PayPal.
- AgentCore Payments has no refunds. Refund in your PayPal seller account.
- The approval URL expires about 5 minutes after the backend creates it.
- The buyer must finish in PayPal within 15 minutes of approving the purchase.
- PayPal receives the order total, not the line items, so PayPal's window and the seller's
  activity show only the total.
- The template charges at checkout (INSTANT). It has no capture-later flow.
- To offer PayPal next to another PSP, see [Multi PSP](../../03-multi-psp/).
- The template is a local sample for your computer, not for deployment.

## Troubleshooting

The page shows a short code when a step fails, and the backend's terminal shows each request with
its HTTP status.

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Something went wrong: INVALID_BOOTSTRAP` after the buyer approves | `PAYPAL_CLIENT_ID` is empty, or your clone has a template from before the PayPal fix | Set `PAYPAL_CLIENT_ID`, and restart the backend. Its startup lines then show `PayPal client ID: set`. If they have no PayPal client ID line, update your clone |
| The backend stops at startup with `PAYPAL_CLIENT_ID must be a PayPal REST app client ID` | The value isn't a client ID, for example because the secret was pasted | Copy the **Client ID** from **Apps & Credentials → Sandbox** |
| PayPal shows "This PayPal account is associated with the merchant you're trying to pay" | The browser is signed in to PayPal as the sandbox Business account | Use a private window, and sign in as the sandbox Personal account |
| PayPal's window doesn't open | The browser blocked PayPal's pop-up | Allow pop-ups for `https://localhost:5173`, then choose **Try again** |
| `npm install` stops with `Cannot read properties of null (reading 'edgesOut')` | npm 10, which comes with Node.js 22, can't install the template's packages. The template has no lock file | Use npm 11 or later. Tested with Node.js 25.6.1, which comes with npm 11.9.0 |
| The AWS CLI check in [Set up the AWS CLI](#set-up-the-aws-cli) prints nothing | Your AWS CLI doesn't have the PayPal payment connector yet | Update the AWS CLI, then run the check again |
| `AccessDeniedException` from the script or an AWS CLI command | Your credentials lack a permission | Check the permissions in [Prerequisites](#prerequisites) |
| `InitiatePaymentIntent` fails with a `ValidationException` that names `GetResourcePaymentToken` | The service role lacks the workload identity statements or the Secrets Manager statement | Put the full policy from `permissions_policy()` on the role. The IAM policy simulator can report "allowed" even when these statements are missing |
| `InitiatePaymentIntent` fails with an `InternalServerException` (HTTP 500) | The PayPal connector is on a payment manager that another connector type's quick-create setup made | Create a payment manager for PayPal, and a new PayPal connector on it |
| `create` stops with `paypal_state.json exists` | Resources from an earlier `create` may still exist | Run `delete`, then `create` again |

## Tested versions

| Item | Version |
| --- | --- |
| AWS CLI run | 2026-11-17: the AWS CLI setup, run, and cleanup steps in this guide, on the template with its PayPal fix. In the browser, a cancel, then **Try again** and a completed payment (INSTANT, 42.00 USD, `CAPTURED`) |
| Script run | 2026-11-25: the script's `create` and `delete`, with the default names, in us-west-2, on macOS 27.2.1. In the browser, a completed payment with the script's resources (INSTANT, 42.00 USD, `CAPTURED`) |
| AWS Region | us-west-2 |
| Operating system | macOS 26.7 |
| Node.js | 25.6.1, with npm 11.9.0 |
| Python | 3.14.7 |
| Boto3 | 1.44.11, with botocore 1.44.11 |
| AWS CLI v2 | 2.27.34 |
| Buyer Approval SDK | 0.1.0 |
| AgentCore JavaScript client | `@aws-sdk/client-bedrock-agentcore` 3.1166.0 |
| `@paypal/paypal-js` | 11.1.1 |

## Reference

- Starter template: [`../../01-front-end-checkout-starter-template/`](../../01-front-end-checkout-starter-template/)
- Adapter: [`../../01-front-end-checkout-starter-template/src/payments/paypal/index.ts`](../../01-front-end-checkout-starter-template/src/payments/paypal/index.ts)
- The template depends on `@paypal/paypal-js`.
- [Getting started](../../README.md) and the [single-PSP usage guides](../README.md)
- PayPal: [Set up JavaScript SDK v6](https://developer.paypal.com/sdk/js/set-up),
  [JavaScript SDK v6 reference](https://developer.paypal.com/sdk/js/reference), and
  [Sandbox accounts](https://developer.paypal.com/tools/sandbox/accounts/)
- AWS: [Create a payment manager and connector](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-create-manager.html)
  and [IAM roles for AgentCore payments](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html)
