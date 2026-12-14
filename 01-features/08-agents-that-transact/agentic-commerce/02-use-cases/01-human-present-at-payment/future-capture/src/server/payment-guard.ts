/**
 * Ties the starter template's checkout to the order.
 *
 * The starter's checkout makes its AgentCore calls through a client it is given. The demo gives
 * it this wrapper around the real client, so each call that can lead to a payment is checked
 * against the order, and the status AgentCore reports decides whether the shop keeps the payment:
 *
 *   CreatePaymentIntent     only for the order waiting for payment; records the payment intent
 *                           and the user ID the starter made for it, which the shop needs to
 *                           capture or release the payment later
 *   CreateBuyerApprovalUrl  only while that order is still waiting for payment
 *   InitiatePaymentIntent   the same check
 *   AuthorizePaymentIntent  when it reports the payment AUTHORIZED, the guard confirms it with
 *                           GetPaymentIntent before the order counts as paid, because a merchant
 *                           checks the stored status before acting on it. Then the order keeps
 *                           the payment, or releases it (see paymentHeld in orders.ts)
 *   GetPaymentIntent        the same, for the starter's recovery read after a lost response
 *
 * A refusal is thrown as a response, `{ status: 409, json: { error } }`, which the starter's router
 * returns as it is. If the starter stopped doing that it would answer 500 instead, and the call
 * would still be refused.
 */
import type { AgentCoreClient } from "./starter.js";
import type { CheckoutOrder } from "./checkout-order.js";
import type { CheckoutBlock, OrderDesk } from "./orders.js";

export class CheckoutRefused extends Error {
  readonly status = 409;
  readonly json: { error: CheckoutBlock };

  constructor(block: CheckoutBlock) {
    super(block);
    this.name = "CheckoutRefused";
    this.json = { error: block };
  }
}

export function guardOrders(inner: AgentCoreClient, desk: OrderDesk, checkouts: CheckoutOrder): AgentCoreClient {
  /** Refuse unless this intent's order is still waiting for payment. */
  function allow(paymentIntentId: string): void {
    const block = desk.blockForIntent(paymentIntentId);
    if (block) throw new CheckoutRefused(block);
  }

  return {
    async createPaymentIntent(input) {
      const order = checkouts.order();
      const block = desk.blockFor(order);
      if (block || !order) throw new CheckoutRefused(block ?? "NO_ORDER");
      const intent = await inner.createPaymentIntent(input);
      desk.attachIntent(order, { userId: input.userId, paymentIntentId: intent.paymentIntentId });
      return intent;
    },

    async createBuyerApprovalUrl(input) {
      allow(input.paymentIntentId);
      return inner.createBuyerApprovalUrl(input);
    },

    async initiatePaymentIntent(input) {
      allow(input.paymentIntentId);
      return inner.initiatePaymentIntent(input);
    },

    async authorizePaymentIntent(input) {
      const intent = await inner.authorizePaymentIntent(input);
      if (intent.status !== "AUTHORIZED") return intent;
      // Keep the payment only on the stored status. If this read fails, the starter's route answers
      // with an error and its checkout page falls back to GET /api/payments/status, which reads the
      // intent again through getPaymentIntent below.
      const target = { userId: input.userId, paymentIntentId: input.paymentIntentId };
      const stored = await inner.getPaymentIntent({ paymentManagerArn: input.paymentManagerArn, ...target });
      if (stored.status !== "AUTHORIZED") {
        console.warn(
          `Payment intent ${input.paymentIntentId}: AuthorizePaymentIntent reported AUTHORIZED but GetPaymentIntent ` +
            `reports ${stored.status}, so the order isn't paid. Check the payment in your payment provider's dashboard.`,
        );
        return { ...intent, status: stored.status };
      }
      // The page shows the status the order used, so the two can't disagree.
      return { ...intent, status: await desk.paymentHeld(target) };
    },

    async getPaymentIntent(input) {
      const intent = await inner.getPaymentIntent(input);
      if (intent.status !== "AUTHORIZED") return intent;
      return { ...intent, status: await desk.paymentHeld({ userId: input.userId, paymentIntentId: input.paymentIntentId }) };
    },
  };
}
