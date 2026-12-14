# Human present at payment

The buyer is present and approves each purchase as it happens. Four demos, each driving the same
AgentCore buyer approval flow through a different kind of transaction.

In the AgentCore Payments developer guide this is the human present at payment purchase mode. The
three mock storefronts use the `INSTANT` capture strategy and charge when the buyer pays. Future
capture uses `FUTURE`: it authorizes when the buyer pays and captures when the item is back in
stock.

PSP and wallet agnostic: keep the provider behind the starter template's payment wrapper.

## Demos

| Demo | What it shows |
| --- | --- |
| [Mock e-commerce](mock-e-commerce/) | A cart checkout: the simplest path from cart to approved, paid, and confirmed |
| [Mock ticket booking](mock-ticket-booking/) | A held inventory item approved by the buyer before the hold expires |
| [Mock event booking](mock-event-booking/) | A booking with a seat or slot selection ahead of approval |
| [Future capture](future-capture/) | A purchase the buyer approves and pays for at checkout, captured later when the item is back in stock. Runs on Stripe |

## What they all share

An agent assembles the purchase, the merchant backend creates the payment intent from a
server-owned cart, the buyer approves in the AgentCore widget, the buyer pays in the provider's
form, and the backend reports the status AgentCore returns. When the buyer approves, AgentCore
records a signed payment mandate for that version of the payment intent.

`CONFIRMED` from the Buyer Approval SDK records the buyer's approval. It does not mean money
moved. Only the status AgentCore returns counts: `CAPTURED` from `AuthorizePaymentIntent`, or for
future capture `AUTHORIZED` and then `CAPTURED` from `CapturePaymentIntent`. The demos that fulfill
an order check it with `GetPaymentIntent` first.

## What each demo's README must cover

- The one capability the demo exists to show.
- What the agent does versus what the buyer does, and where the approval sits in that sequence.
- How to run it: setup, environment, and what the reader should see on screen.
- The decline and cancellation paths, not just the happy path.
- For the two booking demos, what happens when the buyer takes too long: how the demo treats an
  expired hold alongside an `EXPIRED` approval.

## Reference

- Starter template: [`../../01-getting-started/01-front-end-checkout-starter-template/`](../../01-getting-started/01-front-end-checkout-starter-template/)
- Section guidance: [`../README.md`](../README.md)
