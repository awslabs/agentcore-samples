/**
 * The checkout runtime's implementation: the HTTP merchant backend, the configured payment
 * wrapper, and buyer approval through the supported SDK. This is the only module that imports
 * the SDK; `runtime.ts` loads it lazily.
 */
import { createConfiguredWrapper } from "../../payments/enabled-adapters.js";
import { BuyerApprovalError, captureBuyerApproval } from "@aws/buyer-approval-sdk-agentcore-payments";
import { ApprovalWidgetError, toApprovalOutcome } from "./approval.js";
import { createHttpCheckoutBackend } from "./backend.js";
import type { CheckoutRuntime } from "./runtime.js";

export function createRealRuntime(): CheckoutRuntime {
  const backend = createHttpCheckoutBackend();
  return {
    backend,
    wrapper: createConfiguredWrapper(),
    async runApproval({ container, signal }) {
      const { buyerApprovalUrl } = await backend.createBuyerApprovalUrl();
      try {
        return toApprovalOutcome(await captureBuyerApproval({ container, buyerApprovalUrl, signal }));
      } catch (err) {
        // Keep only the stable code. An AbortError passes through unchanged.
        if (err instanceof BuyerApprovalError) throw new ApprovalWidgetError(err.code);
        throw err;
      }
    },
  };
}
