/**
 * Back-orders: "buy this product for me when it's back in stock".
 *
 * The agent places the order at today's price. The buyer approves and pays once, in the starter
 * template's checkout, and the payment is only authorized: the provider holds the amount on the
 * buyer's card. After that the shop decides on its own. When the product is back in stock it
 * captures the held amount, and if the wait ends first it releases the hold. Nobody is at the
 * screen by then, so the shop records the outcome from AgentCore's status, not from a page.
 *
 * An order goes through these states:
 *
 *   PAY            placed; waiting for the buyer to approve and pay in the checkout
 *   WAITING        AgentCore reports the payment AUTHORIZED: the amount is held. Waiting for the
 *                  product, for up to waitMinutes
 *   CAPTURING      the product is back, and the shop is capturing the held amount. If AgentCore
 *                  doesn't answer, or the provider hasn't settled the capture yet, the order stays
 *                  here and the shop asks again with the same clientToken, which never captures twice
 *   BOUGHT         AgentCore reports the payment CAPTURED
 *   CAPTURE_FAILED the capture can't succeed: the provider failed it, AgentCore reports the intent
 *                  FAILED or CANCELLED, or AgentCore refused MAX_CAPTURE_ATTEMPTS tries with the
 *                  payment still held, when the shop releases the hold
 *   EXPIRED        the wait ended before the product came back; the hold was released
 *   CANCELLED      the buyer cancelled; the hold, if there was one, was released
 *   REPLACED       the buyer asked for something else before paying
 *
 * What the shop won't do unattended: charge more than the buyer approved (it captures only what's
 * held), charge for a product other than the one ordered, or keep two payments for one order.
 * Once a payment is held, the order's other payment intents are cancelled, and every payment
 * intent of an order that ends without a capture is cancelled too, which releases any hold on it.
 * A release that fails is tried again later, waiting longer each time.
 *
 * The demo serves one shopper and keeps one order at a time. Operations run one after another,
 * so a restock and a timer check can't both decide to capture.
 */
import { randomUUID } from "node:crypto";
import type { CartLine, Money, PaymentIntentStatus } from "./starter.js";
import { toCents, usd, type Catalog } from "./catalog.js";
import { AgentCoreCallFailed, type CaptureStatus, type IntentState, type LaterPayments, type Target } from "./payments.js";

export type OrderState = "PAY" | "WAITING" | "CAPTURING" | "BOUGHT" | "CAPTURE_FAILED" | "EXPIRED" | "CANCELLED" | "REPLACED";

export type Order = {
  readonly productId: string;
  /** The price when the order was placed. The buyer approves this amount, and it doesn't change. */
  readonly priceCents: number;
  state: OrderState;
  /** Each checkout the buyer started for this order: payment intent ID → the user ID it's for. */
  readonly intents: Map<string, string>;
  /** Once WAITING: the payment that's held, which the shop captures or releases. */
  held?: Target;
  /** Once WAITING: when the wait ends, in milliseconds since the epoch. */
  expiresAt?: number;
  /** Once CAPTURING: how many times the shop has tried the capture. */
  captureAttempts?: number;
  /** Once CAPTURING: the tries AgentCore refused, with the payment still held. */
  refusedCaptures?: number;
  /** Once CAPTURING: when the next try is due. */
  nextCaptureAt?: number;
  /** Once CAPTURING: the provider accepted the capture but hasn't settled it yet. */
  capturePending?: boolean;
  /** Since when AgentCore hasn't answered about the capture, which may have happened. */
  unknownSince?: number;
  /** Once BOUGHT: what AgentCore reports captured, and the shopper's order reference. */
  paidCents?: number;
  orderReference?: string;
};

/** Why an order request can't go ahead. */
export type OrderErrorCode = "UNKNOWN_PRODUCT" | "PAYMENT_HELD" | "NO_ORDER" | "WRONG_STATE";

export class OrderError extends Error {
  readonly code: OrderErrorCode;

  constructor(code: OrderErrorCode, message: string) {
    super(message);
    this.name = "OrderError";
    this.code = code;
  }
}

/** Why the starter's checkout can't take a payment for an order. */
export type CheckoutBlock = "NO_ORDER" | "ORDER_CLOSED";

