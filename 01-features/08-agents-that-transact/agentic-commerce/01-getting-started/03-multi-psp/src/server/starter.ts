/**
 * The one place this demo reaches into the front-end checkout starter template.
 *
 * The demo reuses the starter template instead of forking its checkout page, its payment
 * wrapper or its payment routing. Every backend import from the starter goes through this
 * module, so the relative path to the starter's folder appears in one file only.
 *
 * Starter template: ../../../01-front-end-checkout-starter-template/
 */
export { createRequestHandler } from "../../../01-front-end-checkout-starter-template/src/server/http.js";
export { loadConfig } from "../../../01-front-end-checkout-starter-template/src/server/config/index.js";
export { createAgentCoreClient } from "../../../01-front-end-checkout-starter-template/src/server/agentcore/aws.js";
export { AgentCoreServiceError, isDefiniteRefusal } from "../../../01-front-end-checkout-starter-template/src/server/agentcore/index.js";
export { findMerchantByExactOrigin } from "../../../01-front-end-checkout-starter-template/src/server/merchant-origin-registry/index.js";
export {
  offeredPaymentMethods,
  processorForConnectorId,
} from "../../../01-front-end-checkout-starter-template/src/server/payment-routing/index.js";
export type {
  AppConfig,
  CartLine,
} from "../../../01-front-end-checkout-starter-template/src/server/config/index.js";
export type {
  AgentCoreClient,
  Money,
  PaymentIntentStatus,
} from "../../../01-front-end-checkout-starter-template/src/server/agentcore/index.js";
export type {
  PaymentMethod,
  Processor,
} from "../../../01-front-end-checkout-starter-template/src/payments/core/index.js";
