/**
 * Watches: the buyer's standing order, "buy this product for me once it's in stock at or below
 * this price".
 *
 * The buyer approves the price as a ceiling and saves a card, while they're at the screen. After
 * that the store decides on its own: whenever a price or the stock changes, and on a timer, it
 * checks the watch and charges the saved card when the product is ready. Nobody is at the screen
 * when the money moves, so the store records the outcome from AgentCore's status, not from a page.
 *
 * A watch goes through these states:
 *
 *   APPROVE      the payment intent exists; waiting for the buyer to approve the ceiling
 *   SAVE_CARD    approved; waiting for the buyer to save a card on the provider's page
 *   WATCHING     the card is saved; waiting for the price or the stock
 *   BUYING       the store decided to buy, at a fixed amount, and is charging the card. If
 *                AgentCore doesn't answer, or the provider is still processing the charge, the
 *                watch stays here, because the charge may have happened, and the store keeps
 *                trying with the same clientToken
 *   BOUGHT       AgentCore reported the charge captured
 *   DECLINED     the bank declined the charge (PAYMENT_DECLINED)
 *   NEEDS_BUYER  the bank wants the buyer to confirm the charge (REAUTH_REQUIRED), which can't
 *                happen with nobody there
 *   CARD_FAILED  the card wasn't saved (SAVE_FAILED)
 *   CHARGE_FAILED the charge can't succeed: AgentCore reported the intent CANCELLED, or turned
 *                down MAX_CHARGE_ATTEMPTS tries with the intent still SAVED and no charge pending,
 *                when the store cancels it. Throttles, server errors, timeouts and network errors
 *                don't count as turned down
 *   EXPIRED      the watch ran out before the product was ready; the intent was cancelled
 *   STOPPED      the buyer stopped the watch; the intent was cancelled
 *   REJECTED     the buyer cancelled in the approval widget; the intent was cancelled. A buyer
 *                who changes their mind sets up a new watch, with a new payment intent: the
 *                store doesn't ask again for the approval they turned down
 *
 * What the store won't do unattended: charge more than the ceiling (AgentCore refuses that too),
 * charge a product other than the one watched, or charge twice. Each watch makes one charge, and
 * every attempt at it sends the same clientToken, so a retry after a timeout returns the first
 * charge instead of making another.
 *
 * The demo serves one shopper and keeps one watch at a time. Operations run one after another,
 * so a store update and a page poll can't both decide to buy.
 */
import { randomUUID } from "node:crypto";
import type { Money } from "./starter.js";
import { toCents, usd, type Catalog } from "./catalog.js";
import { AgentCoreCallFailed, type ApprovalStatus, type DeferredPayments, type IntentState } from "./payments.js";

export type WatchState =
  | "APPROVE"
  | "SAVE_CARD"
  | "WATCHING"
  | "BUYING"
  | "BOUGHT"
  | "DECLINED"
  | "NEEDS_BUYER"
  | "CARD_FAILED"
  | "CHARGE_FAILED"
  | "EXPIRED"
  | "STOPPED"
  | "REJECTED";

export type Watch = {
  readonly userId: string;
  readonly paymentIntentId: string;
  readonly productId: string;
  readonly ceilingCents: number;
  readonly createdAt: number;
  readonly expiresAt: number;
  state: WatchState;
  /** The intent version the buyer was shown, to match against the widget's CONFIRMED result. */
  approvalVersion?: number;
  /** Once BUYING: the amount the store decided to charge. Retries send the same amount. */
  chargeCents?: number;
  /** Once BUYING: how many times the store has tried the charge. */
  chargeAttempts?: number;
  /** Once BUYING: the tries AgentCore turned down, with the intent still SAVED. */
  failedCharges?: number;
  /** Once BUYING: when the next try is due, in milliseconds since the epoch. */
  nextChargeAt?: number;
  /** Since when AgentCore hasn't answered about the charge, which may have happened. */
  unknownSince?: number;
  /** Once BOUGHT: what AgentCore reports captured, and the shopper's order reference. */
  paidCents?: number;
  orderReference?: string;
};

