/**
 * "Behind the scenes": a record of what happened on the payment path, for the chat page's
 * activity panel.
 *
 * The starter's checkout routes make every AgentCore call through the client they are given.
 * The demo gives them `recordAgentCoreCalls`, a wrapper around the real client that passes each
 * call through unchanged and records one entry: the operation, the method and PSP or wallet (from the
 * connector), the status AgentCore returned, and the last four characters of the payment intent
 * ID. That makes the merchant's routing, the cancel on a method change and the final status
 * visible while the demo runs.
 *
 * An entry never holds a buyer approval URL, a client secret, partner intent data, a PSP or wallet order
 * or session ID, a user ID, a full payment intent ID or a connector ID, and `ActivityLog.record`
 * drops any field that isn't in the expected shape. The entries are served to the page, so treat
 * this as what you could show a buyer.
 */
import { randomUUID } from "node:crypto";
import { orderKey } from "./cart.js";
import { labelsForConnector, type MethodLabel, type PspLabel } from "./payment-methods.js";
import { isDefiniteRefusal, type AgentCoreClient, type AppConfig } from "./starter.js";

export type AgentCoreOperation =
  | "CreatePaymentIntent"
  | "CreateBuyerApprovalUrl"
  | "InitiatePaymentIntent"
  | "AuthorizePaymentIntent"
  | "GetPaymentIntent"
  | "CancelPaymentIntent";

/**
 * Who may make a call in production. The recommended split gives the agent's role Create, Get and
 * Cancel, and keeps CreateBuyerApprovalUrl, Initiate, Authorize and Capture on the merchant
 * backend's role: a principal that can call CreateBuyerApprovalUrl can confirm an approval without
 * the buyer. In this demo the starter's backend makes every call.
 */
export type CallRole = "agent or backend" | "backend only";

const ROLE: Record<AgentCoreOperation, CallRole> = {
  CreatePaymentIntent: "agent or backend",
  CreateBuyerApprovalUrl: "backend only",
  GetPaymentIntent: "agent or backend",
  CancelPaymentIntent: "agent or backend",
  InitiatePaymentIntent: "backend only",
  AuthorizePaymentIntent: "backend only",
};

export type ActivityEntry = {
  seq: number;
  /** ISO 8601 time the entry was recorded. */
  at: string;
  /** The shopping agent's tool, or an AgentCore call by the merchant backend. */
  actor: "agent" | "backend";
  operation: AgentCoreOperation | "offer_payment_methods";
  role?: CallRole;
  /** The method and PSP or wallet the call's connector serves. */
  method?: MethodLabel;
  psp?: PspLabel;
  /** offer_payment_methods: the methods the agent offered. */
  methods?: MethodLabel[];
  /** The payment intent status AgentCore returned, such as CREATED or CAPTURED. */
  status?: string;
  /** The buyer approval status AgentCore returned, such as BUYER_APPROVAL_REQUIRED. */
  approval?: string;
  /** The last four characters of the payment intent ID, enough to tell intents apart. */
  intent?: string;
  outcome: "ok" | "error";
  /** The AWS exception name, such as ConflictException. Never the message. */
  error?: string;
};

type NewEntry = Omit<ActivityEntry, "seq" | "at">;

const MAX_ENTRIES = 200;
const OPERATIONS = new Set<ActivityEntry["operation"]>([...(Object.keys(ROLE) as AgentCoreOperation[]), "offer_payment_methods"]);
const METHODS = new Set<string>(["Credit / debit card", "PayPal", "Amazon Pay"]);
const PSPS = new Set<string>(["Stripe", "PayPal", "Amazon Pay"]);
const STATUS = /^[A-Z_]{1,40}$/;
const ERROR_NAME = /^[A-Za-z]{1,64}$/;
// AgentCore payment intent IDs use letters, digits, "-" and "_".
const SUFFIX = /^[A-Za-z0-9_-]{1,4}$/;

