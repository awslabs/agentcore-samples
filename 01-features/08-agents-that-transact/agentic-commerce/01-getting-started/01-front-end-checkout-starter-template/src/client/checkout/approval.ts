/**
 * The buyer approval step as the checkout page sees it.
 *
 * The runtime maps the SDK's result and errors to these shapes. Keeping them here, free of any
 * SDK import, lets the page and its tests stay independent of the SDK package.
 */

/** The SDK's three normal outcomes. Only `CONFIRMED` carries the identity the backend checks. */
export type ApprovalOutcome =
  | { status: "CONFIRMED"; paymentIntentId: string; paymentIntentVersion: number }
  | { status: "REJECTED" | "EXPIRED" };

/** What the page sends the backend after `CONFIRMED`, so it can match its own session. */
export type ApprovalCorrelation = { paymentIntentId: string; paymentIntentVersion: number };

/** A technical approval failure, reduced to the SDK's stable error code. */
export class ApprovalWidgetError extends Error {
  readonly code: string;

  constructor(code: string) {
    super(`Buyer approval failed: ${code}`);
    this.name = "ApprovalWidgetError";
    this.code = code;
  }
}

export function toApprovalOutcome(result: {
  status: "CONFIRMED" | "REJECTED" | "EXPIRED";
  paymentIntentId: string;
  paymentIntentVersion: number;
}): ApprovalOutcome {
  if (result.status === "CONFIRMED") {
    return {
      status: "CONFIRMED",
      paymentIntentId: result.paymentIntentId,
      paymentIntentVersion: result.paymentIntentVersion,
    };
  }
  return { status: result.status };
}

/** An abort (caller signal or container removed) is not a buyer rejection. */
export function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError";
}
