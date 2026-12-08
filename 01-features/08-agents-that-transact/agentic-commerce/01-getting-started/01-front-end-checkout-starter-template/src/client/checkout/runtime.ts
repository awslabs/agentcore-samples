/**
 * The checkout runtime: the merchant backend, the payment wrapper, and the buyer approval step.
 *
 * `createCheckoutRuntime` loads `real-runtime.ts` lazily, so the Buyer Approval SDK and the
 * provider SDKs load only when checkout starts and stay out of the page's first bundle.
 */
import type { PaymentWrapper } from "../../payments/core/index.js";
import type { ApprovalOutcome } from "./approval.js";
import type { CheckoutBackend } from "./backend.js";

export type CheckoutRuntime = {
  backend: CheckoutBackend;
  wrapper: PaymentWrapper;
  /**
   * Get a fresh Buyer Approval URL and capture the buyer's decision in `container`. Rejects with
   * an `AbortError` when aborted and an `ApprovalWidgetError` on a technical failure.
   */
  runApproval(input: { container: HTMLElement; signal: AbortSignal }): Promise<ApprovalOutcome>;
};

export async function createCheckoutRuntime(): Promise<CheckoutRuntime> {
  const real = await import("./real-runtime.js");
  return real.createRealRuntime();
}
