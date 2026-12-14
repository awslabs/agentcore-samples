/**
 * The one place this demo reaches into the front-end checkout starter template.
 *
 * The starter's checkout takes an instant payment while the buyer is at the screen. This demo
 * saves the buyer's card and charges it later, which the starter's checkout doesn't do, so it
 * makes those AgentCore calls itself. It still reuses the starter's configuration and its
 * exact-origin check, and it loads the AgentCore client from the starter's folder, where the
 * starter's README installs it. Every such reach goes through this module, so the relative path to
 * the starter's folder appears in one file only.
 *
 * Starter template: ../../../../../01-getting-started/01-front-end-checkout-starter-template/
 */
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

export { loadConfig } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export { findMerchantByExactOrigin } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/merchant-origin-registry/index.js";
export type { AppConfig } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/config/index.js";
export type { Money } from "../../../../../01-getting-started/01-front-end-checkout-starter-template/src/server/agentcore/index.js";

const STARTER_PACKAGE_JSON = new URL(
  "../../../../../01-getting-started/01-front-end-checkout-starter-template/package.json",
  import.meta.url,
);

const SDK_MODULE = "@aws-sdk/client-bedrock-agentcore";

/** The AWS SDK client for AgentCore, as this demo uses it. */
export type AgentCoreSdk = { send(operation: string, input: object): Promise<Record<string, unknown>> };

/**
 * Load the AgentCore client from the starter's folder, on first use, so the demo's tests run
 * without it. Throws a clear error if it isn't installed there.
 */
export async function loadAgentCoreSdk(region: string): Promise<AgentCoreSdk> {
  let resolved: string;
  try {
    resolved = createRequire(STARTER_PACKAGE_JSON).resolve(SDK_MODULE);
  } catch {
    throw new Error(`${SDK_MODULE} isn't installed in the starter template's folder. Install it as the starter's README describes.`);
  }
  const sdk = (await import(pathToFileURL(resolved).href)) as Record<string, any>;
  const client = new sdk["BedrockAgentCoreClient"]({ region });
  return { send: (operation, input) => client.send(new sdk[`${operation}Command`](input)) };
}
