# Single PSP — Usage Guides

One guide per payment service provider, each showing the same checkout running on that provider.
The merchant uses a single PSP, so the backend has one connector id and the buyer goes straight
from the cart to approval without a payment-method prompt.

## Providers

| Provider | Folder | Payment method |
| --- | --- | --- |
| Stripe | [`stripe/`](stripe/) | `CARD` |
| PayPal | [`paypal/`](paypal/) | `PAYPAL` |
| Amazon Pay | [`amazon-pay/`](amazon-pay/) | `AMAZON_PAY` |

Each guide creates the provider's credential provider, payment manager and payment connector with
a Boto3 script in its folder, then runs the starter template against the provider's test or
sandbox account.

## What every guide shares

All three run the front end from
[`../01-front-end-checkout-starter-template/`](../01-front-end-checkout-starter-template/). The
wrapper in `src/payments/core/` owns the behavior that isn't provider-specific: choosing the
adapter, checking the payment method, lifecycle events, abort handling, and disposal. A provider
guide therefore covers only what is genuinely different.

Wiring a new provider in takes four edits:

1. Its payment method and processor in the `PaymentMethod` and `Processor` types in
   `src/payments/core/types.ts`.
2. An adapter at `src/payments/<provider>/index.ts`.
3. One line in `src/payments/enabled-adapters.ts`.
4. A connector mapping in `src/server/config/index.ts`, plus that provider's variables in `.env`.

## What a provider guide must cover

- **Connector setup.** Creating the payment connector for this PSP in the console, or with the AWS
  CLI or an AWS SDK, and
  which credential the PSP side needs (for Stripe, a restricted key in your AgentCore credential
  provider).
- **Environment.** The variables the provider adds, for example `STRIPE_PAYMENT_CONNECTOR_ID` and
  `STRIPE_PUBLISHABLE_KEY`, and which values are browser-safe.
- **The bootstrap contract.** Exactly the fields the adapter accepts from
  `partnerIntentData`, and the fact that it rejects anything else so a server secret put there by
  mistake fails loudly instead of reaching the provider's SDK. The current adapters accept:
  Stripe `publishableKey`, `clientSecret` and optional `returnUrl`; PayPal `clientId`, `orderId`
  and `environment`; Amazon Pay `buttonPayload`, `signature`, `algorithm`, `publicKeyId`,
  `merchantId`, `ledgerCurrency`, `productType`, `region` and `sandbox`, plus optional `placement`
  and `checkoutLanguage`.
- **Mounting the widget.** Which provider element the adapter mounts, and what the buyer sees.
- **Testing.** Test cards or sandbox accounts, including a decline and, for cards, a 3-D Secure
  challenge.
- **Status mapping.** How the provider's outcome relates to the status from
  `AuthorizePaymentIntent`, which is the only authoritative one.

Keep each guide to its provider. Shared behavior belongs in the starter template's README, and
anything about routing between providers belongs in [`../03-multi-psp/`](../03-multi-psp/).
