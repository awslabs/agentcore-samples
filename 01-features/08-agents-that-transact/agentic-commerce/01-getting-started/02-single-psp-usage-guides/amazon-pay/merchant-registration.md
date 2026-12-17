# Register an Amazon Pay merchant account for AgentCore Payments

AgentCore Payments works with your own Amazon Pay merchant account. This page shows what basic
registration asks for, and the three things the [Amazon Pay usage guide](README.md) needs from it:

- your **Merchant ID**
- your **Store ID**
- an **MWS Auth Token** from authorizing AgentCore Payments as a developer for your account

Seller Central uses other names for some of these values:

| In this guide | In Seller Central and Amazon Pay's docs | In the AgentCore credential provider | Looks like |
| --- | --- | --- | --- |
| Merchant ID | **Merchant ID**, or **Seller ID** on the MWS authorization page | `merchantId` | `A1B2C3D4E5F6G7` |
| Store ID | **Client ID / Store ID** | `storeId` | `amzn1.application-oa2-client.…` |
| MWS auth token | **MWS Auth Token**, or **MWS Authorization Token** | `authorizationToken` | `amzn.mws.…` |

You don't create or share Amazon Pay keys. AgentCore signs Amazon Pay requests with its own key.

## Why a Sandbox-only developer account doesn't work

Amazon Pay also offers a developer account that can only use Sandbox, so that you can start
integrating before you register a business. A Solution Provider can't use a Sandbox-only account,
and AgentCore connects to your account as a Solution Provider, through an MWS authorization.
**MWS Authorizations** is only in a merchant account's **Production** view, which a Sandbox-only
account doesn't have. Register a
merchant account as below. After basic registration, every test in the
[Amazon Pay usage guide](README.md) still runs in Sandbox, and no live payments are needed.

## If you already have an Amazon Pay merchant account

You don't need to register again. AgentCore accepts merchant accounts in the United States (USD)
and in EU countries (EUR); it doesn't accept UK (GBP) or Japan (JPY) accounts yet.

