/**
 * Ticket holds: the merchant's own reservation, separate from the payment.
 *
 * A hold takes seats out of sale for a few minutes. The buyer has that long to approve the
 * purchase and start paying. AgentCore has no seat hold of its own: a payment intent doesn't
 * expire on the merchant's schedule, so the merchant enforces the hold at each step that can lead
 * to money moving (see hold-guard.ts).
 *
 * A hold goes through these states:
 *
 *   HELD     seats are out of sale until `expiresAt`
 *   PAYING   at least one payment has started. The provider may already be taking the money,
 *            so the seats stay held, and can't be swapped for others, until every started
 *            payment has had its full payment window
 *   BOOKED   AgentCore reported the money taken (see PAID); the seats are sold
 *   ENDED    the seats went back on sale, because the hold ran out or the buyer held others
 *
 * The payment window rules, with W = the payment window (the starter's return-state TTL, which is
 * how long the starter will still complete a payment it started):
 *
 *   - Each payment start gets W to finish, so the seats stay held until the latest start + W. A
 *     start is stamped again once the starter has answered it, when the starter's W begins.
 *   - A payment can start only within W of the hold's first payment start. A buyer who chose
 *     Start over can pay in a new checkout in that time, and every payment the starter can still
 *     complete finishes while the seats are held. The seats are held for at most 2W after the
 *     first payment start.
 *   - A start that fails is removed; when no started payment is left, the hold goes back to its
 *     own countdown, as if no payment had started.
 *
 * There is at most one live (HELD or PAYING) hold at a time: the demo serves one shopper, and a
 * new hold replaces the previous one. Holds are checked against the desk's clock when they're
 * read, so no timer runs and tests can move the clock.
 */
import { randomUUID } from "node:crypto";
import type { CartLine, Money, PaymentIntentStatus } from "./starter.js";
import { eventDate, getEvent, ticketName, totalCents, type EventListing } from "./events.js";

/** The most tickets one hold can take. */
export const MAX_TICKETS_PER_HOLD = 6;

/** The server-owned order, in the shape the starter template expects for `config.order`. */
export type Order = { lineItems: CartLine[]; totalAmount: Money };

export type HoldState = "HELD" | "PAYING" | "BOOKED" | "ENDED";

export type Hold = {
  readonly id: string;
  readonly eventId: string;
  readonly quantity: number;
  readonly placedAt: number;
  /** When the hold runs out if no payment has started. */
  readonly expiresAt: number;
  state: HoldState;
  /** When the first payment started successfully. Payments can start until this plus the payment window. */
  firstPaymentAt?: number;
  /** The payments started and not failed, by payment intent, with when each started. */
  readonly payments: Map<string, number>;
  /** Once ENDED: the hold ran out, or the buyer held other tickets. */
  endedBecause?: "EXPIRED" | "REPLACED";
  /** Once BOOKED: the payment intent that paid, and the booking reference. */
  paidIntentId?: string;
  bookingReference?: string;
};

/** Why the agent couldn't hold tickets. */
export type HoldErrorCode =
  | "UNKNOWN_EVENT"
  | "INVALID_QUANTITY"
  | "QUANTITY_LIMIT"
  | "NOT_ENOUGH_SEATS"
  | "PAYMENT_IN_PROGRESS";

export class HoldError extends Error {
  readonly code: HoldErrorCode;

  constructor(code: HoldErrorCode, message: string) {
    super(message);
    this.name = "HoldError";
    this.code = code;
  }
}

/** Why a checkout can't start, or can't go on to approval or payment. */
export type HoldBlock = "NO_HOLD" | "HOLD_EXPIRED" | "HOLD_REPLACED" | "ALREADY_BOOKED" | "PAYMENT_WINDOW_CLOSED";

/** What the storefront shows about a hold. It carries no ids. */
export type HoldView = {
  state: "HELD" | "PAYING" | "BOOKED" | "EXPIRED" | "REPLACED";
  eventName: string;
  date: string;
  time: string;
  venue: string;
  quantity: number;
  total: Money;
  /** While HELD or PAYING, the seconds until the seats go back on sale. */
  secondsLeft: number | null;
  /** While HELD or PAYING, whether a new payment can still start. */
  canStartPayment: boolean;
  bookingReference?: string;
};