/** What the page shows about the order. It carries no IDs. */
export type OrderView = {
  state: OrderState;
  productName: string;
  price: Money;
  inStock: boolean;
  /** While WAITING: seconds until the shop releases the hold. */
  secondsLeft: number | null;
  paid?: Money;
  orderReference?: string;
  /** While CAPTURING: the shop doesn't know yet whether the capture went through. */
  checking?: boolean;
};

export type OrderDeskOptions = {
  payments: LaterPayments;
  catalog: Catalog;
  /** How long the shop waits for the product, from when the payment is held. */
  waitMinutes: number;
  /** Milliseconds since the epoch. Defaults to Date.now; tests move it. */
  now?: () => number;
};

/** After this many tries that AgentCore refuses, the shop gives up and releases the hold. */
export const MAX_CAPTURE_ATTEMPTS = 3;

/** The wait before the next try: 30 seconds, doubling each time, up to 5 minutes. */
const RETRY_FIRST_MS = 30_000;
const RETRY_MAX_MS = 5 * 60_000;

/**
 * Errors that mean "not now": a throttle, a server error, a timeout, an abort or a network error
 * ("Error" or "AgentCoreError" from payments.ts). The capture may still be in progress. A try that
 * ends with one of these doesn't count towards giving up, and every other error does.
 */
const TRANSIENT: ReadonlySet<string> = new Set([
  "ThrottlingException",
  "InternalServerException",
  "ServiceUnavailableException",
  "TimeoutError",
  "RequestTimeout",
  "RequestTimeoutException",
  "AbortError",
  "Error",
  "AgentCoreError",
]);

/** The empty cart the starter shows when there's no order to pay for. */
const NO_ORDER_CART = { lineItems: [] as CartLine[], totalAmount: usd(0) };

export class OrderDesk {
  private readonly payments: LaterPayments;
  private readonly catalog: Catalog;
  private readonly waitMs: number;
  readonly clock: () => number;
  private order: Order | undefined;
  /** Every payment intent the starter created, with the order it was for. */
  private readonly orderOfIntent = new Map<string, Order>();
  /** Payment intents that have ended, with how: the shop cancelled them, or AgentCore reports them over. */
  private readonly ended = new Map<string, PaymentIntentStatus>();
  /** Holds the shop has to release but couldn't yet, with when to try again. */
  private readonly toRelease = new Map<string, { target: Target; tries: number; nextAt: number }>();
  /** Runs one operation at a time (see the module comment). */
  private queue: Promise<unknown> = Promise.resolve();

  constructor(options: OrderDeskOptions) {
    this.payments = options.payments;
    this.catalog = options.catalog;
    this.waitMs = options.waitMinutes * 60_000;
    this.clock = options.now ?? Date.now;
  }

  get waitMinutes(): number {
    return this.waitMs / 60_000;
  }

  current(): Order | undefined {
    return this.order;
  }

  /** Whether the current order has a payment held, so a new order would be refused. */
  holdsPayment(): boolean {
    const state = this.order?.state;
    return state === "WAITING" || state === "CAPTURING";
  }

  /** Check that an order for this product could be placed now, without placing it. */
  validate(productId: string): void {
    if (!this.catalog.get(productId)) throw new OrderError("UNKNOWN_PRODUCT", `unknown product: ${productId}`);
    if (this.holdsPayment()) {
      throw new OrderError("PAYMENT_HELD", "the buyer already has an order with a payment held");
    }
  }

  /**
   * Place an order at today's price. An order the buyer hasn't paid for yet is replaced, and its
   * payment intents cancelled; one with a payment held has to be cancelled first.
   */
  place(productId: string): Promise<Order> {
    return this.run(async () => {
      this.validate(productId);
      const previous = this.order;
      if (previous?.state === "PAY") await this.end(previous, "REPLACED");
      const product = this.catalog.get(productId)!;
      this.order = { productId, priceCents: product.priceCents, state: "PAY", intents: new Map() };
      return this.order;
    });
  }

  /** What the starter's checkout charges for an order: one line, at the order's price. */
  cartFor(order: Order | undefined): { lineItems: CartLine[]; totalAmount: Money } {
    const product = order && this.catalog.get(order.productId);
    if (!order || !product) return NO_ORDER_CART;
    const amount = usd(order.priceCents);
    return { lineItems: [{ sku: product.id, name: product.name, quantity: 1, amount }], totalAmount: amount };
  }

