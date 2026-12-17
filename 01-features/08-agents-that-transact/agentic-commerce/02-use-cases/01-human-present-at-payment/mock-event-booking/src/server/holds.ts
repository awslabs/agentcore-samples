/**
 * Seat holds: the merchant's own reservation of particular seats, separate from the payment.
 *
 * A hold takes the chosen seats out of sale for a few minutes. The buyer has that long to approve
 * the purchase and start paying. AgentCore has no seat hold of its own: a payment intent doesn't
 * expire on the merchant's schedule, so the merchant enforces the hold at each step that can lead
 * to money moving (see hold-guard.ts).
 *
 * A hold goes through these states:
 *
 *   HELD     the seats are out of sale until `expiresAt`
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
 *   - A payment can start only within W of the hold's first successful payment start. A buyer who
 *     chose Start over can pay in a new checkout in that time, and every payment the starter can
 *     still complete finishes while the seats are held. The seats are held for at most 2W after
 *     the first payment start.
 *   - A start that fails is removed; when no started payment is left, the hold goes back to its
 *     own countdown, as if no payment had started.
 *
 * There is at most one live (HELD or PAYING) hold at a time: the demo serves one shopper, and a
 * new hold replaces the previous one. Holds are checked against the desk's clock when they're
 * read, so no timer runs and tests can move the clock.
 */
import { randomUUID } from "node:crypto";
import type { CartLine, Money, PaymentIntentStatus } from "./starter.js";
import {
  AISLE_AFTER,
  ROWS,
  allSeats,
  cents,
  describeSeats,
  fromCents,
  getPerformance,
  parseSeat,
  performanceDate,
  performanceName,
  presoldSeats,
  seatPrice,
  showOf,
  sortSeats,
  zoneOf,
  type Performance,
  type Row,
  type Seat,
  type Zone,
} from "./playhouse.js";

/** The most seats one hold can take. */
export const MAX_SEATS_PER_HOLD = 6;

/** The server-owned order, in the shape the starter template expects for `config.order`. */
export type Order = { lineItems: CartLine[]; totalAmount: Money };

export type HoldState = "HELD" | "PAYING" | "BOOKED" | "ENDED";

export type Hold = {
  readonly id: string;
  readonly performanceId: string;
  /** The seats held, in map order. */
  readonly seats: readonly Seat[];
  readonly placedAt: number;
  /** When the hold runs out if no payment has started. */
  readonly expiresAt: number;
  state: HoldState;
  /** When the first payment started successfully. Payments can start until this plus the payment window. */
  firstPaymentAt?: number;
  /** The payments started and not failed, by payment intent, with when each started. */
  readonly payments: Map<string, number>;
  /** Once ENDED: the hold ran out, or the buyer held other seats. */
  endedBecause?: "EXPIRED" | "REPLACED";
  /** Once BOOKED: the payment intent that paid, and the booking reference. */
  paidIntentId?: string;
  bookingReference?: string;
};

/** Why the agent couldn't hold the seats. */
export type HoldErrorCode =
  | "UNKNOWN_PERFORMANCE"
  | "NO_SEATS"
  | "INVALID_SEAT"
  | "DUPLICATE_SEAT"
  | "SEAT_LIMIT"
  | "SEAT_TAKEN"
  | "PAYMENT_IN_PROGRESS";

export class HoldError extends Error {
  readonly code: HoldErrorCode;
  /** For INVALID_SEAT, DUPLICATE_SEAT and SEAT_TAKEN: the seats concerned. */
  readonly seats: readonly string[];

  constructor(code: HoldErrorCode, message: string, seats: readonly string[] = []) {
    super(message);
    this.name = "HoldError";
    this.code = code;
    this.seats = seats;
  }
}

/** Why a checkout can't start, or can't go on to approval or payment. */
export type HoldBlock = "NO_HOLD" | "HOLD_EXPIRED" | "HOLD_REPLACED" | "ALREADY_BOOKED" | "PAYMENT_WINDOW_CLOSED";

/** A seat as the storefront's map shows it. */
export type MapSeat = { id: string; number: number; state: "free" | "sold" | "yours" };
export type MapRow = { row: Row; zone: Zone; price: Money; seats: MapSeat[] };
export type SeatMap = { aisleAfter: number; rows: MapRow[] };