export type HoldDeskOptions = {
  holdMinutes: number;
  /** How long each started payment has to finish (W above). */
  paymentWindowMinutes: number;
  /** Milliseconds since the epoch. Defaults to Date.now; tests move it. */
  now?: () => number;
};

const isLive = (hold: Hold): boolean => hold.state === "HELD" || hold.state === "PAYING";

/**
 * Statuses that mean the money is taken or committed. With the starter's instant capture,
 * AgentCore returns CAPTURED. The starter's checkout page also treats AUTHORIZED and
 * PARTIALLY_CAPTURED as finished and offers no way to pay again, so those book the seats too
 * rather than letting them go back on sale.
 */
const PAID: ReadonlySet<PaymentIntentStatus> = new Set(["CAPTURED", "AUTHORIZED", "PARTIALLY_CAPTURED"]);

/** Whether this status means the money is taken or committed (see PAID). */
export const isPaid = (status: PaymentIntentStatus): boolean => PAID.has(status);

export class HoldDesk {
  private readonly holdMs: number;
  private readonly paymentWindowMs: number;
  /** The desk's clock, in milliseconds since the epoch. */
  readonly clock: () => number;
  /** Seats sold, by event. */
  private readonly sold = new Map<string, number>();
  /** The most recent hold. Earlier ones have ended or been booked. */
  private latest: Hold | undefined;
  /** The hold each payment intent was created for. */
  private readonly byIntent = new Map<string, Hold>();
  /** Payments already logged as needing a refund. */
  private readonly refundsLogged = new Set<string>();

  constructor(options: HoldDeskOptions) {
    this.holdMs = options.holdMinutes * 60_000;
    this.paymentWindowMs = options.paymentWindowMinutes * 60_000;
    this.clock = options.now ?? Date.now;
  }

  get holdMinutes(): number {
    return this.holdMs / 60_000;
  }

  /** The most recent hold, after ending it if it has run out. Undefined before the first. */
  current(): Hold | undefined {
    this.endIfRunOut();
    return this.latest;
  }

  /** Seats that are neither sold nor held. */
  seatsLeft(eventId: string): number {
    const event = getEvent(eventId);
    if (!event) return 0;
    const latest = this.current();
    const held = latest && isLive(latest) && latest.eventId === eventId ? latest.quantity : 0;
    return Math.max(0, event.capacity - (this.sold.get(eventId) ?? 0) - held);
  }

  /**
   * Seats the buyer could hold now: those left, plus the buyer's own HELD tickets for the event,
   * because a new hold replaces them.
   */
  seatsToHold(eventId: string): number {
    const latest = this.current();
    const own = latest?.state === "HELD" && latest.eventId === eventId ? latest.quantity : 0;
    return this.seatsLeft(eventId) + own;
  }

  /**
   * Check that `quantity` tickets for the event could be held now, without holding them. The
   * buyer's own current hold counts as free, because holding these tickets would replace it.
   */
  check(eventId: string, quantity: number): EventListing {
    const event = getEvent(eventId);
    if (!event) throw new HoldError("UNKNOWN_EVENT", `unknown event: ${eventId}`);
    if (!Number.isInteger(quantity) || quantity < 1) {
      throw new HoldError("INVALID_QUANTITY", `quantity must be a positive whole number, got ${String(quantity)}`);
    }
    if (quantity > MAX_TICKETS_PER_HOLD) {
      throw new HoldError("QUANTITY_LIMIT", `a hold takes at most ${MAX_TICKETS_PER_HOLD} tickets`);
    }
    const latest = this.current();
    if (latest?.state === "PAYING") {
      throw new HoldError("PAYMENT_IN_PROGRESS", "the buyer is paying for the tickets already held");
    }
    if (this.seatsToHold(eventId) < quantity) {
      throw new HoldError("NOT_ENOUGH_SEATS", `not enough seats left for ${event.name}`);
    }
    return event;
  }