In Seller Central ([US](https://sellercentral.amazon.com/),
[EU](https://sellercentral-europe.amazon.com/)), in **Production** view, open the menu (**☰**) and
choose **Integration** → **Integration Central**:

1. Note your **Merchant ID**.
2. Choose a store for the agent checkout. Under **Manage client ID/store ID(s)**:
   - **To use an existing store,** choose **View client ID/store ID(s)**, select the store under
     **App or store name**, and note its **Client ID / Store ID**.
   - **To create a store** with its own name and URLs, choose **Create new client ID/store ID**,
     enter the details in [Connect your store](#4-connect-your-store), save, and note the new
     store's **Client ID / Store ID**.
3. Authorize AgentCore Payments, as in [Authorize AgentCore Payments](#6-authorize-agentcore-payments).

Authorizing AgentCore Payments adds one more developer to the account: your existing keys,
integrations, stores, and other authorized developers keep working. An MWS auth token that you
issued to another developer doesn't work with AgentCore, so authorize AgentCore's developer ID and
use that token.

## Before you start

- An email address that no other Amazon account uses.
- A phone number you can receive an SMS or a call on.
- Your business details: its location, type, and the name it's registered under with the
  government. An EU or UK business also needs its VAT or company registration number.
- The details of the person who represents the business: name as it appears on their identity
  document, date of birth, and residential address. For an EU or UK business, also the identity
  document's details, such as a passport number.
- Your store's website URL, privacy policy URL, and a customer support email address.

## 1. Start the registration

1. Open Amazon Pay business registration for the country where your business is established:

   | Business established in | Registration | Amazon Pay region |
   | --- | --- | --- |
   | United States | [Open Amazon Pay business registration (US)](https://pay.amazon.com/signup) | NA |
   | Germany | [Open Amazon Pay business registration (Germany)](https://pay.amazon.de/signup) | EU |
   | France | [Open Amazon Pay business registration (France)](https://pay.amazon.fr/signup) | EU |
   | Italy | [Open Amazon Pay business registration (Italy)](https://pay.amazon.it/signup) | EU |
   | Spain | [Open Amazon Pay business registration (Spain)](https://pay.amazon.es/signup) | EU |
   | Another EU country | [Open Amazon Pay business registration (EU)](https://pay.amazon.eu/signup), and choose your country on the page | EU |
   | United Kingdom | [Open Amazon Pay business registration (UK)](https://pay.amazon.co.uk/signup) | EU |

   The country pages are in the country's language. AgentCore doesn't accept GBP yet, so a UK
   merchant can't take payments through AgentCore. See [Limits](README.md#limits).
2. Under **Business place of establishment**, choose the country where your business is
   established. You can't change it later. It also sets your ledger currency, for example USD for
   the United States or EUR for an EU country.
3. Check the requirements on the page, and choose **Continue**.
4. Create your login with your name, the email address, and a password. Enter the code that Amazon
   sends to the email address, and set up two-step verification.

## 2. About business

| Field | What to enter |
| --- | --- |
| Business location | The country you chose in step 1 |
| Business type | The type that matches your business, for example **Privately-owned business** |
| Business name | The name your business is registered under with the government |
| VAT or company registration number | EU and UK only |

Confirm that the location and type are correct, because you can't change them later, and choose
**Agree and continue**.

## 3. Business representatives

The point of contact is the person who represents your business to Amazon Pay.

| Field | United States (NA) | EU and UK |
| --- | --- | --- |
| Name, as it appears on their identity document | Yes | Yes |
| Date of birth | Yes | Yes |
| Residential address | Yes | Yes |
| Phone number, verified by SMS or call | Yes | Yes |
| Identity document details, such as a passport number | No | Yes |

Amazon Pay checks the fields as you enter them. It verifies the identity later; see
[After registration](#after-registration).

## 4. Connect your store

Keep **Enter details now** selected and enter:

| Field | What to enter |
| --- | --- |
| Store/Application name | The name buyers see on Amazon Pay's checkout page |
| Description | A short description of the store |
| Website URL | Your store's website |
| Privacy policy URL | Your store's privacy policy |
| Allowed return URL | Your store's website. Sandbox checkout on your computer works even if Amazon Pay declines a local address here |
| Customer support email | Required. A support phone number is optional |
| Logo | Optional |

Choose **Save and continue**. Amazon Pay creates the store's **Store ID** from these details. You
can also choose **Enter details later** and add a store afterwards in Seller Central: open the menu
(**☰**), choose **Integration** → **Integration Central**, and under **Manage client ID/store
ID(s)** choose **Create new client ID/store ID**. AgentCore needs a store either way.

When basic registration is complete, choose **Go to Integration Central**.

## 5. Note your Merchant ID and Store ID

In Seller Central ([US](https://sellercentral.amazon.com/),
[EU](https://sellercentral-europe.amazon.com/)), make sure **Production** view is selected. Open
the menu (**☰**), then choose **Integration** → **Integration Central**.

1. Note your **Merchant ID**.
2. Under **Manage client ID/store ID(s)**, choose **View client ID/store ID(s)**. Select your store
   under **App or store name**, and note its **Client ID / Store ID**. It starts with
   `amzn1.application-oa2-client.`.

The page also shows a **Client secret**. AgentCore doesn't use it. Don't copy or share it.

## 6. Authorize AgentCore Payments

Do this in **Production** view. The **MWS Authorizations** section isn't in Sandbox view, even
though you test in Sandbox.

1. In **Integration Central**, go to **MWS Authorizations** and choose **Authorize new developer**.
2. Enter:

   | Field | Value |
   | --- | --- |
   | Developer name | `AgentCore Payments` |
   | Developer ID | `1000000003070` for a US (NA) merchant, `1000000003071` for an EU merchant |

3. Choose **Next**, and accept the terms.
4. Copy the **MWS Auth Token** (`amzn.mws.…`), and check that the **Seller ID** on the page is your
   Merchant ID.

Amazon Pay's [Create mwsAuthToken in Seller Central](https://developer.amazon.com/docs/amazon-pay-registration/create-mwsauthtoken.html)
shows each of these screens.

The MWS auth token is a credential. It goes only into the AgentCore credential provider. Keep it
out of chat, email, screenshots, source control, and your shell history.

## After registration

After basic registration, Amazon Pay verifies your business and the business representative. It
sends requests to the account's email address, and shows them in Seller Central in **Production**
view. Each request says what to provide and where to upload it in Seller Central, for example:

- identity documents for the business representative
- business registration documents
- tax information, such as the tax interview for a US business
- a bank account for disbursements

What Amazon Pay asks for depends on the country and the business type. Follow each request until
Seller Central shows the account as verified.

You need verification before you accept live payments. It doesn't block Amazon Pay Sandbox, so you
can follow the [Amazon Pay usage guide](README.md) while verification is in progress. The store you
created works in Sandbox and Live.

## References

- Amazon Pay: [Get set up for integration](https://developer.amazon.com/docs/amazon-pay-checkout/get-set-up-for-integration.html),
  [Create mwsAuthToken in Seller Central](https://developer.amazon.com/docs/amazon-pay-registration/create-mwsauthtoken.html),
  and [Creating Sandbox test buyer accounts](https://developer.amazon.com/docs/amazon-pay-checkout/amazon-pay-sandbox-accounts.html)

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Registration refuses the email address | Use an email address that no other Amazon account uses |
| **MWS Authorizations** is missing | Switch Seller Central to **Production** view. If there's no Production view, the account is a Sandbox-only developer account: register a merchant account instead |
| No store under **View client ID/store ID(s)** | You chose **Enter details later**. Choose **Create new client ID/store ID**, add the store, then note its Store ID |
| Seller Central asks for documents or tax details | This is verification, which you need for live payments only. Follow the request in Seller Central; you can keep testing in Sandbox meanwhile |
| AgentCore rejects the MWS auth token when you create the connector | Check that the token, the Merchant ID, and the developer ID for your region come from the same authorization |
