/**
 * Start the backend (put together in app.ts).
 *
 * Every browser that opens the store shares one cart and one conversation, because the starter
 * takes a single order from its config. The demo serves one shopper at a time.
 */
import { createServer } from "node:http";
import { STORE_NAME } from "./catalog.js";
import { DEFAULT_MODEL_ID } from "./agent.js";
import { createApp } from "./app.js";
import { labelsForConnector } from "./payment-methods.js";

try {
  // Settings come from the environment. A local `.env` (see env-sample.txt) is read if present.
  process.loadEnvFile();
} catch {
  // No .env: use the process environment as it is.
}

/** A request that hasn't arrived in full by then is dropped, so a stalled one can't linger. */
const REQUEST_TIMEOUT_MS = 30_000;

const { config, site, handle } = createApp();

/**
 * What the backend will do, and what is missing, without printing any secret or full ID. A method
 * whose browser-safe value is missing still shows, but its PSP's or wallet's form can't load in the
 * page.
 */
function describe(): string[] {
  const routes = Object.entries(config.connectorIdByMethod).map(([, connectorId]) => {
    const labels = labelsForConnector(config, connectorId!);
    return labels ? `${labels.method} -> ${labels.psp} connector` : "unknown connector";
  });
  const processors = new Set(Object.values(config.processorByConnectorId));
  const missing = [
    ...(processors.has("STRIPE") && !config.stripePublishableKey ? ["STRIPE_PUBLISHABLE_KEY"] : []),
    ...(processors.has("PAYPAL") && !config.paypalClientId ? ["PAYPAL_CLIENT_ID"] : []),
    ...(processors.has("AMAZON_PAY") && !config.amazonPayRegion ? ["AMAZON_PAY_REGION"] : []),
  ];
  return [
    `Agent model: ${process.env["AGENT_MODEL_ID"] ?? DEFAULT_MODEL_ID} in ${process.env["AWS_REGION"] ?? "us-east-1"}`,
    `AgentCore: ${config.paymentManagerArn ? config.region : "NOT SET (set AGENTCORE_PAYMENT_MANAGER_ARN)"}`,
    `Payment methods: ${routes.length ? routes.join(", ") : "none (set a connector ID for at least one PSP or wallet)"}`,
    ...(routes.length === 1 ? ["  One method, so the chat checks out with it and doesn't ask \"How would you like to pay?\""] : []),
    ...(missing.length ? [`NOT SET, so that PSP's or wallet's form can't load: ${missing.join(", ")}`] : []),
    `Merchant site: ${site.origin}`,
  ];
}

const server = createServer((req, res) => {
  handle(req, res).catch(() => {
    if (res.headersSent) {
      res.end();
      return;
    }
    res.statusCode = 500;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ error: "INTERNAL" }));
  });
});
server.requestTimeout = REQUEST_TIMEOUT_MS;

// Loopback only: the backend is reached through the Vite dev server on the same machine.
server.listen(config.port, "127.0.0.1", () => {
  console.log(`${STORE_NAME} backend listening on 127.0.0.1:${config.port}`);
  for (const line of describe()) console.log(`  ${line}`);
});