  /** Why the starter's checkout can't take a payment for this order, or undefined if it can. */
  blockFor(order: Order | undefined): CheckoutBlock | undefined {
    if (!order) return "NO_ORDER";
    return order === this.order && order.state === "PAY" ? undefined : "ORDER_CLOSED";
  }

  /** The same, for the order a payment intent was created for. */
  blockForIntent(paymentIntentId: string): CheckoutBlock | undefined {
    return this.blockFor(this.orderOfIntent.get(paymentIntentId));
  }

  /** The starter created a payment intent for this order. */
  attachIntent(order: Order, target: Target): void {
    order.intents.set(target.paymentIntentId, target.userId);
    this.orderOfIntent.set(target.paymentIntentId, order);
    // Created while the order was being replaced or paid for elsewhere: nobody can pay it, because
    // the guard refuses its approval, so cancel it rather than leave it open.
    if (this.blockFor(order)) {
      this.run(() => this.release(target)).catch((err: unknown) => console.error(`release failed: ${err instanceof Error ? err.name : "Error"}`));
    }
  }

  /**
   * AgentCore reports this payment AUTHORIZED: the amount is held on the buyer's card. If it's
   * for the order waiting for payment, the shop keeps it and starts the wait. Any other payment,
   * for an order that's been replaced or cancelled or already has one held, is released at once.
   * Returns the status the page should show.
   */
  paymentHeld(target: Target): Promise<PaymentIntentStatus> {
    return this.run(async () => {
      const order = this.orderOfIntent.get(target.paymentIntentId);
      if (order && order.held?.paymentIntentId === target.paymentIntentId) return "AUTHORIZED";
      if (order && order === this.order && order.state === "PAY") {
        order.held = target;
        order.state = "WAITING";
        order.expiresAt = this.clock() + this.waitMs;
        // The merchant needs both to look up the payment later.
        console.log(`Payment held: payment intent ${target.paymentIntentId}, user ID ${target.userId}`);
        // The order's other checkouts can't be used now. Cancel them, which also releases a hold
        // the starter never recorded, for example one paid after its checkout session ended.
        for (const [paymentIntentId, userId] of order.intents) {
          if (paymentIntentId !== target.paymentIntentId) await this.release({ userId, paymentIntentId });
        }
        // If the product is already in stock, capture straight after this.
        this.check().catch((err: unknown) => console.error(`order check failed: ${err instanceof Error ? err.name : "Error"}`));
        return "AUTHORIZED";
      }
      console.warn(`Payment intent ${target.paymentIntentId} is held, but not for the order waiting for payment. Releasing it.`);
      // The status the payment has now: CANCELLED once released, AUTHORIZED if it couldn't be yet.
      return (await this.release(target)) ?? "AUTHORIZED";
    });
  }

  /**
   * Check the order: release the hold if the wait is over, capture if the product is back, or
   * try again a capture or a release that didn't finish. The shop calls this whenever the stock
   * changes, and on a timer.
   */
  check(): Promise<void> {
    return this.run(() => this.checkNow());
  }

  /** The buyer cancels. An order with a payment held is released; one being captured can't be cancelled. */
  cancel(): Promise<void> {
    return this.run(async () => {
      const order = this.order;
      if (!order) throw new OrderError("NO_ORDER", "no order");
      if (order.state !== "PAY" && order.state !== "WAITING") throw new OrderError("WRONG_STATE", `the order is ${order.state}`);
      await this.end(order, "CANCELLED");
    });
  }

  view(): OrderView | null {
    const order = this.order;
    const product = order && this.catalog.get(order.productId);
    if (!order || !product) return null;
    return {
      state: order.state,
      productName: product.name,
      price: usd(order.priceCents),
      inStock: product.inStock,
      secondsLeft: order.state === "WAITING" ? Math.max(0, Math.ceil(((order.expiresAt ?? 0) - this.clock()) / 1000)) : null,
      ...(order.paidCents !== undefined ? { paid: usd(order.paidCents) } : {}),
      ...(order.orderReference ? { orderReference: order.orderReference } : {}),
      ...(order.state === "CAPTURING" && (order.unknownSince !== undefined || order.capturePending) ? { checking: true } : {}),
    };
  }