/** Why a watch request can't go ahead. */
export type WatchErrorCode =
  | "UNKNOWN_PRODUCT"
  | "INVALID_LIMIT"
  | "LIMIT_ABOVE_PRICE"
  | "WATCH_ACTIVE"
  | "NO_WATCH"
  | "WRONG_STATE"
  | "APPROVAL_MISMATCH"
  | "APPROVAL_REJECTED"
  | "APPROVAL_CONFIRMED"
  | "UNEXPECTED_SAVE_PAGE";

export class WatchError extends Error {
  readonly code: WatchErrorCode;

  constructor(code: WatchErrorCode, message: string) {
    super(message);
    this.name = "WatchError";
    this.code = code;
  }
}

/** What the page shows about the watch. It carries no IDs. */
export type WatchView = {
  state: WatchState;
  productName: string;
  ceiling: Money;
  todayPrice: Money;
  inStock: boolean;
  /** While APPROVE, SAVE_CARD or WATCHING: seconds until the watch ends. */
  secondsLeft: number | null;
  paid?: Money;
  orderReference?: string;
  /** While BUYING: AgentCore hasn't said yet whether the charge went through. */
  checking?: boolean;
};

export type WatchDeskOptions = {
  payments: DeferredPayments;
  catalog: Catalog;
  /** How long a watch lasts, from when it's set up. */
  watchMinutes: number;
  /** The storefront's origin: the approval widget is bound to it, and the save-card page returns to it. */
  origin: string;
  /** Milliseconds since the epoch. Defaults to Date.now; tests move it. */
  now?: () => number;
};

/** States in which the watch can still lead to a charge, and so can be cancelled. */
const OPEN: ReadonlySet<WatchState> = new Set(["APPROVE", "SAVE_CARD", "WATCHING"]);
/** States in which the store is still working on the watch. */
const ACTIVE: ReadonlySet<WatchState> = new Set(["APPROVE", "SAVE_CARD", "WATCHING", "BUYING"]);

/** The name of each watch's one charge, which makes its clientToken. */
const CHARGE = "buy";

/** After this many tries that AgentCore confirms didn't charge, the store gives up and cancels the intent. */
export const MAX_CHARGE_ATTEMPTS = 3;

/** The wait before the next try: 30 seconds, doubling each time, up to 5 minutes. */
const RETRY_FIRST_MS = 30_000;
const RETRY_MAX_MS = 5 * 60_000;

/**
 * Errors that mean "not now": a throttle, a server error, a timeout, an abort or a network error
 * ("Error" or "AgentCoreError" from payments.ts). The charge may still be in progress. A try
 * that ends with one of these doesn't count towards giving up, and every other error does.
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

/** Intent statuses after a charge attempt that end the watch one way or another. */
const FINAL: ReadonlySet<string> = new Set([
  "CAPTURED",
  "PARTIALLY_CAPTURED",
  "PAYMENT_DECLINED",
  "REAUTH_REQUIRED",
  "CANCELLED",
  "SAVE_FAILED",
]);

/** The provider's save-card page. The store only ever sends the buyer there. */
const SAVE_PAGE_HOST = "checkout.stripe.com";

export class WatchDesk {
  private readonly payments: DeferredPayments;
  private readonly catalog: Catalog;
  private readonly watchMs: number;
  private readonly origin: string;
  readonly clock: () => number;
  private watch: Watch | undefined;
  /** Runs one operation at a time (see the module comment). */
  private queue: Promise<unknown> = Promise.resolve();

  constructor(options: WatchDeskOptions) {
    this.payments = options.payments;
    this.catalog = options.catalog;
    this.watchMs = options.watchMinutes * 60_000;
    this.origin = options.origin;
    this.clock = options.now ?? Date.now;
  }

  get watchMinutes(): number {
    return this.watchMs / 60_000;
  }

  current(): Watch | undefined {
    return this.watch;
  }

