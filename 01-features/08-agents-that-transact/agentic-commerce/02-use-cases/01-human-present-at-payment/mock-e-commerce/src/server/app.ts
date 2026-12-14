/**
 * The backend: the starter template's checkout routes, with the demo's agent route in front.
 *
 * This is where the agent's cart meets AgentCore Payments. When the buyer checks out, the starter
 * calls `getOrder` and sends that order to CreatePaymentIntent. The AgentCore client is wrapped so
 * that each AgentCore Payments call is printed as it happens (see payment-steps.ts).
 *
 * main.ts starts it. The tests build it with a fake AgentCore client and a fake agent, so they
 * run the starter's real checkout routes against the demo's real configuration.
 */
import { STORE_NAME } from "../store.js";
import { runShoppingAgent } from "./agent.js";
import { Cart } from "./cart.js";
import { withPaymentSteps } from "./payment-steps.js";
import { createShopHandler, type RunAgent } from "./shop-routes.js";
import {
  createAgentCoreClient,
  createRequestHandler,
  loadConfig,
  type AgentCoreClient,
  type AppConfig,
} from "./starter.js";

export type AppOptions = {
  /** Defaults to process.env. */
  env?: NodeJS.ProcessEnv;
  /** Defaults to the AWS SDK client the starter creates. */
  agentCore?: AgentCoreClient;
  /** Defaults to the Strands agent. */
  runAgent?: RunAgent;
  /** Where the payment steps are printed. Defaults to console.log. */
  log?: (line: string) => void;
};

export function createApp(options: AppOptions = {}) {
  const base = loadConfig(options.env);
  const site = base.merchants[0];
  if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");
  // One site, under the store's name, which AgentCore shows the buyer in the approval widget.
  const config: AppConfig = { ...base, merchants: [{ ...site, displayName: STORE_NAME }] };

  // The shopper's cart. Every browser that opens the store shares it: one shopper at a time.
  const shopper = { cart: new Cart() };

  const agentCore = withPaymentSteps(options.agentCore ?? createAgentCoreClient(config), options.log);
  // At checkout, the starter charges the agent's cart.
  const starter = createRequestHandler(config, agentCore, { getOrder: () => shopper.cart.getOrder() });

  const handle = createShopHandler({
    config,
    runAgent: options.runAgent ?? runShoppingAgent,
    setCart: (cart) => {
      shopper.cart = cart;
    },
    starter,
  });
  return { config, site, shopper, handle };
}
