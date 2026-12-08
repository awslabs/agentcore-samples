/**
 * How the demo names payment methods, PSPs and wallets.
 *
 * The buyer chooses a method (credit or debit card, PayPal, Amazon Pay), never a PSP or wallet. The merchant's
 * routing in the starter template maps the method to the connector set up for it: Card to the Stripe
 * connector, PayPal to the PayPal connector, Amazon Pay to the Amazon Pay connector. AgentCore
 * itself has no feature that spans PSPs and wallets: each payment intent is created on one connector.
 */
import { offeredPaymentMethods, processorForConnectorId, type AppConfig, type PaymentMethod, type Processor } from "./starter.js";

export type MethodLabel = "Credit / debit card" | "PayPal" | "Amazon Pay";
export type PspLabel = "Stripe" | "PayPal" | "Amazon Pay";

/** The same labels the starter's checkout shows on "How would you like to pay?". */
export const METHOD_LABELS: Record<PaymentMethod, MethodLabel> = {
  CARD: "Credit / debit card",
  PAYPAL: "PayPal",
  AMAZON_PAY: "Amazon Pay",
};

const PROCESSOR_LABELS: Record<Processor, { method: MethodLabel; psp: PspLabel }> = {
  STRIPE: { method: "Credit / debit card", psp: "Stripe" },
  PAYPAL: { method: "PayPal", psp: "PayPal" },
  AMAZON_PAY: { method: "Amazon Pay", psp: "Amazon Pay" },
};

/**
 * The methods the merchant offers, as the buyer sees them: exactly the methods
 * `GET /api/payment-methods` returns, in the same order. A method is offered only when its
 * connector is configured.
 */
export function offeredMethodLabels(config: AppConfig): MethodLabel[] {
  return offeredPaymentMethods(config).map((method) => METHOD_LABELS[method]);
}

/** The method and PSP or wallet a connector serves, from the merchant's configuration. */
export function labelsForConnector(config: AppConfig, connectorId: string): { method: MethodLabel; psp: PspLabel } | undefined {
  const processor = processorForConnectorId(config, connectorId);
  return processor ? PROCESSOR_LABELS[processor] : undefined;
}