  /**
   * Check that a watch could be set up now, without setting it up. The ceiling is the most the
   * buyer will pay, in whole cents, from $1.00 up to today's price.
   */
  validate(productId: string, ceilingCents: number): void {
    const product = this.catalog.get(productId);
    if (!product) throw new WatchError("UNKNOWN_PRODUCT", `unknown product: ${productId}`);
    if (!Number.isInteger(ceilingCents) || ceilingCents < 100) {
      throw new WatchError("INVALID_LIMIT", "the limit must be at least $1.00, in whole cents");
    }
    if (ceilingCents > product.priceCents) {
      throw new WatchError("LIMIT_ABOVE_PRICE", "the limit can't be above today's price");
    }
    const current = this.watch;
    if (current && ACTIVE.has(current.state) && current.state !== "APPROVE") {
      throw new WatchError("WATCH_ACTIVE", "an approved watch is already running");
    }
  }

  /**
   * Set up a watch: record the ceiling as a SETUP payment intent. Nothing is charged. A watch the
   * buyer hasn't approved yet is replaced; an approved one has to be stopped first.
   */
  start(productId: string, ceilingCents: number): Promise<Watch> {
    return this.run(async () => {
      this.validate(productId, ceilingCents);
      const previous = this.watch;
      if (previous?.state === "APPROVE") {
        await this.end(previous, "STOPPED");
        // The buyer asked for a new watch. If setting it up fails, show none, not the old one.
        this.watch = undefined;
      }

      // AgentCore keeps the saved card under this user ID, and only it can use the intent.
      const userId = `buyer-${randomUUID()}`;
      const { paymentIntentId } = await this.payments.createSetupIntent({
        userId,
        sku: productId,
        ceiling: usd(ceilingCents),
        returnUrl: `${this.origin}/?saved`,
      });
      const createdAt = this.clock();
      this.watch = {
        userId,
        paymentIntentId,
        productId,
        ceilingCents,
        createdAt,
        expiresAt: createdAt + this.watchMs,
        state: "APPROVE",
      };
      // The merchant needs both to look up the intent later.
      console.log(`Watch set up: payment intent ${paymentIntentId}, user ID ${userId}`);
      return this.watch;
    });
  }

  /**
   * A one-time URL for the approval widget, for this attempt. A new attempt is fine after an
   * approval that expired. AgentCore records the buyer's decision before the widget reports it, so
   * a page that lost the widget's answer (it was closed or reloaded) may not know it. The store
   * therefore reads the decision first, and never makes a new URL over one: after an approval it
   * moves on to saving a card, and after a cancellation it ends the watch instead of asking again
   * (the buyer sets up a new watch, with a new payment intent, if they want one).
   */
  approvalUrl(): Promise<string> {
    return this.run(async () => {
      const watch = this.require("APPROVE");
      const decision = await this.approvalStatus(watch);
      if (decision === "BUYER_APPROVAL_REJECTED") {
        await this.end(watch, "REJECTED");
        throw new WatchError("APPROVAL_REJECTED", "the buyer cancelled this approval");
      }
      if (decision === "BUYER_APPROVAL_CONFIRMED") {
        watch.state = "SAVE_CARD";
        throw new WatchError("APPROVAL_CONFIRMED", "the buyer already approved this watch");
      }
      const approval = await this.payments.createApprovalUrl({
        userId: watch.userId,
        paymentIntentId: watch.paymentIntentId,
        parentOrigin: this.origin,
      });
      watch.approvalVersion = approval.paymentIntentVersion;
      return approval.buyerApprovalUrl;
    });
  }

  /**
   * The page saw the buyer cancel in the approval widget. The widget's answer comes from the
   * browser, so the store ends the watch only if AgentCore also reports the approval rejected.
   */
  approvalRejected(): Promise<void> {
    return this.run(async () => {
      const watch = this.watch;
      if (watch?.state !== "APPROVE") return;
      if ((await this.approvalStatus(watch)) === "BUYER_APPROVAL_REJECTED") await this.end(watch, "REJECTED");
    });
  }