  /** Hold tickets, replacing the buyer's current hold. Synchronous, so nothing runs in between. */
  place(eventId: string, quantity: number): Hold {
    this.check(eventId, quantity);
    const previous = this.latest;
    if (previous?.state === "HELD") {
      previous.state = "ENDED";
      previous.endedBecause = "REPLACED";
    }
    const placedAt = this.clock();
    this.latest = {
      id: randomUUID(),
      eventId,
      quantity,
      placedAt,
      expiresAt: placedAt + this.holdMs,
      state: "HELD",
      payments: new Map(),
    };
    return this.latest;
  }

  /**
   * Why this hold can't start a checkout, or can't go on to approval or payment. Undefined when
   * it can: while it is HELD, or PAYING within the window for new payments, because a buyer who
   * chose Start over or reloaded the page pays for the same tickets in a new checkout.
   */
  blockFor(hold: Hold | undefined): HoldBlock | undefined {
    this.endIfRunOut();
    if (!hold) return "NO_HOLD";
    switch (hold.state) {
      case "HELD":
      case "PAYING":
        return this.paymentStartsClosed(hold) ? "PAYMENT_WINDOW_CLOSED" : undefined;
      case "BOOKED":
        return "ALREADY_BOOKED";
      case "ENDED":
        return hold.endedBecause === "REPLACED" ? "HOLD_REPLACED" : "HOLD_EXPIRED";
    }
  }

  /** Record which hold a new payment intent is for. */
  attachIntent(hold: Hold, paymentIntentId: string): void {
    this.byIntent.set(paymentIntentId, hold);
  }

  holdForIntent(paymentIntentId: string): Hold | undefined {
    return this.byIntent.get(paymentIntentId);
  }

  /**
   * Payment is about to start for this intent's hold: the seats stay held until it has had the
   * payment window. Call this only after `blockFor` allowed the payment. Returns a function that
   * undoes this start, for when starting the payment fails.
   */
  startPayment(paymentIntentId: string): () => void {
    this.endIfRunOut();
    const hold = this.byIntent.get(paymentIntentId);
    if (!hold || !isLive(hold) || this.paymentStartsClosed(hold)) return () => {};
    const now = this.clock();
    const earlierStart = hold.payments.get(paymentIntentId);
    hold.payments.set(paymentIntentId, now);
    hold.state = "PAYING";
    return () => {
      if (hold.state !== "PAYING" || hold.payments.get(paymentIntentId) !== now) return;
      if (earlierStart !== undefined) hold.payments.set(paymentIntentId, earlierStart);
      else this.removePayment(hold, paymentIntentId);
    };
  }

  /**
   * The starter has answered a payment start with 200, so it has just created the return state
   * that lets it complete the payment for the next payment window. Stamp the start again now, so
   * the seats stay held at least that long. The window for starting payments opens at the first
   * start that gets this far, so a start that fails can't close it.
   */
  confirmPaymentStart(paymentIntentId: string): void {
    const hold = this.byIntent.get(paymentIntentId);
    if (hold?.state === "PAYING" && hold.payments.has(paymentIntentId)) {
      const now = this.clock();
      hold.payments.set(paymentIntentId, now);
      hold.firstPaymentAt ??= now;
    }
  }

  /** Record the authoritative status AgentCore returned for a payment intent. */
  recordStatus(paymentIntentId: string, status: PaymentIntentStatus): void {
    const hold = this.byIntent.get(paymentIntentId);
    if (!hold) return;
    this.endIfRunOut();
    if (isPaid(status)) {
      if (hold.state === "BOOKED") {
        // Two checkouts for one hold, in two browsers say, can both be paid. The tickets are
        // booked once, so the other payment needs a refund.
        if (hold.paidIntentId !== paymentIntentId) {
          this.warnRefund(paymentIntentId, "finished for tickets already booked");
        }
        return;
      }
      // A payment can finish after its hold has ended, for example when the starter's recovery
      // read reports it. The buyer gets the tickets if the seats are still free. The store never
      // sells more seats than the event has, so if they've gone, the payment needs a refund.
      if (hold.state === "ENDED" && this.seatsLeft(hold.eventId) < hold.quantity) {
        this.warnRefund(paymentIntentId, "finished after its seats were sold again");
        return;
      }
      this.sold.set(hold.eventId, (this.sold.get(hold.eventId) ?? 0) + hold.quantity);
      hold.state = "BOOKED";
      hold.paidIntentId = paymentIntentId;
      hold.bookingReference = randomUUID().replace(/-/g, "").slice(0, 8).toUpperCase();
      hold.payments.clear();
      delete hold.endedBecause;
      return;
    }
    if ((status === "FAILED" || status === "CANCELLED") && hold.state === "PAYING") {
      // That payment ended without money moving.
      this.removePayment(hold, paymentIntentId);
    }
  }

