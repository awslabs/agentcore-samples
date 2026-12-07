/**
 * The merchant's payment routing. AgentCore needs the connector (the PSP) before it creates the
 * PaymentIntent, so the merchant chooses it, in one of the design's two flows:
 *
 *   - One PSP (use case 1): every method maps to the same connector, so checkout starts as soon
 *     as the buyer confirms the cart, and the PSP's widget offers all of its methods.
 *   - Several PSPs (use case 2): the buyer picks a method first, and its connector is used.
 *
 * It also answers which browser adapter a connector needs. Buyer Approval V1 does not model the
 * payment method. The browser may name a method, but only a method this config maps is ever
 * used, and the connector id itself never leaves the server.
 */
import type { PaymentMethod, Processor } from "../../payments/core/index.js";
import type { AppConfig } from "../config/index.js";

const PAYMENT_METHODS: readonly PaymentMethod[] = ["CARD", "PAYPAL", "AMAZON_PAY"];

export function isPaymentMethod(value: unknown): value is PaymentMethod {
  return typeof value === "string" && PAYMENT_METHODS.includes(value as PaymentMethod);
}

/** The methods the picker offers, in configured order. */
export function offeredPaymentMethods(config: AppConfig): PaymentMethod[] {
  return (Object.keys(config.connectorIdByMethod) as PaymentMethod[]).filter(
    (method) => isPaymentMethod(method) && config.connectorIdByMethod[method] !== undefined,
  );
}

/** The one connector of a single-PSP merchant, or undefined when the buyer must pick a method. */
export function singleConnectorId(config: AppConfig): string | undefined {
  const ids = new Set(Object.values(config.connectorIdByMethod));
  return ids.size === 1 ? ids.values().next().value : undefined;
}

/**
 * The route for a new checkout: by the buyer's method when they picked one, or the merchant's
 * only connector when they did not.
 */
export function routeForCheckout(
  config: AppConfig,
  method: unknown,
): { paymentMethod?: PaymentMethod; paymentConnectorId: string } | undefined {
  if (method != null) return routeForMethod(config, method);
  const paymentConnectorId = singleConnectorId(config);
  return paymentConnectorId === undefined ? undefined : { paymentConnectorId };
}

export function routeForMethod(
  config: AppConfig,
  method: unknown,
): { paymentMethod: PaymentMethod; paymentConnectorId: string } | undefined {
  if (!isPaymentMethod(method)) return undefined;
  const paymentConnectorId = config.connectorIdByMethod[method];
  return paymentConnectorId === undefined ? undefined : { paymentMethod: method, paymentConnectorId };
}

export function processorForConnectorId(config: AppConfig, connectorId: string): Processor | undefined {
  return Object.hasOwn(config.processorByConnectorId, connectorId)
    ? config.processorByConnectorId[connectorId]
    : undefined;
}
