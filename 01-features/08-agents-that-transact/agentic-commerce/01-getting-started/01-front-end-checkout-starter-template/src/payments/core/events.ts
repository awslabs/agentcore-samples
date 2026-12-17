import type { PaymentInteractionEvent } from "./types.js";

/**
 * Reduce an event to exactly the fields the contract allows.
 *
 * An adapter is trusted to map its provider errors, but the wrapper still passes every event
 * through here so an adapter cannot accidentally leak an extra field (a raw provider object,
 * a buyer detail) to merchant telemetry. Adding a field to `PaymentInteractionEvent` without
 * copying it here means it never reaches the merchant, which is the safe default.
 */
export function sanitizeEvent(event: PaymentInteractionEvent): PaymentInteractionEvent {
  if (event.type === "ERROR") {
    return { type: "ERROR", error: { code: event.error.code, message: event.error.message } };
  }
  return { type: event.type };
}

/**
 * Wrap a merchant `onEvent` so a callback that throws can never break a payment flow, and so
 * every event is sanitized first. Telemetry is best-effort; the buyer's checkout is not.
 */
export function createSafeEmitter(
  onEvent: (event: PaymentInteractionEvent) => void,
): (event: PaymentInteractionEvent) => void {
  return (event) => {
    const safe = sanitizeEvent(event);
    try {
      onEvent(safe);
    } catch {
      // Intentionally ignored: a merchant telemetry callback must not fail the checkout.
    }
  };
}
