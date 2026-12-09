/**
 * Enforces the ticket hold on the starter template's AgentCore calls.
 *
 * The starter's checkout makes its AgentCore calls through a client it is given. The demo gives
 * it this wrapper around the real client, so the hold is checked at every call that can lead to
 * money moving, and the status AgentCore reports decides whether the tickets are booked:
 *
 *   CreatePaymentIntent     only for a hold that is still live; records which hold the intent is for
 *   CreateBuyerApprovalUrl  only while that hold is live (HELD, or PAYING after Start over) and
 *                           payments can still start
 *   InitiatePaymentIntent   the same check, and the payment start is recorded before the call,
 *                           because once it returns the buyer can pay in the provider's form.
 *                           The guard waits INITIATE_TIMEOUT_MS for it, then fails the start
 *   AuthorizePaymentIntent  when it reports the payment taken, the guard confirms it with
 *                           GetPaymentIntent before the tickets are booked, because a merchant
 *                           checks the stored status before fulfilling an order
 *   GetPaymentIntent        records the status; CAPTURED books the tickets (as do AUTHORIZED and
 *                           PARTIALLY_CAPTURED, see holds.ts). The starter's recovery read uses it too
 *
 * A refusal is thrown as a response, `{ status: 409, json: { error } }`, which the starter's
 * router returns as it is. If the starter stopped doing that it would answer 500 instead, and
 * the call would still be refused.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import type { AgentCoreClient } from "./starter.js";
import type { CheckoutHold } from "./checkout-hold.js";
import { isPaid, type HoldBlock, type HoldDesk } from "./holds.js";

export class HoldRefused extends Error {
  readonly status = 409;
  readonly json: { error: HoldBlock };

  constructor(block: HoldBlock) {
    super(block);
    this.name = "HoldRefused";
    this.json = { error: block };
  }
}

/**
 * The payment start an initiate request makes. The guard marks the hold PAYING before
 * InitiatePaymentIntent, and the starter can still fail after that call returns, for example
 * with CONNECTOR_MISMATCH. The demo's initiate route runs the starter inside `run`, which undoes
 * the start unless the starter answered 200, so a failed initiate never leaves the seats held.
 * When the starter did answer 200, `run` confirms the start, which stamps it again from then.
 */
export class PaymentStarts {
  private readonly attempt = new AsyncLocalStorage<PaymentStart>();

  /** Run one initiate request, then confirm the payment start it made if `succeeded()`, else undo it. */
  async run(handle: () => Promise<void> | void, succeeded: () => boolean): Promise<void> {
    const attempt: PaymentStart = {};
    try {
      await this.attempt.run(attempt, handle);
    } finally {
      if (succeeded()) attempt.confirm?.();
      else attempt.undo?.();
    }
  }

  /** Called by the guard with how to undo or confirm the payment start this request made. */
  record(start: Required<PaymentStart>): void {
    const attempt = this.attempt.getStore();
    if (attempt) Object.assign(attempt, start);
  }
}

type PaymentStart = { undo?: () => void; confirm?: () => void };

/**
 * How long the guard waits for InitiatePaymentIntent. Each payment window starts when the starter
 * answers, and the session check in app.ts leaves SESSION_SLACK_MINUTES (2) for two payment
 * starts, so each has to answer within a minute. The starter's AWS SDK client has no request
 * timeout and retries failed calls, so the guard stops waiting after 50 seconds instead.
 */
export const INITIATE_TIMEOUT_MS = 50_000;

/** Thrown as the starter's response when InitiatePaymentIntent takes longer than the guard waits. */
export class InitiateTimedOut extends Error {
  readonly status = 504;
  readonly json = { error: "AGENTCORE_TIMEOUT" };

  constructor() {
    super("AGENTCORE_TIMEOUT");
    this.name = "InitiateTimedOut";
  }
}

/**
 * The call's result, or InitiateTimedOut after `ms`. A call that answers later is ignored: the
 * page never received its payment form, and the starter sends the same client token when the
 * buyer tries again.
 */
async function withinTime<T>(call: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timedOut = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new InitiateTimedOut()), ms);
  });
  call.catch(() => {}); // a late failure has no one to report to
  try {
    return await Promise.race([call, timedOut]);
  } finally {
    clearTimeout(timer);
  }
}

export function guardHolds(
  inner: AgentCoreClient,
  desk: HoldDesk,
  checkouts: CheckoutHold,
  starts: PaymentStarts,
  initiateTimeoutMs = INITIATE_TIMEOUT_MS,
): AgentCoreClient {
  /** Refuse unless this intent's hold may go on to approval or payment. */
  function allow(paymentIntentId: string): void {
    const block = desk.blockFor(desk.holdForIntent(paymentIntentId));
    if (block) throw new HoldRefused(block);
  }

  return {
    async createPaymentIntent(input) {
      const hold = checkouts.hold();
      const block = desk.blockFor(hold);
      if (block || !hold) throw new HoldRefused(block ?? "NO_HOLD");
      const intent = await inner.createPaymentIntent(input);
      desk.attachIntent(hold, intent.paymentIntentId);
      return intent;
    },

    async createBuyerApprovalUrl(input) {
      allow(input.paymentIntentId);
      return inner.createBuyerApprovalUrl(input);
    },

    async initiatePaymentIntent(input) {
      allow(input.paymentIntentId);
      const undo = desk.startPayment(input.paymentIntentId);
      starts.record({ undo, confirm: () => desk.confirmPaymentStart(input.paymentIntentId) });
      try {
        return await withinTime(inner.initiatePaymentIntent(input), initiateTimeoutMs);
      } catch (err) {
        // A failed or timed-out start: no payment form opens, so the hold goes back to its own countdown.
        undo();
        throw err;
      }
    },

    async authorizePaymentIntent(input) {
      const intent = await inner.authorizePaymentIntent(input);
      if (!isPaid(intent.status)) {
        desk.recordStatus(input.paymentIntentId, intent.status);
        return intent;
      }
      // Book only on the stored status. If this read fails, the starter's route answers with an
      // error and its checkout page falls back to GET /api/payments/status, which reads the
      // intent again through getPaymentIntent below.
      const stored = await inner.getPaymentIntent({
        paymentManagerArn: input.paymentManagerArn,
        userId: input.userId,
        paymentIntentId: input.paymentIntentId,
      });
      desk.recordStatus(input.paymentIntentId, stored.status);
      if (!isPaid(stored.status)) {
        console.warn(
          `Payment intent ${input.paymentIntentId}: AuthorizePaymentIntent reported ${intent.status} but ` +
            `GetPaymentIntent reports ${stored.status}, so the tickets aren't booked. Check the charge in ` +
            "your payment provider's dashboard, then fulfil the booking or refund it.",
        );
      }
      // The page shows the status the booking used, so the two can't disagree.
      return { ...intent, status: stored.status };
    },

    async getPaymentIntent(input) {
      const intent = await inner.getPaymentIntent(input);
      desk.recordStatus(input.paymentIntentId, intent.status);
      return intent;
    },
  };
}
