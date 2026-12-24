/**
 * The one place this demo reaches into the front-end checkout starter template.
 *
 * The use cases reuse the starter template instead of forking its checkout page or payment
 * wrapper. This demo imports the starter's backend code directly, and every such import goes
 * through this module, so the relative path to the starter's folder appears in one file only.
 *
 * Starter template: ../../../../../01-getting-started/01-front-end-checkout-starter-template/
 */
export { createRequestHandler } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/http.js";
export { loadConfig } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export { createAgentCoreClient } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/agentcore/aws.js";
export { findMerchantByExactOrigin } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/merchant-origin-registry/index.js";
export { AgentCoreServiceError } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/agentcore/index.js";
export type {
  AppConfig,
  CartLine,
} from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export type {
  AgentCoreClient,
  Money,
  PaymentIntentStatus,
} from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/agentcore/index.js";
