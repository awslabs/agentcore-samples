/**
 * The backend: the starter template's checkout routes, paying the intent controlled commerce's D1 created.
 *
 * `getExistingIntent` hands the starter that intent and its buyer, and `getOrder` the cart it was
 * created for, so the starter checks the intent, shows its amount, gets the buyer's approval, and then
 * initiates and authorizes the payment. Nothing here creates a payment intent.
 */
import { createServer } from "node:http";
import { controlledCommerceDir, NoPurchase, readLastPurchase } from "./last-purchase.js";
import { createRequestHandler, loadConfig, type AppConfig } from "./starter.js";

try {
  // Settings come from the environment. A local `.env` (see env-sample.txt) is read if present.
  process.loadEnvFile();
} catch {
  // No .env: use the process environment as it is.
}

/** A request that hasn't arrived in full by then is dropped, so a stalled one can't linger. */
const REQUEST_TIMEOUT_MS = 30_000;
const NO_PURCHASE = { status: 409, json: { error: "NO_PURCHASE" } };

const base = loadConfig();
const site = base.merchants[0];
if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");
// One site, under controlled commerce's merchant name (payments.merchant_name), as on the intent.
const config: AppConfig = {
  ...base,
  merchants: [{ ...site, displayName: process.env["MERCHANT_NAME"] || "AnyCompany Outfitters" }],
};
const dir = controlledCommerceDir();

function lastPurchase() {
  try {
    return readLastPurchase(dir);
  } catch (err) {
    if (err instanceof NoPurchase) {
      console.error(`No purchase to pay: ${err.message}. Run ./run.sh D1 in controlled commerce first.`);
      throw NO_PURCHASE;
    }
    throw err;
  }
}

const handle = createRequestHandler(config, undefined, {
  getOrder: () => lastPurchase().order,
  getExistingIntent: () => lastPurchase().intent,
});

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
  console.log(`Purchase audit trail backend listening on 127.0.0.1:${config.port}`);
  console.log(`  AgentCore: ${config.paymentManagerArn ? config.region : "not set (set AGENTCORE_PAYMENT_MANAGER_ARN)"}`);
  console.log(`  Paying the intent from: ${dir}/state/last-run.json (scenario D1)`);
});
