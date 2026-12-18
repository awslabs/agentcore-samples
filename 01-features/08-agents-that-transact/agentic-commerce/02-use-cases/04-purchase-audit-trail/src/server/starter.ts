/**
 * The one place this sample reaches into the front-end checkout starter template, so the relative path
 * to the starter's folder appears in one file only.
 *
 * Starter template: ../../01-getting-started/01-front-end-checkout-starter-template/ (from this sample's folder)
 */
export { createAgentCoreClient } from "../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/agentcore/aws.js";
export { createRequestHandler } from "../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/http.js";
export { loadConfig } from "../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export type { AppConfig } from "../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export type {
  ExistingIntent,
  RouteRequest,
} from "../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/routes/index.js";
