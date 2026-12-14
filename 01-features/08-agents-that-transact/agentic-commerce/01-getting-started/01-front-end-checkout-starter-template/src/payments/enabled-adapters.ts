/**
 * The one explicit place that wires providers into the wrapper.
 *
 * To remove a provider from the sample: delete its line below and delete its folder under
 * `payments/`, its dependency, its env vars, its README section, and its test. No wrapper-core
 * file changes. To add a provider: write an adapter and add one line here.
 *
 */
import { createPaymentWrapper, type PaymentAdapter, type PaymentWrapper } from "./core/index.js";
import { stripePaymentAdapter } from "./stripe/index.js";
import { paypalPaymentAdapter } from "./paypal/index.js";
import { amazonPayPaymentAdapter } from "./amazon-pay/index.js";

export const enabledAdapters: readonly PaymentAdapter[] = [
  stripePaymentAdapter,
  paypalPaymentAdapter,
  amazonPayPaymentAdapter,
];

/** Construct a wrapper with the production adapters registered. */
export function createConfiguredWrapper(): PaymentWrapper {
  const wrapper = createPaymentWrapper();
  for (const adapter of enabledAdapters) {
    wrapper.register(adapter);
  }
  return wrapper;
}
