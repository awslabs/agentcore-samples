# Agentic commerce samples

Samples for merchants whose customers shop through an AI agent. The agent builds the cart, the
buyer approves the purchase in a widget that AgentCore payments hosts, and the merchant's backend
takes the payment through the merchant's own payment service provider (PSP) or wallet provider account:
Amazon Pay, Stripe or PayPal. Funds move from the buyer to the merchant through that provider,
outside AWS.

For the service itself, see
[Accept payments for agentic commerce](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html)
in the AgentCore developer guide.

## What AgentCore payments adds

Your code calls one payment intent API for Amazon Pay, Stripe and PayPal, and each provider reports
the same statuses. Before checkout can start, the buyer approves the merchant, the number of items
and the total in the approval widget. Your provider credentials stay in AgentCore Identity, and
neither your agent nor your code holds them. The permissions keep the agent away from the operations
that move money. In these samples the agent builds the cart, and the merchant backend creates the
payment intent, either when the buyer checks out or when the agent calls a checkout tool. The agent
never calls AgentCore payments itself.

## How a payment works

Every sample follows the same flow:

1. Create a payment manager, then set up a payment auth and connector for your PSP or wallet
   provider account. You do this once per account. See
   [Create a Payment Manager and Connector](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-create-manager.html)
   and
   [Set up a payment auth and connector for your payment service provider](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-setup.html).
2. When checkout starts, the merchant backend creates a payment intent with the connector, the cart
   and a capture strategy. Its status is `CREATED`.
3. The merchant backend gets the buyer's approval in the approval widget.
4. The backend calls `InitiatePaymentIntent`, and the buyer pays in the provider's own form or
   window on your page. The status is `INITIATED`.
5. The backend authorizes, captures or cancels the payment. The status ends in `CAPTURED` or
   `CANCELLED`, or in `FAILED` after a decline.

## Purchase modes and capture strategies

The capture strategy sets when the buyer's funds are collected and whether the buyer must be
present. Each strategy belongs to one of two purchase modes, and the use-case folders are named
after them.

| Capture strategy | Purchase mode | What happens | Samples that use it |
| --- | --- | --- | --- |
| `INSTANT` | Human present at payment | Charges when the buyer pays. `AuthorizePaymentIntent` ends in `CAPTURED` | The starter template and the usage guide for each PSP or wallet provider, multi-PSP checkout, mock e-commerce, mock event booking, mock ticket booking |
| `FUTURE` | Human present at payment | Authorizes when the buyer pays and captures later with `CapturePaymentIntent`. `AuthorizePaymentIntent` ends in `AUTHORIZED`, then `CapturePaymentIntent` ends in `CAPTURED` | Future capture |
| `SETUP` | Pre-approved purchase | The buyer approves a maximum amount and saves a payment method, and the merchant charges it later without the buyer present. Stripe only | Deferred payment |

## Contents

```
agentic-commerce/
├── 01-getting-started/
│   ├── 01-front-end-checkout-starter-template/   checkout page, payment wrapper and backend routes
│   ├── 02-single-psp-usage-guides/               one guide each for Stripe, PayPal and Amazon Pay
│   └── 03-multi-psp/                             a chat agent whose checkout offers all three
└── 02-use-cases/
    ├── 01-human-present-at-payment/              mock e-commerce, event booking, ticket booking, future capture
    ├── 02-pre-approved-purchases/                deferred payment
    ├── 03-controlled-commerce/                   AgentCore Gateway and Policy in front of the cart tools
    └── 04-purchase-audit-trail/                  one controlled commerce purchase, approved, paid and audited in CloudWatch
```

The human present at payment and pre-approved purchase demos are built on the starter template and
keep the provider behind its payment wrapper. The three mock storefronts run on any of the three
providers with only their `.env` changed. Future capture and deferred payment run with a Stripe
connector. Controlled commerce shows AgentCore Gateway and Policy allowing or denying each of an
agent's cart tool calls, and stops once the tool has created the payment intent. The purchase audit trail
continues one of those purchases through buyer approval and payment, and follows it in CloudWatch.

## Where to start

Start with the [starter template](01-getting-started/01-front-end-checkout-starter-template/), then
follow the [usage guide](01-getting-started/02-single-psp-usage-guides/) for your PSP or wallet provider. It
creates the payment resources with a Boto3 script and runs the starter against your provider's
sandbox. To offer more than one provider at checkout, continue with
[multi-PSP checkout](01-getting-started/03-multi-psp/). Then pick a use case from
[`02-use-cases/`](02-use-cases/).

## Prerequisites

- An AWS account in a Region where payment service provider connectors are available: US East
  (N. Virginia), US East (Ohio), US West (Oregon), Europe (Ireland) or Europe (Paris). Payment
  intents support `USD` and `EUR`
  ([Regions and currencies](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html#payments-agentic-commerce-regions)).
- A sandbox account with your PSP or wallet provider.
- Node.js 22 or later.
- Python 3.10 or later and Boto3 1.44.15 or later, for the setup scripts.

Each sample's README lists anything else it needs, such as Amazon Bedrock model access for the
samples with an agent.

## Security

Security and compliance are a shared responsibility between AWS and you. AWS is responsible for
security of the cloud: the infrastructure that runs AWS services. You are responsible for security
in the cloud, which includes how you configure, deploy and run these samples and the data they
handle. For details, see the
[AWS Shared Responsibility Model](https://aws.amazon.com/compliance/shared-responsibility-model/).

The samples run against PSP or wallet provider sandbox accounts. Buyer approval fixes the terms of a
purchase, but it doesn't authenticate the buyer
([What buyer approval covers](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-buyer-approval.html#payments-buyer-approval-trust)).
Before you build on a sample in production, review it against your own requirements, including
authentication, authorization, logging, and how you handle payment data.

## Resources

- [Accept payments for agentic commerce](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html)
- [Get buyer approval for a payment intent](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-buyer-approval.html)
- [Save a payment method for later charges](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-save-payment-method.html)
- [Test a payment service provider integration in sandbox mode](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-test-sandbox.html)
- [Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
- [Set up Amazon Pay](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-amazon-pay.html),
  [Set up Stripe](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-stripe.html) and
  [Set up PayPal](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-paypal.html)
