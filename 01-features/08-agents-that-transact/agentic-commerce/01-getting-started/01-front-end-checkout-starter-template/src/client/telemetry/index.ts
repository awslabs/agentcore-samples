/**
 * Client telemetry. Merchant-owned, capability-free.
 *
 * We log only stable, non-sensitive fields: the approval outcome or error code, the processor,
 * and the payment interaction event type. We never log Buyer Approval URLs, PaymentIntent ids,
 * bootstrap payloads, or raw provider errors. The Buyer Approval SDK emits no events of its own,
 * so a failure before the widget is reached is visible only here.
 */
import type { PaymentInteractionEvent } from "../../payments/core/index.js";

type TelemetryRecord = {
  source: "buyer-approval" | "payment-interaction";
  type: string;
  status?: string;
  code?: string;
  processor?: string;
};

export type BuyerApprovalTelemetryEvent =
  | { type: "OUTCOME"; status: "CONFIRMED" | "REJECTED" | "EXPIRED" }
  | { type: "ERROR"; code: string }
  | { type: "ABORTED" };

function emit(record: TelemetryRecord): void {
  // A real app would forward this to its analytics sink. The console keeps the sample simple.
  console.info("[checkout telemetry]", record);
}

export function recordBuyerApprovalEvent(event: BuyerApprovalTelemetryEvent): void {
  emit({
    source: "buyer-approval",
    type: event.type,
    ...(event.type === "OUTCOME" ? { status: event.status } : {}),
    ...(event.type === "ERROR" ? { code: event.code } : {}),
  });
}

export function recordPaymentInteractionEvent(processor: string, event: PaymentInteractionEvent): void {
  emit({
    source: "payment-interaction",
    type: event.type,
    processor,
    ...(event.type === "ERROR" ? { code: event.error.code } : {}),
  });
}
