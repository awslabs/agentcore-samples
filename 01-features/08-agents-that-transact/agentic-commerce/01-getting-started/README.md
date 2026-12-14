# Getting Started Tutorials

How a merchant takes payment from an AI agent's checkout with AgentCore Payments: approve the
purchase with the buyer, then charge through a payment service provider (PSP).

Everything here builds on one shared front end, the **front end checkout starter template**. Read
it first, then the usage guide for your provider.

## Contents

| Folder | What it covers |
| --- | --- |
| [`01-front-end-checkout-starter-template/`](01-front-end-checkout-starter-template/) | The checkout page, the merchant backend, and the provider-neutral payment wrapper |
| [`02-single-psp-usage-guides/`](02-single-psp-usage-guides/) | One PSP per merchant: a folder per provider, each on the starter template's wrapper |
| [`03-multi-psp/`](03-multi-psp/) | Several PSPs, routed by the buyer's chosen payment method |

## Which interfaces to use

Don't call the AgentCore Payments endpoints directly and don't sign requests yourself.

- **Control plane**: create the payment manager and one payment connector per PSP account in the
  console, or with the AWS CLI or an AWS SDK. You do this once per environment; each usage guide
  does it with a Boto3 script. The resulting ids belong in backend configuration, never in the
  browser.
- **Data plane**, called only from your backend with the AWS SDK for JavaScript v3
  (`@aws-sdk/client-bedrock-agentcore`): `CreatePaymentIntent`, `CreateBuyerApprovalUrl`,
  `InitiatePaymentIntent`, `AuthorizePaymentIntent`, and `GetPaymentIntent`. The client resolves
  the endpoint from the payment manager ARN's Region, so there are no AgentCore URLs to configure,
  and it reads credentials from the standard AWS credential chain.

The page itself uses one more package, the **Buyer Approval SDK**. Its single function,
`captureBuyerApproval({ container, buyerApprovalUrl, signal })`, mounts the AgentCore-hosted
widget and resolves with `CONFIRMED`, `REJECTED`, or `EXPIRED`.

Both come from npm. The starter template's `package.json` lists them at exact versions, and its
`npm install` installs them. A working call site is in
[`01-front-end-checkout-starter-template/README.md`](01-front-end-checkout-starter-template/README.md).

## Single PSP or multiple

AgentCore needs the payment connector when the PaymentIntent is created, which happens before
buyer approval. So the merchant picks the PSP up front, and there are two ways to do that:

| | Single PSP (`02-`) | Multi PSP (`03-`) |
| --- | --- | --- |
| When | The merchant uses one PSP, or always knows which PSP will serve the payment | The merchant picks the PSP from the payment method the buyer chose |
| Flow | Confirm cart → `CreatePaymentIntent` → buyer approval → PSP widget | Confirm cart → choose payment method → `CreatePaymentIntent` with that method's connector → buyer approval → PSP widget |
| Configuration | One connector id | Two or more connector ids |

Start with single PSP. The usage guides cover Amazon Pay, PayPal and Stripe, each on its own.

## The rule that shapes every tutorial

The browser never decides that a payment succeeded. The Buyer Approval SDK returning `CONFIRMED`
means AgentCore recorded the buyer's approval, not that money moved. A payment adapter reports
only that the provider's flow returned control. Authoritative status comes from the merchant
backend calling `AuthorizePaymentIntent` (or `GetPaymentIntent`).

Keep AWS credentials and every resource id in the backend. The browser never supplies the amount
or the connector.

## Prerequisites

- Node.js 20.19 or later.
- An AWS account, and one of the Regions with payment connectors: US East (N. Virginia), US East
  (Ohio), US West (Oregon), Europe (Ireland) or Europe (Paris). See
  [Regions and currencies](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html#payments-agentic-commerce-regions).
- AWS credentials for the backend allowed to call `bedrock-agentcore:CreatePaymentIntent`,
  `CreateBuyerApprovalUrl`, `InitiatePaymentIntent`, `AuthorizePaymentIntent`, and
  `GetPaymentIntent` on `arn:aws:bedrock-agentcore:<region>:<account>:payment-manager/*`.
- A test-mode account with the PSP you are integrating.
- [mkcert](https://github.com/FiloSottile/mkcert), or another way to serve `https://localhost`.

## Writing a tutorial in this section

1. Build on `01-front-end-checkout-starter-template/`. Don't fork the checkout page or the wrapper
   core; a provider guide adds an adapter and its configuration.
2. Each provider gets its own folder under `02-single-psp-usage-guides/`, named for the provider.
3. Every README states what the reader will have working at the end, the prerequisites specific to
   that provider, and the test credentials or sandbox setup needed.
4. Never commit credentials, `.env`, certificate keys, or real connector ids.
5. Sanitize what you log. No approval URLs, PaymentIntent ids, bootstrap values, or raw provider
   errors in telemetry.
