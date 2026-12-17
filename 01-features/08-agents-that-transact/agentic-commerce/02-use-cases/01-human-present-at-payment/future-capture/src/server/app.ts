/**
 * The backend, put together: the starter template's checkout routes, with the demo's routes in
 * front; the store's name, the order's cart and the FUTURE capture strategy as the starter's
 * settings; and the starter's AgentCore client wrapped so every payment is tied to the order.
 *
 * main.ts starts it. The tests build it with a fake AgentCore, a fake agent and a clock they move,
 * so they run the starter's real checkout routes against the demo's real configuration.
 */
import { createAgentCoreClient, createRequestHandler, loadConfig, type AgentCoreClient, type AppConfig } from "./starter.js";
import { Catalog, STORE_NAME } from "./catalog.js";
import { createAgentCorePayments, type LaterPayments } from "./payments.js";
import { OrderDesk } from "./orders.js";
import { CheckoutOrder } from "./checkout-order.js";
import { guardOrders } from "./payment-guard.js";
import { createShoppingAgent, type RunAgent } from "./agent.js";
import { createHandler } from "./routes.js";

export const DEFAULT_WAIT_MINUTES = 60;

export type AppOptions = {
  /** Defaults to process.env. */
  env?: NodeJS.ProcessEnv;
  /** The client the starter's checkout uses. Defaults to the AWS SDK client the starter creates. */
  agentCore?: AgentCoreClient;
  /** The capture and release calls. Defaults to the AWS SDK client, loaded from the starter's folder. */
  payments?: LaterPayments;
  /** Defaults to the Strands agent. */
  runAgent?: RunAgent;
  /** Milliseconds since the epoch. Defaults to Date.now. */
  now?: () => number;
};

/** WAIT_MINUTES: a whole number of minutes from 1 to 1440 (a day). */
export function readWaitMinutes(env: NodeJS.ProcessEnv): number {
  const raw = env["WAIT_MINUTES"];
  if (raw === undefined || raw.trim() === "") return DEFAULT_WAIT_MINUTES;
  const minutes = Number(raw);
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
    throw new Error("WAIT_MINUTES must be a whole number of minutes from 1 to 1440");
  }
  return minutes;
}

export function createApp(options: AppOptions = {}) {
  const env = options.env ?? process.env;
  // The demo is tested with Stripe connectors, so the checkout offers only Stripe, whatever else
  // is configured.
  const base = loadConfig({
    ...env,
    PAYPAL_PAYMENT_CONNECTOR_ID: "",
    AMAZON_PAY_PAYMENT_CONNECTOR_ID: "",
  });
  const site = base.merchants[0];
  if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");

  const catalog = new Catalog();
  const desk = new OrderDesk({
    payments: options.payments ?? createAgentCorePayments({ paymentManagerArn: base.paymentManagerArn, region: base.region }),
    catalog,
    waitMinutes: readWaitMinutes(env),
    ...(options.now ? { now: options.now } : {}),
  });
  const checkouts = new CheckoutOrder(desk);

  const config: AppConfig = {
    ...base,
    // One site, under the store's name. AgentCore shows this name in the buyer approval.
    merchants: [{ ...site, displayName: STORE_NAME }],
    // Authorize now, capture later: the buyer's payment is held, not charged.
    captureStrategy: "FUTURE",
    // The starter reads the cart while it handles a checkout. In a checkout request this is the
    // cart of the order that request took (see checkout-order.ts); elsewhere it's the current order's.
    get order() {
      return checkouts.cart();
    },
  };

  const agentCore = guardOrders(options.agentCore ?? createAgentCoreClient(config), desk, checkouts);

  const handle = createHandler({
    config,
    catalog,
    desk,
    checkouts,
    starter: createRequestHandler(config, agentCore),
    runAgent: options.runAgent ?? createShoppingAgent(catalog, desk),
  });

  return { config, site, catalog, desk, handle };
}