/** The last four characters of a payment intent ID, or undefined if they aren't letters, digits, "-" or "_". */
export function intentSuffix(paymentIntentId: string): string | undefined {
  const suffix = paymentIntentId.slice(-4);
  return SUFFIX.test(suffix) ? suffix : undefined;
}

export class ActivityLog {
  private items: ActivityEntry[] = [];
  private seq = 0;
  private readonly now: () => Date;

  constructor(now: () => Date = () => new Date()) {
    this.now = now;
  }

  /**
   * Record one entry. Every field is checked against its expected shape, and anything else is
   * dropped, so a value such as a URL or a secret can't reach the page through this log even if
   * a caller passes one by mistake.
   */
  record(entry: NewEntry): void {
    if (!OPERATIONS.has(entry.operation)) return;
    const clean: ActivityEntry = {
      seq: ++this.seq,
      at: this.now().toISOString(),
      actor: entry.actor === "agent" ? "agent" : "backend",
      operation: entry.operation,
      outcome: entry.outcome === "ok" ? "ok" : "error",
    };
    if (entry.role === "agent or backend" || entry.role === "backend only") clean.role = entry.role;
    if (entry.method && METHODS.has(entry.method)) clean.method = entry.method;
    if (entry.psp && PSPS.has(entry.psp)) clean.psp = entry.psp;
    if (entry.methods) clean.methods = entry.methods.filter((method) => METHODS.has(method));
    if (entry.status && STATUS.test(entry.status)) clean.status = entry.status;
    if (entry.approval && STATUS.test(entry.approval)) clean.approval = entry.approval;
    if (entry.intent && SUFFIX.test(entry.intent)) clean.intent = entry.intent;
    if (entry.error) clean.error = ERROR_NAME.test(entry.error) ? entry.error : "Error";
    this.items.push(clean);
    if (this.items.length > MAX_ENTRIES) this.items = this.items.slice(-MAX_ENTRIES);
  }

  /** The entries, oldest first. Copies, so the caller can't change the log. */
  list(): ActivityEntry[] {
    return this.items.map((item) => ({ ...item, ...(item.methods ? { methods: [...item.methods] } : {}) }));
  }

  clear(): void {
    this.items = [];
  }
}

/** The authoritative status AuthorizePaymentIntent returned, for the chat's transcript. */
export type AuthorizedEvent = {
  method: MethodLabel | undefined;
  status: string;
  /** The order the intent was created for (see `orderKey`), when this backend created it. */
  orderKey: string | undefined;
  /** The conversation generation that created the intent, when this backend created it. */
  generation: number | undefined;
};

export type RecordingOptions = {
  log: ActivityLog;
  config: AppConfig;
  /** The current conversation generation, stamped on each intent when it is created. */
  generation?: () => number;
  /**
   * Called after each successful AuthorizePaymentIntent, and after a GetPaymentIntent that first
   * shows a paid status for an intent with a pending order. A failure here never fails the payment call.
   */
  onAuthorized?: (event: AuthorizedEvent) => void;
};

/** How many intents the wrapper remembers, to label calls that carry only the intent ID. */
const MAX_TRACKED_INTENTS = 100;

/** Statuses after which the buyer has paid (the same set as app.ts). */
const PAID = new Set(["AUTHORIZED", "PARTIALLY_CAPTURED", "CAPTURED"]);

/** Statuses after which an intent can't be paid or cancelled any more. */
const ENDED = new Set([...PAID, "FAILED", "CANCELLED"]);

/**
 * No Initiate of this intent can have reached its PSP or wallet: none is in flight, none
 * succeeded, none had an unknown outcome (every one sent was definitely refused), and the intent
 * hasn't ended. Only then may a reset cancel it.
 */
function neverReachedProvider(tracked: { inFlight: number; succeeded: boolean; unknownOutcome: boolean; terminal: boolean }): boolean {
  return tracked.inFlight === 0 && !tracked.succeeded && !tracked.unknownOutcome && !tracked.terminal;
}

