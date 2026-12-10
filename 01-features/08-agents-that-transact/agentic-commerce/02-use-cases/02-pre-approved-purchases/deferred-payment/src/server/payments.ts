/**
 * The AgentCore Payments calls for a deferred payment: save the buyer's card now, charge it later.
 *
 * This is the SETUP capture strategy. The buyer approves a ceiling, which the widget shows as the
 * maximum total, and saves a card on a page the provider hosts, and nothing is charged. Later the
 * merchant charges the saved card with the buyer not present, never above the ceiling:
 *
 *   CreatePaymentIntent (SETUP, the ceiling as the total)
 *     → CreateBuyerApprovalUrl → the buyer approves the ceiling in the widget
 *     → InitiatePaymentIntent → the provider's save-card page → the buyer comes back
 *     → GetPaymentIntent (SAVED) → ... → CapturePaymentIntent, when the merchant decides to buy
 *
 * There is no AuthorizePaymentIntent: nothing is held. CancelPaymentIntent ends a watch that
 * hasn't charged: AgentCore detaches the saved card. SETUP works with Stripe connectors only.
 *
 * Every call carries the buyer's user ID. AgentCore lets only that user ID use the payment intent
 * and keeps the saved card under it, so the demo records it with each watch.
 *
 * Nothing here logs a request or a response: the approval URL and the save-card URL each let
 * whoever holds them act for the buyer.
 */
import { randomUUID } from "node:crypto";
import { loadAgentCoreSdk, type AgentCoreSdk, type Money } from "./starter.js";

/** The payment intent statuses a SETUP intent goes through. */
export type SetupStatus =
  | "CREATED"
  | "SAVE_PENDING"
  | "SAVED"
  | "SAVE_FAILED"
  | "PARTIALLY_CAPTURED"
  | "CAPTURED"
  | "PAYMENT_DECLINED"
  | "REAUTH_REQUIRED"
  | "CANCELLED";

/** Where the buyer's approval of the intent stands. */
export type ApprovalStatus =
  | "BUYER_APPROVAL_REQUIRED"
  | "BUYER_APPROVAL_IN_PROGRESS"
  | "BUYER_APPROVAL_CONFIRMED"
  | "BUYER_APPROVAL_REJECTED"
  | "BUYER_APPROVAL_EXPIRED";

/**
 * What the demo reads from a payment intent. `capturePending` is set when the provider accepted a
 * charge but hasn't settled it yet (a capture in CAPTURE_PENDING): the intent stays SAVED until it
 * settles, so that SAVED doesn't mean nothing was charged.
 */
export type IntentState = {
  status: SetupStatus;
  capturedAmount?: Money;
  buyerApprovalStatus?: ApprovalStatus;
  capturePending?: boolean;
};

export type Target = { userId: string; paymentIntentId: string };

export interface DeferredPayments {
  /** Record the watch's ceiling as a SETUP intent. Nothing is charged. */
  createSetupIntent(input: { userId: string; sku: string; ceiling: Money; returnUrl: string }): Promise<{ paymentIntentId: string }>;
  /** A one-time URL for the approval widget. Call it again for each new attempt. */
  createApprovalUrl(input: Target & { parentOrigin: string }): Promise<{ buyerApprovalUrl: string; paymentIntentVersion: number }>;
  /** After approval: the provider's page where the buyer saves a card. The same page on a retry. */
  initiate(input: Target): Promise<{ setupCheckoutUrl: string }>;
  /** Read the intent. After the buyer returns, this is what moves it to SAVED. */
  get(input: Target): Promise<IntentState>;
  /**
   * Charge the saved card. The same clientToken always means the same charge. A charge the provider
   * is still processing comes back with `capturePending` and the intent still SAVED.
   */
  capture(input: Target & { amount: Money; clientToken: string }): Promise<IntentState>;
  /** End the intent without charging: AgentCore detaches the saved card. */
  cancel(input: Target): Promise<IntentState>;
}

/** An AgentCore call failed. Only the exception name is kept: a message can echo request values. */
export class AgentCoreCallFailed extends Error {
  readonly code: string;

  constructor(code: string) {
    super(code);
    this.name = "AgentCoreCallFailed";
    this.code = code;
  }
}

export type PaymentsConfig = {
  paymentManagerArn: string;
  region: string;
  /** The Stripe connector. SETUP is for Stripe connectors only. */
  paymentConnectorId: string;
  /** The approval widget shows the merchant's name and website. */
  merchant: { name: string; website: string };
};

