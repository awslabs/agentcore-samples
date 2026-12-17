/**
 * Prints each AgentCore Payments call as the checkout makes it, so you can follow a payment in
 * the backend's terminal. A checkout that goes through prints:
 *
 *   AgentCore Payments: CreatePaymentIntent     58.00 USD, 2 line items, INSTANT capture -> CREATED, BUYER_APPROVAL_REQUIRED
 *   AgentCore Payments: CreateBuyerApprovalUrl  approval widget link, expires 2026-11-25T14:10:33.494Z
 *   AgentCore Payments: InitiatePaymentIntent   the buyer approved, payment started with the provider
 *   AgentCore Payments: AuthorizePaymentIntent  CAPTURED
 *
 * The starter template's checkout routes make these calls. This wrapper passes each one to the
 * starter's AgentCore client unchanged and prints a line when it returns. It prints amounts and
 * statuses only. It never prints the approval URL, a client token, the provider's checkout data
 * or any ID, because those can be used to act on the payment or to identify the buyer.
 */
import type { AgentCoreClient } from "./starter.js";

export function withPaymentSteps(
  client: AgentCoreClient,
  log: (line: string) => void = console.log,
): AgentCoreClient {
  async function step<T>(operation: string, call: () => Promise<T>, describe: (result: T) => string): Promise<T> {
    const label = `AgentCore Payments: ${operation.padEnd(24)}`;
    try {
      const result = await call();
      log(label + describe(result));
      return result;
    } catch (err) {
      log(`${label}failed: ${errorName(err)}`);
      throw err;
    }
  }

  return {
    createPaymentIntent: (input) => {
      const { totalAmount, lineItems = [] } = input.checkoutDetails;
      const lines = `${lineItems.length} line item${lineItems.length === 1 ? "" : "s"}`;
      return step(
        "CreatePaymentIntent",
        () => client.createPaymentIntent(input),
        (intent) =>
          `${totalAmount.value} ${totalAmount.currency}, ${lines}, ${input.captureStrategy} capture` +
          ` -> ${intent.status}, ${intent.buyerApprovalStatus}`,
      );
    },
    createBuyerApprovalUrl: (input) =>
      step(
        "CreateBuyerApprovalUrl",
        () => client.createBuyerApprovalUrl(input),
        (approval) => `approval widget link, expires ${approval.expiresAt}`,
      ),
    getPaymentIntent: (input) =>
      step(
        "GetPaymentIntent",
        () => client.getPaymentIntent(input),
        (intent) => `${intent.status}, ${intent.buyerApprovalStatus}`,
      ),
    initiatePaymentIntent: (input) =>
      step(
        "InitiatePaymentIntent",
        () => client.initiatePaymentIntent(input),
        () => "the buyer approved, payment started with the provider",
      ),
    authorizePaymentIntent: (input) =>
      step("AuthorizePaymentIntent", () => client.authorizePaymentIntent(input), (intent) => intent.status),
  };
}

/** An AWS exception name such as ConflictException: never an error message, which can carry request data. */
function errorName(err: unknown): string {
  const code = (err as { code?: unknown } | null)?.code;
  if (typeof code === "string") return code;
  return err instanceof Error ? err.name : "Error";
}