  /**
   * The buyer approved: the provider's page where they save a card. `confirmed` is what the
   * widget returned with CONFIRMED, and must match the approval this store asked for. The watch
   * moves to SAVE_CARD before InitiatePaymentIntent, so the approval stays recorded if Initiate
   * fails: AgentCore won't create another approval URL for a confirmed intent. While SAVE_CARD,
   * this calls Initiate again with the same token, which returns the same page to a buyer who left
   * it and retries one that failed. Initiate has to succeed within 15 minutes of the approval.
   */
  saveCardPage(confirmed: { paymentIntentId?: unknown; paymentIntentVersion?: unknown }): Promise<string> {
    return this.run(async () => {
      const watch = this.watch;
      if (!watch) throw new WatchError("NO_WATCH", "no watch");
      if (watch.state === "APPROVE") {
        if (confirmed.paymentIntentId !== watch.paymentIntentId || confirmed.paymentIntentVersion !== watch.approvalVersion) {
          throw new WatchError("APPROVAL_MISMATCH", "this approval isn't for this watch");
        }
      } else if (watch.state !== "SAVE_CARD") {
        throw new WatchError("WRONG_STATE", `the watch is ${watch.state}`);
      }
      watch.state = "SAVE_CARD";
      const { setupCheckoutUrl } = await this.payments.initiate({ userId: watch.userId, paymentIntentId: watch.paymentIntentId });
      const url = new URL(setupCheckoutUrl);
      if (url.protocol !== "https:" || url.hostname !== SAVE_PAGE_HOST) {
        throw new WatchError("UNEXPECTED_SAVE_PAGE", "the save-card page isn't the provider's");
      }
      return setupCheckoutUrl;
    });
  }

  /**
   * The buyer is back from the save-card page. Check the watch now rather than at the next timer
   * tick: that reads the card, and buys at once if the product is ready.
   */
  cardSaved(): Promise<void> {
    return this.run(async () => {
      if (this.watch?.state === "SAVE_CARD") await this.checkNow();
    });
  }

  /**
   * Check the watch: end it if its time is up, see whether the card was saved, buy if the product
   * is in stock at or below the ceiling, or retry a charge that didn't finish. The store calls this
   * whenever a price or the stock changes, on a timer, and when the buyer is back from the
   * save-card page.
   */
  check(): Promise<void> {
    return this.run(() => this.checkNow());
  }

  /** The buyer stops the watch. A watch that hasn't charged is cancelled, and the saved card detached. */
  stop(): Promise<void> {
    return this.run(async () => {
      const watch = this.watch;
      if (!watch || !OPEN.has(watch.state)) throw new WatchError("WRONG_STATE", "there's no open watch to stop");
      await this.end(watch, "STOPPED");
    });
  }

  view(): WatchView | null {
    const watch = this.watch;
    if (!watch) return null;
    const product = this.catalog.get(watch.productId);
    if (!product) return null;
    return {
      state: watch.state,
      productName: product.name,
      ceiling: usd(watch.ceilingCents),
      todayPrice: usd(product.priceCents),
      inStock: product.inStock,
      secondsLeft: OPEN.has(watch.state) ? Math.max(0, Math.ceil((watch.expiresAt - this.clock()) / 1000)) : null,
      ...(watch.paidCents !== undefined ? { paid: usd(watch.paidCents) } : {}),
      ...(watch.orderReference ? { orderReference: watch.orderReference } : {}),
      ...(watch.state === "BUYING" && watch.unknownSince !== undefined ? { checking: true } : {}),
    };
  }