export function createAgentCorePayments(config: PaymentsConfig): DeferredPayments {
  let loaded: Promise<AgentCoreSdk> | undefined;

  async function call(operation: string, input: object): Promise<Record<string, unknown>> {
    if (!config.paymentManagerArn || !config.paymentConnectorId) throw new AgentCoreCallFailed("NOT_CONFIGURED");
    let sdk: AgentCoreSdk;
    try {
      sdk = await (loaded ??= loadAgentCoreSdk(config.region));
    } catch (err) {
      // Forget the failed load. A later call then tries again, for example once the client is installed.
      loaded = undefined;
      console.error(err instanceof Error ? err.message : "The AgentCore client couldn't be loaded.");
      throw new AgentCoreCallFailed("NOT_CONFIGURED");
    }
    try {
      return await sdk.send(operation, { paymentManagerArn: config.paymentManagerArn, ...input });
    } catch (err) {
      const name = (err as { name?: unknown }).name;
      // Log and classify only a plain identifier, such as ValidationException, never free text.
      const code = typeof name === "string" && /^[A-Za-z][A-Za-z0-9]{0,63}$/.test(name) ? name : "AgentCoreError";
      console.error(`AgentCore ${operation} failed: ${code}`);
      throw new AgentCoreCallFailed(code);
    }
  }

  const intentState = (out: Record<string, unknown>): IntentState => {
    const intent = out["paymentIntent"] as
      | { status?: unknown; capturedAmount?: Money; buyerApprovalStatus?: unknown; captures?: unknown }
      | undefined;
    if (typeof intent?.status !== "string") throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
    // CapturePaymentIntent returns the capture it made; GetPaymentIntent lists every capture.
    const captures = [out["capture"], ...(Array.isArray(intent.captures) ? intent.captures : [])];
    const capturePending = captures.some((c) => (c as { status?: unknown } | undefined)?.status === "CAPTURE_PENDING");
    return {
      status: intent.status as SetupStatus,
      ...(intent.capturedAmount ? { capturedAmount: intent.capturedAmount } : {}),
      ...(typeof intent.buyerApprovalStatus === "string" ? { buyerApprovalStatus: intent.buyerApprovalStatus as ApprovalStatus } : {}),
      ...(capturePending ? { capturePending } : {}),
    };
  };

  return {
    async createSetupIntent({ userId, sku, ceiling, returnUrl }) {
      const out = await call("CreatePaymentIntent", {
        userId,
        paymentConnectorId: config.paymentConnectorId,
        captureStrategy: "SETUP",
        checkoutDetails: {
          // With SETUP, the total is the ceiling: later charges can add up to it, never more.
          // The widget shows it as the maximum total.
          totalAmount: ceiling,
          lineItems: [{ sku, quantity: 1, amount: ceiling }],
          merchant: config.merchant,
          // Where the provider's save-card page sends the buyer back, whether or not they saved a card.
          returnUrl,
        },
        clientToken: randomUUID(),
      });
      const intent = out["paymentIntent"] as { paymentIntentId?: unknown } | undefined;
      if (typeof intent?.paymentIntentId !== "string") throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
      return { paymentIntentId: intent.paymentIntentId };
    },

    async createApprovalUrl({ userId, paymentIntentId, parentOrigin }) {
      const out = await call("CreateBuyerApprovalUrl", { userId, paymentIntentId, parentOrigin, clientToken: randomUUID() });
      const buyerApprovalUrl = out["buyerApprovalUrl"];
      const paymentIntentVersion = out["paymentIntentVersion"];
      if (out["paymentIntentId"] !== paymentIntentId || typeof buyerApprovalUrl !== "string" || !Number.isInteger(paymentIntentVersion)) {
        throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
      }
      return { buyerApprovalUrl, paymentIntentVersion: paymentIntentVersion as number };
    },

    async initiate({ userId, paymentIntentId }) {
      // One token per intent: a retry returns the same save-card page instead of a new one.
      const out = await call("InitiatePaymentIntent", { userId, paymentIntentId, clientToken: `${paymentIntentId}-initiate` });
      const data = out["partnerIntentData"] as { setupCheckoutUrl?: unknown } | undefined;
      if (typeof data?.setupCheckoutUrl !== "string") throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
      return { setupCheckoutUrl: data.setupCheckoutUrl };
    },

    async get({ userId, paymentIntentId }) {
      return intentState(await call("GetPaymentIntent", { userId, paymentIntentId }));
    },

    async capture({ userId, paymentIntentId, amount, clientToken }) {
      return intentState(await call("CapturePaymentIntent", { userId, paymentIntentId, captureAmount: amount, clientToken }));
    },

    async cancel({ userId, paymentIntentId }) {
      return intentState(await call("CancelPaymentIntent", { userId, paymentIntentId, clientToken: `${paymentIntentId}-cancel` }));
    },
  };
}