  private async checkNow(): Promise<void> {
    for (const { target, nextAt } of [...this.toRelease.values()]) {
      if (this.clock() >= nextAt) await this.release(target);
    }
    const order = this.order;
    if (!order) return;
    if (order.state === "WAITING" && this.clock() >= (order.expiresAt ?? 0)) {
      await this.end(order, "EXPIRED");
      return;
    }
    if (order.state === "WAITING" && this.catalog.get(order.productId)?.inStock) order.state = "CAPTURING";
    // Retries wait their turn, however often the shop checks.
    if (order.state === "CAPTURING" && this.clock() >= (order.nextCaptureAt ?? 0)) await this.capture(order);
  }

  /** Capture the held amount, with the buyer not present. */
  private async capture(order: Order): Promise<void> {
    const target = order.held!;
    order.captureAttempts = (order.captureAttempts ?? 0) + 1;
    if (order.capturePending) {
      // The provider has the capture already. Read the intent first: AgentCore may have caught up.
      try {
        const read = await this.payments.get(target);
        if (read.status !== "AUTHORIZED") {
          delete order.unknownSince;
          await this.settle(order, read, false);
          return;
        }
      } catch (err) {
        if (!(err instanceof AgentCoreCallFailed)) throw err;
      }
      console.warn(
        `Payment intent ${target.paymentIntentId}: the provider has the capture, but AgentCore doesn't report the ` +
          "intent captured yet. The shop asks again with the same clientToken. Don't refund or cancel the payment until it settles.",
      );
    }
    let intent: IntentState;
    let capture: CaptureStatus | undefined;
    // A plain answer that the payment is still only held counts towards giving up.
    let counts = true;
    try {
      ({ capture, ...intent } = await this.payments.capture({ ...target, clientToken: `${target.paymentIntentId}-capture` }));
    } catch (err) {
      // A refused capture comes back as an error, and so does a timeout, after which the capture
      // may or may not have happened. Either way, ask AgentCore what state the intent is in.
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      counts = !TRANSIENT.has(err.code);
      try {
        intent = await this.payments.get(target);
      } catch {
        // No answer, and the capture may have happened. Keep the order open and try again later
        // with the same token, which returns the first capture if there was one. Releasing the
        // hold now could tell the buyer nothing was charged when it was.
        order.unknownSince ??= this.clock();
        console.warn(
          `Payment intent ${target.paymentIntentId}: no answer from AgentCore about the capture since ` +
            `${new Date(order.unknownSince).toISOString()}. The shop keeps trying with the same clientToken. ` +
            "Don't refund or cancel the payment until it settles.",
        );
        this.retryLater(order);
        return;
      }
    }
    delete order.unknownSince;
    await this.settle(order, intent, counts, capture);
  }

  /** Record the capture's outcome from the intent's status. */
  private async settle(order: Order, intent: IntentState, counts: boolean, capture?: CaptureStatus): Promise<void> {
    switch (intent.status) {
      case "CAPTURED":
      case "PARTIALLY_CAPTURED":
        order.state = "BOUGHT";
        delete order.capturePending;
        order.paidCents = intent.capturedAmount ? toCents(intent.capturedAmount) : order.priceCents;
        order.orderReference = `KT-${randomUUID().replace(/-/g, "").slice(0, 8).toUpperCase()}`;
        return;
      case "FAILED":
      case "CANCELLED":
        // Nothing is held any more, so there's nothing to release.
        order.state = "CAPTURE_FAILED";
        return;
      default:
        if (capture === "FAILED") {
          // The provider failed the capture. Its clientToken would only return the same failure.
          await this.giveUp(order);
        } else if (capture === "CAPTURE_PENDING" || capture === "CAPTURED") {
          // Accepted but not settled, or settled before AgentCore updated the intent. Either way
          // the money may have moved, so never release now: ask again with the same token, which
          // refreshes the capture.
          order.capturePending = true;
          this.retryLater(order);
        } else {
          if (order.capturePending) {
            // The provider has the capture already, so never release: keep asking with the same token.
            this.retryLater(order);
            return;
          }
          if (counts) order.refusedCaptures = (order.refusedCaptures ?? 0) + 1;
          // Give up only after a try that counted: after a "not now" error the capture may still be in progress.
          if (counts && (order.refusedCaptures ?? 0) >= MAX_CAPTURE_ATTEMPTS) await this.giveUp(order);
          else this.retryLater(order);
        }
    }
  }

