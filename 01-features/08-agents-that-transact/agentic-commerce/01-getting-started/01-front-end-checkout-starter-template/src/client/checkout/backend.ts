/**
 * The merchant backend as the checkout page sees it.
 *
 * The page programs against this interface, so tests can substitute a fake. Every call is
 * cookie-based: the page holds no reusable credential and sends no trusted resource id. The
 * PaymentIntent and its connector live in the server session.
 */
import type { PaymentMethod, Processor } from "../../payments/core/index.js";
import type { ApprovalCorrelation } from "./approval.js";

type Money = { value: string; currency: string };

/** The server-owned cart the buyer confirms. The page shows it; it never supplies it. */
export type Cart = {
  lineItems: ReadonlyArray<{ sku: string; name: string; quantity: number; amount: Money }>;
  totalAmount: Money;
};

/**
 * The methods the merchant offers. `promptForMethod` is false for a single-PSP merchant
 * (use case 1): checkout starts from the cart, with no method to pick.
 */
export type PaymentOptions = { paymentMethods: readonly PaymentMethod[]; promptForMethod: boolean };

/** The server-owned order summary. The page shows it; it never supplies it. */
export type StartedCheckout = {
  amount: string;
  currency: string;
  merchant: { name: string };
};

export type InitiatedPayment = {
  processor: Processor;
  /** Absent for a single-PSP merchant: the provider offers all of its methods. */
  paymentMethod?: PaymentMethod;
  partnerIntentData: unknown;
  /** One-time state that `completePayment` must present. */
  returnState: string;
};

export type PaymentStatus = { status: string };

/** A failed backend call, reduced to the backend's fixed error code. */
export class CheckoutRequestError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(`checkout request failed: ${code}`);
    this.name = "CheckoutRequestError";
    this.status = status;
    this.code = code;
  }
}

export interface CheckoutBackend {
  getCart(): Promise<Cart>;
  listPaymentMethods(): Promise<PaymentOptions>;
  /**
   * Creates the PaymentIntent. The server picks the connector: from the buyer's method when
   * they picked one, or the merchant's only connector.
   */
  startCheckout(input: { paymentMethod?: PaymentMethod }): Promise<StartedCheckout>;
  /** Each call is a new approval attempt. */
  createBuyerApprovalUrl(): Promise<{ buyerApprovalUrl: string }>;
  initiatePayment(input: ApprovalCorrelation): Promise<InitiatedPayment>;
  /** Called when the provider returns control. Returns the authoritative status. */
  completePayment(input: { returnState: string }): Promise<PaymentStatus>;
  /** Keep the return state for a provider that reloads this tab. False if the browser can't. */
  holdForRedirect(returnState: string): boolean;
  heldRedirectSummary(): StartedCheckout | undefined;
  /** After the return: complete with the held state and Amazon Pay's checkout session ID. */
  completeRedirectedPayment(input: { partnerCallbackResult: string }): Promise<PaymentStatus>;
  /** Optional recovery read. */
  getStatus(): Promise<PaymentStatus>;
}

// Amazon Pay finishes by reloading this tab, so the return state is kept in sessionStorage, for
// this tab only. `returning` marks that Amazon Pay has returned, so a reload can resume the return.
type HeldRedirect = {
  returnState: string;
  csrfToken: string;
  summary?: StartedCheckout;
  returning?: string;
  returnedAt?: number;
};
const HELD_REDIRECT_KEY = "ecommerce-checkout.held-redirect";
// How long a reload resumes a return: the backend's default RETURN_STATE_TTL_MINUTES.
const RESUME_RETURN_MS = 15 * 60 * 1000;

export function discardHeldRedirect(): void {
  try {
    sessionStorage.removeItem(HELD_REDIRECT_KEY);
  } catch {
    // Storage unavailable: nothing was held.
  }
}

function readHeldRedirect(): HeldRedirect | undefined {
  try {
    const raw = sessionStorage.getItem(HELD_REDIRECT_KEY);
    if (!raw) return undefined;
    const held = JSON.parse(raw) as Partial<HeldRedirect>;
    if (typeof held.returnState !== "string" || typeof held.csrfToken !== "string") return undefined;
    const s = held.summary;
    const summary =
      s && typeof s.amount === "string" && typeof s.currency === "string" && typeof s.merchant?.name === "string"
        ? { amount: s.amount, currency: s.currency, merchant: { name: s.merchant.name } }
        : undefined;
    return {
      returnState: held.returnState,
      csrfToken: held.csrfToken,
      ...(summary ? { summary } : {}),
      ...(typeof held.returning === "string" ? { returning: held.returning } : {}),
      ...(typeof held.returnedAt === "number" ? { returnedAt: held.returnedAt } : {}),
    };
  } catch {
    return undefined;
  }
}

