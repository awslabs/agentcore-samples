/**
 * The backend, put together: the starter template's checkout routes, with the demo's chat routes
 * in front, and three things the demo gives the starter:
 *
 *   - the store's name, which AgentCore shows in the buyer approval;
 *   - the order to charge: the shopper's cart, which the starter reads through `getOrder`;
 *   - an AgentCore client wrapped so every call is recorded for the activity panel, and the
 *     status AuthorizePaymentIntent returns is added to the chat (see activity.ts).
 *
 * The payment routing itself is the starter's: the buyer's method picks the connector, and a new
 * checkout cancels the buyer's previous intent. main.ts starts the backend. The tests build it
 * with a fake AgentCore client and a fake agent, so they run the starter's real checkout routes
 * against the demo's real configuration.
 */
import { createAgentCoreClient, createRequestHandler, loadConfig, type AgentCoreClient, type AppConfig } from "./starter.js";
import { STORE_NAME } from "./catalog.js";
import { Cart, orderKey } from "./cart.js";
import { ActivityLog, recordAgentCoreCalls } from "./activity.js";
import { Transcript } from "./transcript.js";
import { createChatHandler } from "./chat-routes.js";
import type { RunAgent } from "./agent.js";

export type AppOptions = {
  /** Defaults to process.env. */
  env?: NodeJS.ProcessEnv;
  /** Defaults to the AWS SDK client the starter creates. */
  agentCore?: AgentCoreClient;
  /** Defaults to the Strands agent. */
  runAgent?: RunAgent;
};

/**
 * Statuses after which the order is placed: the buyer has paid or the funds are held. The starter
 * treats these statuses as paid, and so does the chat.
 */
const PAID = new Set(["AUTHORIZED", "PARTIALLY_CAPTURED", "CAPTURED"]);

export function createApp(options: AppOptions = {}) {
  const cart = new Cart();
  const transcript = new Transcript();
  const activity = new ActivityLog();

  const env = options.env ?? process.env;
  const base = loadConfig({
    ...env,
    // Vite's default origin is 127.0.0.1 (Amazon Pay rejects localhost), so the backend must use
    // the same default or chat requests from the dev page get 404 NOT_FOUND.
    MERCHANT_A_ORIGIN: env.MERCHANT_A_ORIGIN || "https://127.0.0.1:5173",
  });
  const site = base.merchants[0];
  if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");

  const config: AppConfig = {
    ...base,
    // One site, under the store's name. AgentCore shows this name in the buyer approval.
    merchants: [{ ...site, displayName: STORE_NAME }],
  };

  /** Bumped on each reset, so a payment from an earlier conversation can't change this one. */
  const conversation = { generation: 0 };

  const agentCore = recordAgentCoreCalls(options.agentCore ?? createAgentCoreClient(config), {
    log: activity,
    config,
    generation: () => conversation.generation,
    onAuthorized({ method, status, orderKey: paidOrder, generation }) {
      // An intent from before a reset belongs to a conversation the shopper has left. Its payment
      // is real, but it must not mark the new conversation's card paid or empty its cart.
      if (generation !== conversation.generation) return;
      transcript.addPayment({ method, status });
      if (!PAID.has(status)) return;
      // The order is placed, so the shopper starts again with an empty cart and the open card closes
      // as paid, unless the cart has changed since this checkout began: then the open card is for
      // the new cart, which is still unpaid.
      if (paidOrder !== undefined && paidOrder === orderKey(cart.getOrder())) {
        transcript.closeOpenCheckouts("paid");
        cart.replaceWith(new Cart());
      }
    },
  });

  const handle = createChatHandler({
    config,
    cart,
    transcript,
    activity,
    agentCore,
    // The starter reads the shopper's cart once per request. A checkout charges, and shows, that
    // one copy even if the agent changes the cart meanwhile; an empty cart gets 409 CART_EMPTY.
    starter: createRequestHandler(config, agentCore, { getOrder: () => cart.getOrder() }),
    onReset: () => {
      conversation.generation += 1;
    },
    ...(options.runAgent ? { runAgent: options.runAgent } : {}),
  });

  return { config, site, cart, transcript, activity, handle };
}