  /**
   * The order a checkout for this hold charges: one line, at the ticket price. AgentCore reads a
   * line's amount as the unit price and checks that amount × quantity adds up to the total.
   */
  orderFor(hold: Hold): Order {
    const event = getEvent(hold.eventId);
    if (!event) return emptyOrder();
    const cents = totalCents(event.price, hold.quantity);
    return {
      lineItems: [{ sku: event.id, name: ticketName(event, hold.placedAt), quantity: hold.quantity, amount: event.price }],
      totalAmount: { value: (cents / 100).toFixed(2), currency: event.price.currency },
    };
  }

  /** The live hold's order, or an empty one. What `GET /api/cart` shows outside a checkout. */
  currentOrder(): Order {
    const latest = this.current();
    return latest && isLive(latest) ? this.orderFor(latest) : emptyOrder();
  }

  /** What the storefront shows about the most recent hold. */
  view(): HoldView | null {
    const hold = this.current();
    if (!hold) return null;
    const event = getEvent(hold.eventId);
    if (!event) return null;
    const until = hold.state === "HELD" ? hold.expiresAt : hold.state === "PAYING" ? this.paymentsEnd(hold) : undefined;
    return {
      state: hold.state === "ENDED" ? (hold.endedBecause ?? "EXPIRED") : hold.state,
      eventName: event.name,
      date: eventDate(event, hold.placedAt),
      time: event.time,
      venue: event.venue,
      quantity: hold.quantity,
      total: this.orderFor(hold).totalAmount,
      secondsLeft: until === undefined ? null : Math.max(0, Math.ceil((until - this.clock()) / 1000)),
      canStartPayment: isLive(hold) && !this.paymentStartsClosed(hold),
      ...(hold.bookingReference ? { bookingReference: hold.bookingReference } : {}),
    };
  }

  /** Whether the window for starting payments, which opens at the first successful start, has passed. */
  private paymentStartsClosed(hold: Hold): boolean {
    return hold.firstPaymentAt !== undefined && this.clock() >= hold.firstPaymentAt + this.paymentWindowMs;
  }

  /** When the last started payment's window ends. */
  private paymentsEnd(hold: Hold): number {
    return Math.max(...hold.payments.values()) + this.paymentWindowMs;
  }

  /**
   * Forget a payment that didn't start or didn't finish. With none left, the hold is HELD again,
   * as if no payment had started: it carries on until its own expiry, which may already have
   * passed.
   */
  private removePayment(hold: Hold, paymentIntentId: string): void {
    hold.payments.delete(paymentIntentId);
    if (hold.state === "PAYING" && hold.payments.size === 0) {
      hold.state = "HELD";
      delete hold.firstPaymentAt;
      this.endIfRunOut();
    }
  }

  /**
   * Tell the merchant, once per payment, that a payment needs a refund. The log names the
   * payment intent, which the merchant looks up to find the charge with their provider.
   */
  private warnRefund(paymentIntentId: string, what: string): void {
    if (this.refundsLogged.has(paymentIntentId)) return;
    this.refundsLogged.add(paymentIntentId);
    console.warn(`Payment intent ${paymentIntentId} ${what}. Refund it in your payment provider's dashboard.`);
  }

  /** End the most recent hold if its time is up. */
  private endIfRunOut(): void {
    const hold = this.latest;
    if (!hold) return;
    const now = this.clock();
    const runOut =
      (hold.state === "HELD" && now >= hold.expiresAt) ||
      (hold.state === "PAYING" && hold.payments.size > 0 && now >= this.paymentsEnd(hold));
    if (runOut) {
      hold.state = "ENDED";
      hold.endedBecause = "EXPIRED";
      hold.payments.clear();
    }
  }
}

function emptyOrder(): Order {
  return { lineItems: [], totalAmount: { value: "0.00", currency: "USD" } };
}
