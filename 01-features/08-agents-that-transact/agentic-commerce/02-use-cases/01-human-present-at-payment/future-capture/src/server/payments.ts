/**
 * The AgentCore Payments calls the shop makes after the buyer has gone: capture the held payment,
 * or release it.
 *
 * This is the FUTURE capture strategy. The buyer approves and pays in the starter template's
 * checkout, which authorizes the payment: the provider holds the amount on the buyer's card and
 * nothing is charged yet. The starter's checkout ends there. Later the shop decides:
 *
 *   ... → AuthorizePaymentIntent (AUTHORIZED: the amount is held)      in the starter's checkout
 *     → CapturePaymentIntent (CAPTURED: the held amount is charged)    when the product is back
 *     or CancelPaymentIntent (CANCELLED: the hold is released)        when the wait ends
 *
 * The shop captures once, for the whole amount, by leaving out the amount: AgentCore then
 * captures everything that's held. AgentCore can also capture in parts, but this demo doesn't.
 *
 * Every call carries the buyer's user ID: AgentCore lets only that user ID use the payment intent.
 * The starter's checkout makes a new one for each checkout, and the demo records it with the order
 * (see payment-guard.ts).
 */
import { loadAgentCoreSdk, type AgentCoreSdk, type Money, type PaymentIntentStatus } from "./starter.js";

/** What the shop reads from a payment intent. */
export type IntentState = {
  status: PaymentIntentStatus;
  authorizedAmount?: Money;
  capturedAmount?: Money;
};

/**
 * A capture's own status. CAPTURE_PENDING: the provider accepted the capture but hasn't settled
 * it (PayPal can do this). The intent's status doesn't change until it settles.
 */
export type CaptureStatus = "CAPTURE_PENDING" | "CAPTURED" | "FAILED";

export type Target = { userId: string; paymentIntentId: string };

export interface LaterPayments {
  /** Read the intent. */
  get(input: Target): Promise<IntentState>;
  /** Capture everything that's held. The same clientToken always means the same capture. */
  capture(input: Target & { clientToken: string }): Promise<IntentState & { capture: CaptureStatus }>;
  /** Release the hold, or end an intent that was never paid. Nothing is charged. */
  cancel(input: Target & { clientToken: string }): Promise<IntentState>;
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

export type PaymentsConfig = { paymentManagerArn: string; region: string };

const CAPTURE_STATUSES: ReadonlySet<string> = new Set(["CAPTURE_PENDING", "CAPTURED", "FAILED"]);

export function createAgentCorePayments(config: PaymentsConfig): LaterPayments {
  let loaded: Promise<AgentCoreSdk> | undefined;

  async function call(operation: string, input: object): Promise<Record<string, unknown>> {
    if (!config.paymentManagerArn) throw new AgentCoreCallFailed("NOT_CONFIGURED");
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
      const code = typeof name === "string" && /^[A-Za-z]+$/.test(name) ? name : "AgentCoreError";
      console.error(`AgentCore ${operation} failed: ${code}`);
      throw new AgentCoreCallFailed(code);
    }
  }

  const intentState = (out: Record<string, unknown>): IntentState => {
    const intent = out["paymentIntent"] as { status?: unknown; authorizedAmount?: Money; capturedAmount?: Money } | undefined;
    if (typeof intent?.status !== "string") throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
    return {
      status: intent.status as PaymentIntentStatus,
      ...(intent.authorizedAmount ? { authorizedAmount: intent.authorizedAmount } : {}),
      ...(intent.capturedAmount ? { capturedAmount: intent.capturedAmount } : {}),
    };
  };

  return {
    async get({ userId, paymentIntentId }) {
      return intentState(await call("GetPaymentIntent", { userId, paymentIntentId }));
    },

    async capture({ userId, paymentIntentId, clientToken }) {
      // No captureAmount: capture everything that's held, which is what the buyer approved.
      const out = await call("CapturePaymentIntent", { userId, paymentIntentId, clientToken });
      const capture = (out["capture"] as { status?: unknown } | undefined)?.status;
      if (typeof capture !== "string" || !CAPTURE_STATUSES.has(capture)) throw new AgentCoreCallFailed("UNEXPECTED_RESPONSE");
      return { ...intentState(out), capture: capture as CaptureStatus };
    },

    async cancel({ userId, paymentIntentId, clientToken }) {
      return intentState(await call("CancelPaymentIntent", { userId, paymentIntentId, clientToken }));
    },
  };
}