  private retryLater(order: Order): void {
    const wait = Math.min(RETRY_FIRST_MS * 2 ** ((order.captureAttempts ?? 1) - 1), RETRY_MAX_MS);
    order.nextCaptureAt = this.clock() + wait;
  }

  /**
   * Stop capturing and release the hold. If AgentCore refuses the release, a capture may still be
   * going through: read the intent again before telling the buyer anything.
   */
  private async giveUp(order: Order): Promise<void> {
    const target = order.held!;
    try {
      await this.payments.cancel({ ...target, clientToken: `${target.paymentIntentId}-cancel` });
      this.ended.set(target.paymentIntentId, "CANCELLED");
      order.state = "CAPTURE_FAILED";
      return;
    } catch (err) {
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      console.warn(`Payment intent ${target.paymentIntentId}: AgentCore refused the release (${err.code}). Reading the intent again.`);
    }
    try {
      const intent = await this.payments.get(target);
      if (intent.status !== "AUTHORIZED") {
        await this.settle(order, intent, false);
        return;
      }
    } catch {
      // No answer either: treat it like any capture with an unknown outcome.
    }
    order.unknownSince ??= this.clock();
    this.retryLater(order);
  }

  /** End an order that wasn't captured, and cancel every payment intent it has, releasing any hold. */
  private async end(order: Order, why: "EXPIRED" | "CANCELLED" | "REPLACED"): Promise<void> {
    order.state = why;
    for (const [paymentIntentId, userId] of order.intents) await this.release({ userId, paymentIntentId });
  }

  /**
   * Cancel a payment intent: AgentCore releases its hold, or ends it if it was never paid.
   * Returns the status the intent ended with (CANCELLED, or what AgentCore reports after a refused
   * cancel), or undefined while it may still hold money. A hold that couldn't be released is tried
   * again on a later check, waiting longer each time (see RETRY_FIRST_MS).
   */
  private async release(target: Target): Promise<PaymentIntentStatus | undefined> {
    const { paymentIntentId } = target;
    const ended = this.ended.get(paymentIntentId);
    if (ended) return ended;
    try {
      await this.payments.cancel({ ...target, clientToken: `${paymentIntentId}-cancel` });
      this.ended.set(paymentIntentId, "CANCELLED");
      this.toRelease.delete(paymentIntentId);
      return "CANCELLED";
    } catch (err) {
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      // Refused, for example because the intent already ended. CANCELLED, FAILED and a capture
      // are final; a CREATED or INITIATED intent could still be paid, so it's tried again later,
      // like an AUTHORIZED one.
      try {
        const { status } = await this.payments.get(target);
        if (status === "CANCELLED" || status === "FAILED" || status === "CAPTURED" || status === "PARTIALLY_CAPTURED") {
          if (status === "CAPTURED" || status === "PARTIALLY_CAPTURED") {
            console.warn(`Payment intent ${paymentIntentId} was captured, so it can't be released. Check it in your payment provider's dashboard.`);
          }
          this.toRelease.delete(paymentIntentId);
          this.ended.set(paymentIntentId, status);
          return status;
        }
      } catch {
        // No answer: try again later.
      }
      const tries = (this.toRelease.get(paymentIntentId)?.tries ?? 0) + 1;
      const wait = Math.min(RETRY_FIRST_MS * 2 ** (tries - 1), RETRY_MAX_MS);
      this.toRelease.set(paymentIntentId, { target, tries, nextAt: this.clock() + wait });
      console.warn(
        `Couldn't release payment intent ${paymentIntentId} (${err.code}, try ${tries}). ` +
          `The shop tries again in ${Math.round(wait / 1000)} seconds.`,
      );
      return undefined;
    }
  }

  /** Run `operation` after every earlier one has finished. */
  private run<T>(operation: () => Promise<T>): Promise<T> {
    const result = this.queue.then(operation, operation);
    this.queue = result.catch(() => {});
    return result;
  }
}
