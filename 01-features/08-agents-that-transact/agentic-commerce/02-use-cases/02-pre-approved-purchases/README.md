# Pre-approved purchases

The buyer approves a purchase in advance, up to a maximum amount, saves a payment method and
leaves. The shop watches for the condition and charges the saved payment method when it is met,
without the buyer present. In the AgentCore Payments developer guide this is the pre-approved
purchase mode, which uses the `SETUP` capture strategy.

Keep the provider behind the starter template's payment wrapper, even though only Stripe supports
these use cases.

## The scenario

Two triggers, one authorization model:

- **Buy when the price drops.** The buyer sets a limit, the shop watches the price, and it charges
  the saved card when the price falls to the limit or below.
- **Buy when it's back in stock.** The buyer approves the purchase, the shop watches
  availability, and it charges the saved card when the item returns.

The buyer agrees to terms now, a trigger fires later, and the charge has to stay within what the
buyer approved. AgentCore Payments holds the shop to the maximum: a charge over the remaining
amount returns a `ValidationException`.

## Demos

Only Stripe supports these use cases. A pre-approved purchase uses the `SETUP` capture strategy
with `amountMode` `UPTO`, which AgentCore Payments supports with Stripe connectors only.

| Demo | What it shows |
| --- | --- |
| [Deferred payment](deferred-payment/) | The buyer pre-approves a limit and saves a card, and the shop charges the card when the price drops or the item is back in stock |

The AgentCore Payments documentation classes instant and future capture as human present at
payment, so the [future capture demo](../01-human-present-at-payment/future-capture/) is with those demos.

## How it works in AgentCore Payments

[Save a payment method for later charges](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/payments-agentic-commerce-save-payment-method.html)
in the developer guide has the full flow. The backend creates a `SETUP` payment intent with
`amountMode` `UPTO` and the maximum total, and the buyer approves it in the widget.
`InitiatePaymentIntent` then returns a Stripe-hosted page where the buyer saves a card. Later,
without the buyer present, the backend calls `CapturePaymentIntent` to charge it, once or in parts
up to the maximum.

The signed payment mandate records the merchant, a hash of the cart, the maximum amount and the
approval time. AgentCore Payments sets no time limit: a saved card stays usable until Stripe or the
card issuer declines it. Card network and Stripe rules for charging a saved card still apply, and
the approval widget shows only the maximum amount and the merchant name. The merchant shows its own
terms for later charges on its checkout page.

## What each demo's README must cover

- The payment timing it demonstrates, and why a merchant would pick it.
- What the buyer saw and agreed to, and when.
- The trigger: how the demo simulates a price drop or a restock.
- What the shop does unattended, and what the agent is not allowed to do.
- The authoritative status at each stage, from the backend. The browser isn't involved when the
  shop charges the saved card.
- The failure paths: the buyer didn't approve or save a card in time, the condition never came, or
  the later charge was declined.

## Reference

- Starter template: [`../../01-getting-started/01-front-end-checkout-starter-template/`](../../01-getting-started/01-front-end-checkout-starter-template/)
- Section guidance: [`../README.md`](../README.md)
- Human present at payment: [`../01-human-present-at-payment/`](../01-human-present-at-payment/)