export function markHeldRedirectReturning(partnerCallbackResult: string): void {
  const held = readHeldRedirect();
  if (!held) return;
  try {
    sessionStorage.setItem(
      HELD_REDIRECT_KEY,
      JSON.stringify({ ...held, returning: partnerCallbackResult, returnedAt: Date.now() }),
    );
  } catch {
    // Storage unavailable: the return still completes in this page; only a reload can't resume it.
  }
}

export function unfinishedHeldReturn(): string | undefined {
  const held = readHeldRedirect();
  if (!held?.returning || held.returnedAt === undefined) return undefined;
  return Date.now() - held.returnedAt < RESUME_RETURN_MS ? held.returning : undefined;
}

/** HTTP backend that talks to the Node merchant routes. */
export function createHttpCheckoutBackend(baseUrl = ""): CheckoutBackend {
  let csrfToken = "";
  let started: StartedCheckout | undefined;

  async function parse(res: Response): Promise<unknown> {
    const data: unknown = await res.json().catch(() => undefined);
    if (!res.ok) {
      const code = (data as { error?: unknown } | undefined)?.error;
      throw new CheckoutRequestError(res.status, typeof code === "string" ? code : `HTTP_${res.status}`);
    }
    return data;
  }

  async function post(path: string, body?: unknown): Promise<unknown> {
    const res = await fetch(`${baseUrl}${path}`, {
      method: "POST",
      credentials: "include",
      headers: { "content-type": "application/json", "x-csrf-token": csrfToken },
      body: JSON.stringify(body ?? {}),
    });
    return parse(res);
  }

  async function get(path: string): Promise<unknown> {
    return parse(await fetch(`${baseUrl}${path}`, { method: "GET", credentials: "include" }));
  }

  return {
    async getCart() {
      return (await get("/api/cart")) as Cart;
    },
    async listPaymentMethods() {
      return (await get("/api/payment-methods")) as PaymentOptions;
    },
    async startCheckout(input) {
      const data = (await post("/api/checkout", input)) as StartedCheckout & { csrfToken: string };
      csrfToken = data.csrfToken;
      started = { amount: data.amount, currency: data.currency, merchant: data.merchant };
      return started;
    },
    async createBuyerApprovalUrl() {
      return (await post("/api/buyer-approval-url")) as { buyerApprovalUrl: string };
    },
    async initiatePayment(input) {
      return (await post("/api/payments/initiate", input)) as InitiatedPayment;
    },
    async completePayment(input) {
      return (await post("/api/payments/complete", input)) as PaymentStatus;
    },
    holdForRedirect(returnState) {
      const held: HeldRedirect = { returnState, csrfToken, ...(started ? { summary: started } : {}) };
      try {
        sessionStorage.setItem(HELD_REDIRECT_KEY, JSON.stringify(held));
        return sessionStorage.getItem(HELD_REDIRECT_KEY) !== null;
      } catch {
        return false;
      }
    },
    heldRedirectSummary() {
      return readHeldRedirect()?.summary;
    },
    async completeRedirectedPayment({ partnerCallbackResult }) {
      const held = readHeldRedirect();
      if (!held) throw new CheckoutRequestError(400, "PROVIDER_REDIRECT_STATE_INVALID");
      csrfToken = held.csrfToken;
      try {
        const result = await post("/api/payments/complete", {
          returnState: held.returnState,
          partnerCallbackResult,
        });
        if (typeof (result as { status?: unknown } | undefined)?.status !== "string") {
          throw new Error("unreadable completion response");
        }
        discardHeldRedirect();
        return result as PaymentStatus;
      } catch (err) {
        // Keep the state while the result is unknown, so Try again reads the status instead of
        // starting a second payment. Drop it only when the backend refused the request.
        const ended =
          err instanceof CheckoutRequestError &&
          err.status >= 400 &&
          err.status < 500 &&
          err.status !== 409 &&
          err.code !== "PROVIDER_REDIRECT_STATE_INVALID";
        if (ended) discardHeldRedirect();
        throw err;
      }
    },
    async getStatus() {
      return (await get("/api/payments/status")) as PaymentStatus;
    },
  };
}