  private async checkNow(): Promise<void> {
    const watch = this.watch;
    if (!watch) return;
    if (OPEN.has(watch.state) && this.clock() >= watch.expiresAt) {
      await this.end(watch, "EXPIRED");
      return;
    }
    if (watch.state === "APPROVE") {
      // The buyer may have decided in a widget whose answer the page never got: AgentCore has it.
      const decision = await this.approvalStatus(watch);
      if (decision === "BUYER_APPROVAL_CONFIRMED") watch.state = "SAVE_CARD";
      else if (decision === "BUYER_APPROVAL_REJECTED") {
        await this.end(watch, "REJECTED");
        return;
      }
    }
    if (watch.state === "SAVE_CARD") {
      // There is no webhook: reading the intent is what moves it to SAVED. Reading it here, not
      // only when the buyer comes back, picks up a card saved by a buyer who then closed the tab.
      const intent = await this.payments.get({ userId: watch.userId, paymentIntentId: watch.paymentIntentId });
      if (intent.status === "SAVED") watch.state = "WATCHING";
      else if (intent.status === "SAVE_FAILED") watch.state = "CARD_FAILED";
      // Otherwise the card isn't saved yet (SAVE_PENDING), or the save-card page didn't open (CREATED).
    }
    const product = this.catalog.get(watch.productId);
    if (watch.state === "WATCHING" && product?.inStock && product.priceCents <= watch.ceilingCents) {
      // Decide once, and fix the amount: a retry sends the same amount with the same token, even
      // if the price changes in the meantime.
      watch.state = "BUYING";
      watch.chargeCents = product.priceCents;
    }
    // Retries wait their turn, however often the store checks.
    if (watch.state === "BUYING" && this.clock() >= (watch.nextChargeAt ?? 0)) await this.charge(watch);
  }

  /** Charge the saved card, with the buyer not present. */
  private async charge(watch: Watch): Promise<void> {
    const target = { userId: watch.userId, paymentIntentId: watch.paymentIntentId };
    watch.chargeAttempts = (watch.chargeAttempts ?? 0) + 1;
    let intent: IntentState;
    // A plain answer that the intent is still SAVED counts towards giving up.
    let counts = true;
    try {
      intent = await this.payments.capture({ ...target, amount: usd(watch.chargeCents ?? 0), clientToken: `${watch.paymentIntentId}-${CHARGE}` });
    } catch (err) {
      // A declined card comes back as an error, and so does a timeout, after which the charge
      // may or may not have happened. Either way, ask AgentCore what state the intent is in.
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      counts = !TRANSIENT.has(err.code);
      try {
        intent = await this.payments.get(target);
        if (!counts && intent.status === "SAVED") {
          console.warn(
            `Payment intent ${watch.paymentIntentId}: the charge hasn't gone through yet (${err.code}). ` +
              "The store tries again later with the same clientToken.",
          );
        }
      } catch {
        // No answer, and the charge may have happened. Keep the watch open and try again later
        // with the same token, which returns the first charge if there was one. Ending the watch
        // now could tell the buyer nothing was charged, and let them start a second watch. The
        // merchant hears about it on every try.
        watch.unknownSince ??= this.clock();
        console.warn(
          `Payment intent ${watch.paymentIntentId}: no answer from AgentCore about the charge since ` +
            `${new Date(watch.unknownSince).toISOString()}. The store keeps trying with the same clientToken. ` +
            "Don't refund or cancel the intent until it settles.",
        );
        this.retryLater(watch);
        return;
      }
    }
    delete watch.unknownSince;
    await this.settle(watch, intent, counts);
  }

