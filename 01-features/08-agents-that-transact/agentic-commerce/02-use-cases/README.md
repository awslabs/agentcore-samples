# Use Cases

End-to-end scenarios built on the getting-started material. Each one is a demo a reader can run,
not a reference integration.

**PSP and wallet agnostic.** A use case demonstrates an AgentCore Payments capability, not a
particular PSP or wallet. Keep the provider behind the starter template's payment wrapper and
don't name a PSP or wallet in the narrative. Provider-specific setup belongs in
[`../01-getting-started/02-single-psp-usage-guides/`](../01-getting-started/02-single-psp-usage-guides/).

## Contents

| Folder | What it demonstrates |
| --- | --- |
| [`01-human-present-at-payment/`](01-human-present-at-payment/) | Human present at payment: mock storefronts where the buyer approves each purchase |
| [`02-pre-approved-purchases/`](02-pre-approved-purchases/) | Pre-approved purchases: the buyer approves up front and saves a payment method, then the merchant charges it when a condition is met |
| [`03-controlled-commerce/`](03-controlled-commerce/) | Gateway, policy, and payments at the edge, to dial up the checkout experience |
| [`04-purchase-audit-trail/`](04-purchase-audit-trail/) | Audit one agent purchase from the tool call to `CAPTURED`: Policy decisions, buyer approval and payment, in CloudWatch |

## Purchase modes

The two purchase modes come from the AgentCore Payments developer guide and describe how much
the buyer delegates. Each
[capture strategy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce.html#payments-agentic-commerce-capture-strategies)
belongs to one mode.

| | Human present at payment | Pre-approved purchases |
| --- | --- | --- |
| Who approves | The buyer, in the moment, for this purchase | The buyer, in advance, up to a maximum amount |
| Buyer present at payment | Yes | No. The buyer is present to approve and save a payment method, not when the merchant charges it |
| Capture strategy | `INSTANT` (charge now) or `FUTURE` (authorize now, capture later) | `SETUP` (save a payment method, charge it later), Stripe only |
| Mechanism | Buyer approval, then the buyer pays in the provider's form | Buyer approval and a saved payment method, then the merchant backend charges it on a trigger |
| Example | The buyer is checking out a cart now | Buy it when the price drops, or when it's back in stock |

In both modes the agent never moves money. The merchant backend gets the buyer's approval,
starts checkout and charges, as
[Agentic commerce payment permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-iam-roles.html#payments-iam-checkout)
recommends.

## Writing a use case here

1. Reuse [`../01-getting-started/01-front-end-checkout-starter-template/`](../01-getting-started/01-front-end-checkout-starter-template/).
   Don't fork the checkout page or the wrapper core.
2. Set up the payment manager and connector in the console, or with the AWS CLI or an AWS SDK,
   and call AgentCore Payments from your backend with the AWS SDK. The browser makes no
   AgentCore Payments calls of its own: the Buyer Approval SDK's widget handles the buyer's
   approval.
3. State the capability the demo exists to show, in one sentence, at the top of its README.
4. Mock the merchant, not the payment. A mock storefront is fine; the payment path should be the
   real AgentCore flow against a PSP or wallet test account.
5. The browser never decides that a payment succeeded. Authoritative status comes from the
   backend's `AuthorizePaymentIntent`, `CapturePaymentIntent` or `GetPaymentIntent`.
6. Never commit credentials, `.env`, certificate keys, or real connector or resource ids.