/** What the storefront shows about a hold. It carries no payment ids. */
export type HoldView = {
  state: "HELD" | "PAYING" | "BOOKED" | "EXPIRED" | "REPLACED";
  showName: string;
  date: string;
  time: string;
  /** The seats in words, for example "row C seats 5 and 6". */
  seatsText: string;
  seats: { id: string; zone: Zone; price: Money }[];
  total: Money;
  /** While HELD or PAYING, the seconds until the seats go back on sale. */
  secondsLeft: number | null;
  /** While HELD or PAYING, whether a new payment can still start. */
  canStartPayment: boolean;
  bookingReference?: string;
  /** The performance's seat map, with this hold's seats marked as the buyer's. */
  map: SeatMap;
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
  /** Seats sold, by performance: those sold before the demo started, then the demo's bookings. */
  private readonly sold = new Map<string, Set<string>>();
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

  /** Whether the seat is sold, held by the live hold, or free. */
  seatState(performanceId: string, seatId: string): "free" | "sold" | "held" {
    if (this.soldSeats(performanceId).has(seatId)) return "sold";
    const latest = this.current();
    if (latest && isLive(latest) && latest.performanceId === performanceId && latest.seats.some((seat) => seat.id === seatId)) {
      return "held";
    }
    return "free";
  }

  /** Seats that are neither sold nor held. */
  seatsLeft(performanceId: string): number {
    if (!getPerformance(performanceId)) return 0;
    return allSeats().filter((seat) => this.seatState(performanceId, seat.id) === "free").length;
  }

  /**
   * Check that these seats could be held now, without holding them. The buyer's own current hold
   * counts as free, because holding these seats would replace it. Returns the performance and the
   * seats in map order.
   */
  check(performanceId: string, seatIds: readonly string[]): { performance: Performance; seats: Seat[] } {
    const performance = getPerformance(performanceId);
    if (!performance) throw new HoldError("UNKNOWN_PERFORMANCE", `unknown performance: ${performanceId}`);
    if (seatIds.length === 0) throw new HoldError("NO_SEATS", "choose at least one seat");
    if (seatIds.length > MAX_SEATS_PER_HOLD) {
      throw new HoldError("SEAT_LIMIT", `a hold takes at most ${MAX_SEATS_PER_HOLD} seats`);
    }
    const invalid = seatIds.filter((id) => !parseSeat(id));
    if (invalid.length > 0) throw new HoldError("INVALID_SEAT", `no such seats: ${invalid.join(", ")}`, invalid);
    const seats = sortSeats(seatIds.map((id) => parseSeat(id) as Seat));
    const duplicates = seats.filter((seat, i) => i > 0 && seats[i - 1]?.id === seat.id).map((seat) => seat.id);
    if (duplicates.length > 0) throw new HoldError("DUPLICATE_SEAT", `seats chosen twice: ${duplicates.join(", ")}`, duplicates);

    const latest = this.current();
    if (latest?.state === "PAYING") {
      throw new HoldError("PAYMENT_IN_PROGRESS", "the buyer is paying for the seats already held");
    }
    const taken = seats.filter((seat) => this.seatState(performanceId, seat.id) !== "free" && !this.ownHeld(latest, performanceId, seat.id));
    if (taken.length > 0) {
      throw new HoldError("SEAT_TAKEN", `seats not available: ${taken.map((seat) => seat.id).join(", ")}`, taken.map((seat) => seat.id));
    }
    return { performance, seats };
  }

  /** Hold seats, replacing the buyer's current hold. Synchronous, so nothing runs in between. */
  place(performanceId: string, seatIds: readonly string[]): Hold {
    const { seats } = this.check(performanceId, seatIds);
    const previous = this.latest;
    if (previous?.state === "HELD") {
      previous.state = "ENDED";
      previous.endedBecause = "REPLACED";
    }
    const placedAt = this.clock();
    this.latest = {
      id: randomUUID(),
      performanceId,
      seats,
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
   * chose Start over or reloaded the page pays for the same seats in a new checkout.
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
        // Two checkouts for one hold, in two browsers say, can both be paid. The seats are
        // booked once, so the other payment needs a refund.
        if (hold.paidIntentId !== paymentIntentId) {
          this.warnRefund(paymentIntentId, "finished for seats already booked");
        }
        return;
      }
      // A payment can finish after its hold has ended, for example when the starter's recovery
      // read reports it. The buyer gets the seats if this is still their latest hold, which the
      // storefront shows, and the seats are all still free. Otherwise the payment needs a refund:
      // the buyer has moved on to other seats, or the store would sell a seat twice.
      if (hold.state === "ENDED" && hold !== this.latest) {
        this.warnRefund(paymentIntentId, "finished after the buyer had held other seats");
        return;
      }
      if (hold.state === "ENDED" && hold.seats.some((seat) => this.seatState(hold.performanceId, seat.id) !== "free")) {
        this.warnRefund(paymentIntentId, "finished after some of its seats were sold or held again");
        return;
      }
      const sold = this.soldSeats(hold.performanceId);
      for (const seat of hold.seats) sold.add(seat.id);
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
   * The order a checkout for this hold charges: one line per seat, at that seat's price, so the
   * buyer approves the exact seats. AgentCore reads a line's amount as the unit price and checks
   * that amount × quantity adds up to the total.
   */
  orderFor(hold: Hold): Order {
    const performance = getPerformance(hold.performanceId);
    if (!performance) return emptyOrder();
    const name = performanceName(performance, hold.placedAt);
    const lineItems = hold.seats.map((seat) => ({
      sku: `${performance.id}-${seat.id}`,
      name: `${name}, row ${seat.row} seat ${seat.number}`,
      quantity: 1,
      amount: seatPrice(performance, seat),
    }));
    const total = lineItems.reduce((sum, line) => sum + cents(line.amount), 0);
    return { lineItems, totalAmount: { value: fromCents(total), currency: "USD" } };
  }

  /** The live hold's order, or an empty one. What `GET /api/cart` shows outside a checkout. */
  currentOrder(): Order {
    const latest = this.current();
    return latest && isLive(latest) ? this.orderFor(latest) : emptyOrder();
  }

  /**
   * A performance's seat map. Seats held or booked by `yours` show as the buyer's, and every
   * other seat that isn't free shows as sold.
   */
  seatMap(performanceId: string, yours?: Hold): SeatMap {
    const performance = getPerformance(performanceId);
    const mine = new Set(yours && yours.state !== "ENDED" && yours.performanceId === performanceId ? yours.seats.map((seat) => seat.id) : []);
    return {
      aisleAfter: AISLE_AFTER,
      rows: ROWS.map((row) => ({
        row,
        zone: zoneOf(row),
        price: performance ? showOf(performance).prices[zoneOf(row)] : { value: "0.00", currency: "USD" },
        seats: allSeats()
          .filter((seat) => seat.row === row)
          .map((seat) => ({
            id: seat.id,
            number: seat.number,
            state: mine.has(seat.id) ? "yours" : this.seatState(performanceId, seat.id) === "free" ? "free" : "sold",
          })),
      })),
    };
  }

  /** What the storefront shows about the most recent hold. */
  view(): HoldView | null {
    const hold = this.current();
    if (!hold) return null;
    const performance = getPerformance(hold.performanceId);
    if (!performance) return null;
    const until = hold.state === "HELD" ? hold.expiresAt : hold.state === "PAYING" ? this.paymentsEnd(hold) : undefined;
    return {
      state: hold.state === "ENDED" ? (hold.endedBecause ?? "EXPIRED") : hold.state,
      showName: showOf(performance).name,
      date: performanceDate(performance, hold.placedAt),
      time: performance.time,
      seatsText: describeSeats(hold.seats),
      seats: hold.seats.map((seat) => ({ id: seat.id, zone: zoneOf(seat.row), price: seatPrice(performance, seat) })),
      total: this.orderFor(hold).totalAmount,
      secondsLeft: until === undefined ? null : Math.max(0, Math.ceil((until - this.clock()) / 1000)),
      canStartPayment: isLive(hold) && !this.paymentStartsClosed(hold),
      ...(hold.bookingReference ? { bookingReference: hold.bookingReference } : {}),
      map: this.seatMap(hold.performanceId, hold),
    };
  }

  private soldSeats(performanceId: string): Set<string> {
    let sold = this.sold.get(performanceId);
    if (!sold) {
      const performance = getPerformance(performanceId);
      sold = performance ? presoldSeats(performance) : new Set();
      this.sold.set(performanceId, sold);
    }
    return sold;
  }

  /** Whether the seat is in the buyer's own HELD hold for this performance. */
  private ownHeld(latest: Hold | undefined, performanceId: string, seatId: string): boolean {
    return latest?.state === "HELD" && latest.performanceId === performanceId && latest.seats.some((seat) => seat.id === seatId);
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
