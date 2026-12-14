/**
 * The backend, put together: the shop, the watch desk on top of AgentCore Payments, the agent,
 * and the routes. main.ts starts it. The tests build it with a fake AgentCore, a fake agent and a
 * clock they move.
 */
import { loadConfig } from "./starter.js";
import { Catalog, STORE_NAME } from "./catalog.js";
import { createAgentCorePayments, type DeferredPayments } from "./payments.js";
import { WatchDesk } from "./watches.js";
import { createShoppingAgent, type RunAgent } from "./agent.js";
import { createHandler } from "./routes.js";

export const DEFAULT_WATCH_MINUTES = 60;

export type AppOptions = {
  /** Defaults to process.env. */
  env?: NodeJS.ProcessEnv;
  /** Defaults to the AWS SDK client, loaded from the starter template's folder. */
  payments?: DeferredPayments;
  /** Defaults to the Strands agent. */
  runAgent?: RunAgent;
  /** Milliseconds since the epoch. Defaults to Date.now. */
  now?: () => number;
};

/** WATCH_MINUTES: a whole number of minutes from 1 to 1440. */
export function readWatchMinutes(env: NodeJS.ProcessEnv): number {
  const raw = env["WATCH_MINUTES"];
  if (raw === undefined || raw.trim() === "") return DEFAULT_WATCH_MINUTES;
  const minutes = Number(raw);
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
    throw new Error("WATCH_MINUTES must be a whole number of minutes from 1 to 1440");
  }
  return minutes;
}

export function createApp(options: AppOptions = {}) {
  const env = options.env ?? process.env;
  const base = loadConfig(env);
  const site = base.merchants[0];
  if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");
  // One site, under the store's name. The approval widget shows it.
  const config = { ...base, merchants: [{ ...site, displayName: STORE_NAME }] };

  const catalog = new Catalog();
  const payments =
    options.payments ??
    createAgentCorePayments({
      paymentManagerArn: config.paymentManagerArn,
      region: config.region,
      // Saving a card for later is for Stripe connectors only.
      paymentConnectorId: env["STRIPE_PAYMENT_CONNECTOR_ID"] ?? "",
      merchant: { name: STORE_NAME, website: site.origin },
    });
  const desk = new WatchDesk({
    payments,
    catalog,
    watchMinutes: readWatchMinutes(env),
    origin: site.origin,
    ...(options.now ? { now: options.now } : {}),
  });
  const handle = createHandler({ config, catalog, desk, runAgent: options.runAgent ?? createShoppingAgent(catalog, desk) });
  return { config, site, catalog, desk, handle };
}