  /** Record the charge's outcome from the intent's status. */
  private async settle(watch: Watch, intent: IntentState, counts: boolean): Promise<void> {
    switch (intent.status) {
      case "CAPTURED":
      case "PARTIALLY_CAPTURED":
        // PARTIALLY_CAPTURED: the store charged less than the ceiling.
        watch.state = "BOUGHT";
        watch.paidCents = intent.capturedAmount ? toCents(intent.capturedAmount) : (watch.chargeCents ?? 0);
        watch.orderReference = `KT-${randomUUID().replace(/-/g, "").slice(0, 8).toUpperCase()}`;
        return;
      // The intent is final from here. AgentCore cancels a SETUP intent only while it's CREATED,
      // SAVE_PENDING or SAVED, and the store doesn't try.
      case "PAYMENT_DECLINED":
        watch.state = "DECLINED";
        return;
      case "REAUTH_REQUIRED":
        watch.state = "NEEDS_BUYER";
        return;
      case "CANCELLED":
      case "SAVE_FAILED":
        watch.state = "CHARGE_FAILED";
        return;
      default:
        if (intent.capturePending) {
          // The provider accepted the charge but hasn't settled it: the intent stays SAVED until it
          // does. It isn't a try turned down, and the store doesn't cancel. It asks again later with
          // the same token, which doesn't charge again.
          watch.unknownSince ??= this.clock();
          console.warn(
            `Payment intent ${watch.paymentIntentId}: the provider is still processing the charge. ` +
              "The store checks again later with the same clientToken.",
          );
          this.retryLater(watch);
          return;
        }
        // Still SAVED, with no charge pending: nothing was charged yet. Try again later with the
        // same token. After MAX_CHARGE_ATTEMPTS tries that AgentCore turned down (anything but
        // TRANSIENT), give up and cancel, which detaches the saved card.
        if (counts) watch.failedCharges = (watch.failedCharges ?? 0) + 1;
        // Give up only after a try that counted: after a "not now" error the charge may still
        // be in progress.
        if (counts && (watch.failedCharges ?? 0) >= MAX_CHARGE_ATTEMPTS) await this.giveUp(watch);
        else this.retryLater(watch);
    }
  }

  private retryLater(watch: Watch): void {
    const wait = Math.min(RETRY_FIRST_MS * 2 ** ((watch.chargeAttempts ?? 1) - 1), RETRY_MAX_MS);
    watch.nextChargeAt = this.clock() + wait;
  }

  /**
   * Stop charging: cancel the intent, which detaches the saved card, and end the watch. If AgentCore
   * refuses the cancel, a charge may still be going through. Read the intent again before telling
   * the buyer anything.
   */
  private async giveUp(watch: Watch): Promise<void> {
    const target = { userId: watch.userId, paymentIntentId: watch.paymentIntentId };
    try {
      await this.payments.cancel(target);
      watch.state = "CHARGE_FAILED";
      return;
    } catch (err) {
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      console.warn(`Payment intent ${watch.paymentIntentId}: AgentCore refused the cancel (${err.code}). Reading the intent again.`);
    }
    try {
      const intent = await this.payments.get(target);
      if (FINAL.has(intent.status)) {
        await this.settle(watch, intent, false);
        return;
      }
    } catch {
      // No answer either: treat it like any charge with an unknown outcome.
    }
    // Still SAVED, another status, or no answer: a charge may be in progress. Keep checking, and
    // try to give up again only after the next try that AgentCore turns down.
    watch.unknownSince ??= this.clock();
    this.retryLater(watch);
  }

  /** Cancel the intent, which detaches a saved card, and end a watch that hasn't been charged. */
  private async end(watch: Watch, why: "EXPIRED" | "STOPPED" | "REJECTED"): Promise<void> {
    try {
      await this.payments.cancel({ userId: watch.userId, paymentIntentId: watch.paymentIntentId });
    } catch (err) {
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      // The watch still ends: the store won't charge it. Cancelling again later is for the merchant.
      console.warn(`Couldn't cancel payment intent ${watch.paymentIntentId} (${err.code}). Cancel it before the saved card is used.`);
    }
    watch.state = why;
  }

  private require(state: WatchState): Watch {
    const watch = this.watch;
    if (!watch) throw new WatchError("NO_WATCH", "no watch");
    if (watch.state !== state) throw new WatchError("WRONG_STATE", `the watch is ${watch.state}`);
    return watch;
  }

  /**
   * Where AgentCore says the buyer's approval of this watch's intent stands. A read that fails
   * gives undefined, treated as no decision: it mustn't stop the buyer from approving, and the
   * page reports what it sees in the widget.
   */
  private async approvalStatus(watch: Watch): Promise<ApprovalStatus | undefined> {
    try {
      return (await this.payments.get({ userId: watch.userId, paymentIntentId: watch.paymentIntentId })).buyerApprovalStatus;
    } catch (err) {
      if (!(err instanceof AgentCoreCallFailed)) throw err;
      console.warn(`Payment intent ${watch.paymentIntentId}: couldn't read the buyer's approval (${err.code}).`);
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
