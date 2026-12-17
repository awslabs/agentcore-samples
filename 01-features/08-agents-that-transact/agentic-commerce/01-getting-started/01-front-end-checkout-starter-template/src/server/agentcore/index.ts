/**
 * The AgentCore boundary, as the merchant backend sees it.
 *
 * Every method here is a secret-bearing call the backend makes with credentials that live only
 * in the Node process. The browser never sees these arguments or a raw response. The interface
 * mirrors the five public operations the Buyer Approval flow uses:
 *
 *   CreatePaymentIntent → CreateBuyerApprovalUrl → (buyer approves in the hosted widget)
 *     → InitiatePaymentIntent → (buyer completes the PSP experience) → AuthorizePaymentIntent
 *
 * `GetPaymentIntent` is optional and used only for recovery or an extra status read. Customers
 * cannot get or cancel a Buyer Approval session directly: to retry after `REJECTED` or
 * `EXPIRED`, or to replace an attempt in progress, call `CreateBuyerApprovalUrl` again with a
 * new `clientToken`.
 *
 * This sample does not implement or own the AgentCore service. `aws.ts` implements this
 * interface with the AWS SDK; tests substitute a fake.
 */

export type Money = { value: string; currency: string };

/** INSTANT authorizes and captures together; FUTURE authorizes now and captures later. */
export type CaptureStrategy = "INSTANT" | "FUTURE";

/** Buyer approval state of the PaymentIntent's current version. */
export type BuyerApprovalStatus =
  | "BUYER_APPROVAL_REQUIRED"
  | "BUYER_APPROVAL_IN_PROGRESS"
  | "BUYER_APPROVAL_CONFIRMED"
  | "BUYER_APPROVAL_REJECTED"
  | "BUYER_APPROVAL_EXPIRED";

/** Payment processing state. Separate from buyer approval. */
export type PaymentIntentStatus =
  | "CREATED"
  | "INITIATED"
  | "AUTHORIZED"
  | "PARTIALLY_CAPTURED"
  | "CAPTURED"
  | "FAILED"
  | "CANCELLED";

/** One cart line as AgentCore records it. */
export type LineItem = { sku: string; quantity: number; amount: Money };

export type CheckoutDetails = {
  totalAmount: Money;
  merchant: { name: string; website: string };
  lineItems?: readonly LineItem[];
  returnUrl: string;
};

export type PaymentIntent = {
  paymentIntentId: string;
  version: number;
  paymentConnectorId: string;
  buyerApprovalStatus: BuyerApprovalStatus;
  status: PaymentIntentStatus;
};

export type BuyerApprovalUrl = {
  paymentIntentId: string;
  paymentIntentVersion: number;
  /** Bearer capability for one approval attempt. Never log it, persist it, or echo it in errors. */
  buyerApprovalUrl: string;
  expiresAt: string;
};

export type InitiatedPaymentIntent = {
  paymentManagerArn: string;
  paymentIntentId: string;
  paymentConnectorId: string;
  partnerIntentReference: string;
  /** Browser-safe provider bootstrap. Validated again by the provider adapter. */
  partnerIntentData: unknown;
};

/**
 * Every call names the buyer it is for (`userId`, sent as the
 * X-Amzn-Bedrock-AgentCore-Payments-User-Id header). AgentCore requires it. Use an opaque,
 * stable id from your own system, never an email or other personal data.
 */
type ForUser = { paymentManagerArn: string; userId: string };

export interface AgentCoreClient {
  createPaymentIntent(input: ForUser & {
    paymentConnectorId: string;
    checkoutDetails: CheckoutDetails;
    captureStrategy: CaptureStrategy;
    clientToken: string;
  }): Promise<PaymentIntent>;

  createBuyerApprovalUrl(input: ForUser & {
    paymentIntentId: string;
    /** Exact origin allowed to embed the widget and receive its messages. */
    parentOrigin: string;
    clientToken: string;
  }): Promise<BuyerApprovalUrl>;

  getPaymentIntent(input: ForUser & { paymentIntentId: string }): Promise<PaymentIntent>;

  /** No version, connector, or mandate: AgentCore uses the approval it stored for the current version. */
  initiatePaymentIntent(input: ForUser & {
    paymentIntentId: string;
    clientToken: string;
  }): Promise<InitiatedPaymentIntent>;

  /**
   * Stripe and PayPal need no `partnerCallbackResult`. Amazon Pay requires it: the
   * `amazonCheckoutSessionId` that Amazon Pay added to the merchant's return URL.
   */
  authorizePaymentIntent(input: ForUser & {
    paymentIntentId: string;
    clientToken: string;
    /** Sensitive: never log it. */
    partnerCallbackResult?: string;
  }): Promise<PaymentIntent>;

  /**
   * Cancels an intent that no longer serves the buyer, for example when they switch payment
   * method: the connector is fixed when the intent is created, so a new method needs a new
   * intent. Optional, so a client that leaves it out still type-checks; the backend then just
   * abandons the old intent.
   */
  cancelPaymentIntent?(input: ForUser & {
    paymentIntentId: string;
    clientToken: string;
  }): Promise<PaymentIntent>;
}

/**
 * A service-side failure reduced to the AWS exception name, for example `ConflictException`
 * (Initiate before approval, a new approval URL after confirmation, or a call in the wrong
 * state). The message is the name itself, so it can never carry an approval URL or payload.
 */
export class AgentCoreServiceError extends Error {
  readonly code: string;
  /**
   * How many attempts the AWS SDK made before this error surfaced (`$metadata.attempts`). More
   * than one means an earlier attempt may have reached AgentCore, so the outcome is unknown.
   * Absent when the error carries no SDK metadata, which also means "not definite": only an
   * explicit first attempt proves the request was refused before anything ran.
   */
  readonly attempts: number | undefined;

  constructor(code: string, attempts?: number) {
    super(code);
    this.name = "AgentCoreServiceError";
    this.code = code;
    this.attempts = attempts;
  }
}

/**
 * AWS exception names that mean AgentCore refused the request outright, so it changed nothing:
 * bad input, no permission, or no such resource. Any other failure, such as a timeout, a network
 * error, a throttle or a conflict, may still have reached the service, so its outcome is unknown.
 * The AWS SDK retries timeouts, 5xx and throttles itself, so a refusal counts only when it was
 * the first and only attempt: after a retry, an earlier attempt may have run.
 */
const DEFINITE_REFUSALS = new Set(["ValidationException", "AccessDeniedException", "ResourceNotFoundException"]);

export function isDefiniteRefusal(err: unknown): boolean {
  return err instanceof AgentCoreServiceError && err.attempts === 1 && DEFINITE_REFUSALS.has(err.code);
}

export class AgentCoreNotConfiguredError extends Error {
  /** What is missing: the payment manager ARN, or the AgentCore client package. */
  readonly missing: "PAYMENT_MANAGER" | "CLIENT_PACKAGE";

  constructor(missing: AgentCoreNotConfiguredError["missing"] = "PAYMENT_MANAGER") {
    super(
      missing === "CLIENT_PACKAGE"
        ? "The AgentCore client package (@aws-sdk/client-bedrock-agentcore) is not installed; see the README."
        : "AgentCore is not configured: set AGENTCORE_PAYMENT_MANAGER_ARN (see the README).",
    );
    this.name = "AgentCoreNotConfiguredError";
    this.missing = missing;
  }
}