/**
 * The starter's AgentCore client, recorded, plus one thing the demo adds: cancelling the intents
 * it created that were never initiated, when the shopper starts a new conversation.
 */
export type RecordingClient = AgentCoreClient & {
  /**
   * Cancel, best effort, every intent this backend created that is still open: not cancelled, not
   * finished, and either never sent to InitiatePaymentIntent or only definitely refused by it.
   * After any other Initiate the buyer may already have paid in the PSP's or wallet's form. The
   * starter's backend cancels the previous intent only when the same page starts a new checkout;
   * this covers the last one. Each cancel is recorded like any other call.
   */
  cancelOpenIntents(): Promise<void>;
};

/** An AWS exception name from an error, or a generic one. Never the message. */
function errorName(err: unknown): string {
  const code = (err as { code?: unknown } | null)?.code;
  if (typeof code === "string" && ERROR_NAME.test(code)) return code;
  const name = (err as { name?: unknown } | null)?.name;
  return typeof name === "string" && ERROR_NAME.test(name) ? name : "Error";
}

/**
 * Wrap the starter's AgentCore client so each call is recorded in `log`. Arguments and results
 * pass through unchanged, and an error is recorded and rethrown as it was, so the starter's
 * routes behave exactly as they do without the wrapper.
 */
export function recordAgentCoreCalls(inner: AgentCoreClient, options: RecordingOptions): RecordingClient {
  const { log, config, onAuthorized } = options;
  /**
   * paymentIntentId → what the wrapper learned when it was created. Server memory only: the user
   * ID is needed to cancel the intent, and is never recorded or served.
   */
  const intents = new Map<
    string,
    {
      connectorId: string;
      userId: string;
      open: boolean;
      /** Initiate calls currently awaiting AgentCore. */
      inFlight: number;
      /** An Initiate succeeded, so the intent reached its PSP or wallet. */
      succeeded: boolean;
      /** An Initiate failed with an outcome that may still have reached the PSP or wallet. */
      unknownOutcome: boolean;
      /** A status after which the intent can't be paid or cancelled. */
      terminal: boolean;
      /** The conversation generation that created this intent. */
      generation: number;
      /** A paid status was already reported to the chat, by Authorize or a status read. */
      paidReported: boolean;
    }
  >();
  /**
   * paymentIntentId → the order it was created for. An entry is evicted together with its intent,
   * so this map is bounded by the intent map. An intent that is still open (never initiated) is
   * never evicted, so a reset can still cancel it; its order stays with it.
   */
  const pendingOrders = new Map<string, string>();

  function track(paymentIntentId: string, entry: { connectorId: string; userId: string }): void {
    intents.delete(paymentIntentId);
    intents.set(paymentIntentId, {
      ...entry,
      open: true,
      inFlight: 0,
      succeeded: false,
      unknownOutcome: false,
      terminal: false,
      generation: options.generation?.() ?? 0,
      paidReported: false,
    });
    if (intents.size > MAX_TRACKED_INTENTS) evictOldestSettled();
  }

  /**
   * Evict the oldest intent that has ended, and its pending order with it. Open intents stay
   * because a reset must still find and cancel them; an initiated intent stays because the buyer
   * may still be paying in its PSP's or wallet's form.
   * shortcut: an initiated intent that is never authorized or polled is never evicted: a reset
   * cannot cancel it (open is false) and does not delete it, so it stays for the process lifetime,
   * the map can exceed the cap; a production backend would bound its payment window.
   */
  function evictOldestSettled(): void {
    for (const [paymentIntentId, tracked] of intents) {
      if (!tracked.terminal) continue;
      intents.delete(paymentIntentId);
      pendingOrders.delete(paymentIntentId);
      return;
    }
  }

  function labels(connectorId: string | undefined): { method?: MethodLabel; psp?: PspLabel } {
    const found = connectorId ? labelsForConnector(config, connectorId) : undefined;
    return found ? { method: found.method, psp: found.psp } : {};
  }

  function forIntent(paymentIntentId: string): { method?: MethodLabel; psp?: PspLabel; intent?: string } {
    const suffix = intentSuffix(paymentIntentId);
    return { ...labels(intents.get(paymentIntentId)?.connectorId), ...(suffix ? { intent: suffix } : {}) };
  }

  async function recorded<T>(
    operation: AgentCoreOperation,
    known: Partial<NewEntry>,
    call: () => Promise<T>,
    describe: (result: T) => Partial<NewEntry>,
  ): Promise<T> {
    const base = { actor: "backend", operation, role: ROLE[operation], ...known } as const;
    let result: T;
    try {
      result = await call();
    } catch (err) {
      log.record({ ...base, outcome: "error", error: errorName(err) });
      throw err;
    }
    log.record({ ...base, ...describe(result), outcome: "ok" });
    return result;
  }

  const client: RecordingClient = {
    createPaymentIntent(input) {
      return recorded(
        "CreatePaymentIntent",
        labels(input.paymentConnectorId),
        () => inner.createPaymentIntent(input),
        (intent) => {
          const key = orderKey({ lineItems: input.checkoutDetails.lineItems ?? [], totalAmount: input.checkoutDetails.totalAmount });
          pendingOrders.set(intent.paymentIntentId, key);
          track(intent.paymentIntentId, {
            connectorId: intent.paymentConnectorId,
            userId: input.userId,
          });
          return { ...forIntent(intent.paymentIntentId), status: intent.status, approval: intent.buyerApprovalStatus };
        },
      );
    },
    createBuyerApprovalUrl(input) {
      // The result holds the approval URL, a bearer capability: nothing from it is recorded.
      return recorded("CreateBuyerApprovalUrl", forIntent(input.paymentIntentId), () => inner.createBuyerApprovalUrl(input), () => ({}));
    },
    async initiatePaymentIntent(input) {
      // From here the buyer may pay in the PSP's or wallet's form, so a reset never cancels this
      // intent (as the starter never does on a method change). Marked before the call, so an
      // Initiate whose answer was lost counts too.
      const tracked = intents.get(input.paymentIntentId);
      if (tracked) {
        tracked.open = false;
        tracked.inFlight += 1;
      }
      let definitelyRefused = false;
      try {
        // The result holds partner intent data for the page (a client secret, an order ID or a
        // signed button): nothing from it is recorded. A successful Initiate leaves the intent
        // INITIATED.
        const initiated = await recorded(
          "InitiatePaymentIntent",
          forIntent(input.paymentIntentId),
          () => inner.initiatePaymentIntent(input),
          () => ({
            status: "INITIATED",
          }),
        );
        if (tracked) tracked.succeeded = true;
        return initiated;
      } catch (err) {
        if (tracked) {
          // A timeout, a 5xx, a throttle or a conflict may have reached the PSP or wallet. Only a
          // first-attempt refusal is definite; a refused retry says nothing about an earlier one.
          if (isDefiniteRefusal(err)) definitelyRefused = true;
          else tracked.unknownOutcome = true;
        }
        throw err;
      } finally {
        if (tracked) {
          tracked.inFlight = Math.max(0, tracked.inFlight - 1);
          // Reopen only when every attempt was definitely refused, nothing is in flight, and no
          // attempt succeeded or had an unknown outcome. A refused concurrent request must not
          // reopen an intent another request initiated.
          if (definitelyRefused && neverReachedProvider(tracked)) tracked.open = true;
        }
      }
    },
    async authorizePaymentIntent(input) {
      // From here on money may move, so the demo never cancels this intent itself.
      const tracked = intents.get(input.paymentIntentId);
      if (tracked) tracked.open = false;
      const pendingOrder = pendingOrders.get(input.paymentIntentId);
      // The input can hold Amazon Pay's checkout session ID: nothing from it is recorded.
      const intent = await recorded("AuthorizePaymentIntent", forIntent(input.paymentIntentId), () => inner.authorizePaymentIntent(input), (result) => ({
        status: result.status,
        approval: result.buyerApprovalStatus,
      }));
      report(tracked, intent.status, pendingOrder);
      // Mark it ended too, so eviction may drop an intent whose payment has finished.
      ended(input.paymentIntentId, intent.status);
      return intent;
    },
    getPaymentIntent(input) {
      return recorded("GetPaymentIntent", forIntent(input.paymentIntentId), () => inner.getPaymentIntent(input), (intent) => {
        // Authorize's answer can be lost after the payment went through (a timeout or a 5xx), and
        // the page then reads the status instead. Report a paid status the chat hasn't heard yet:
        // its order is still pending. ended() below drops that order, so a later read, or a read
        // after Authorize already reported it, reports nothing. If Authorize is still running,
        // report() keeps it from reporting the same paid status again.
        const tracked = intents.get(input.paymentIntentId);
        const pendingOrder = pendingOrders.get(input.paymentIntentId);
        if (tracked && pendingOrder !== undefined && PAID.has(intent.status)) report(tracked, intent.status, pendingOrder);
        ended(input.paymentIntentId, intent.status);
        return { status: intent.status, approval: intent.buyerApprovalStatus };
      });
    },
    cancelOpenIntents: async () => {},
  };

  /**
   * Tell the chat an intent's payment status. A paid status is reported once per intent: a status
   * read can land while Authorize is still running, and whichever is recorded first is the one the
   * chat hears. The flag is set only after the chat recorded it, so if recording throws, the other
   * path can still report. onAuthorized is synchronous, so nothing runs between the check and the
   * set. A failure here never fails the payment call.
   */
  function report(
    tracked: { connectorId: string; generation: number; paidReported: boolean } | undefined,
    status: string,
    pendingOrder: string | undefined,
  ): void {
    if (!onAuthorized) return;
    const paid = tracked !== undefined && PAID.has(status);
    if (paid && tracked.paidReported) return;
    try {
      onAuthorized({ method: labels(tracked?.connectorId).method, status, orderKey: pendingOrder, generation: tracked?.generation });
      if (paid) tracked.paidReported = true;
    } catch (err) {
      console.error(`recording the payment status failed: ${errorName(err)}`);
    }
  }

  function ended(paymentIntentId: string, status: string): void {
    if (!ENDED.has(status)) return;
    pendingOrders.delete(paymentIntentId);
    const tracked = intents.get(paymentIntentId);
    if (tracked) {
      tracked.open = false;
      tracked.terminal = true;
    }
  }

  const cancel = inner.cancelPaymentIntent?.bind(inner);
  if (cancel) {
    client.cancelPaymentIntent = (input) =>
      recorded("CancelPaymentIntent", forIntent(input.paymentIntentId), () => cancel(input), (intent) => {
        ended(input.paymentIntentId, intent.status);
        return { status: intent.status, approval: intent.buyerApprovalStatus };
      });
    client.cancelOpenIntents = async () => {
      const open = [...intents].filter(([, tracked]) => tracked.open);
      for (const [paymentIntentId, tracked] of open) {
        // Checked again for each one: the buyer may have initiated this intent while an earlier
        // cancel was pending, and an initiated intent is never cancelled.
        if (!tracked.open) continue;
        // One attempt each. A failure is recorded by the wrapper. An open intent was never
        // initiated, or every Initiate was definitely refused before reaching its PSP or wallet,
        // so no money has moved yet.
        tracked.open = false;
        await client
          .cancelPaymentIntent!({ paymentManagerArn: config.paymentManagerArn, userId: tracked.userId, paymentIntentId, clientToken: randomUUID() })
          .catch(() => {
            // The cancel did not happen, so a later reset tries again, on the same condition as
            // the reopen after a refused Initiate. Never when an Initiate is in flight, succeeded
            // or had an unknown outcome: that intent may be paid in the PSP's or wallet's form.
            if (neverReachedProvider(tracked)) tracked.open = true;
          });
      }
    };
  }
  return client;
}
