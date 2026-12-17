/**
 * The demo's own HTTP routes, handled before the starter template's routes:
 *
 *   GET  /api/store           the store's name, its products and example requests
 *   GET  /api/chat            the transcript and the cart, so the page can show them again after a reload
 *   POST /api/chat            run the shopping agent on the shopper's message
 *   POST /api/chat/checkout   the cart card's "Check out" button: open a checkout card without the model
 *   POST /api/chat/reset      start a new conversation with an empty cart; cancels any intent
 *                             that was never initiated
 *   GET  /api/activity        "Behind the scenes": the redacted record of the payment path
 *
 * Every other request goes to the starter unchanged, including POST /api/checkout: the starter
 * reads the shopper's cart through `getOrder` (see app.ts), routes the buyer's payment method to
 * its connector, and creates the payment intent.
 *
 * The routes that change state, or spend model tokens on the server's AWS credentials, get the
 * check the starter applies to its own: the request's Origin must exactly match the merchant
 * site. They also require a JSON body, which a page on another site can't send without a CORS
 * preflight that this server never approves. The two reads that show the shopper's conversation
 * and the payment activity answer only the merchant's own page (see `readByMerchantPage`).
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import { CATALOG, STORE_NAME } from "./catalog.js";
import { Cart, orderKey } from "./cart.js";
import type { ActivityLog, RecordingClient } from "./activity.js";
import { runShoppingAgent, type RunAgent } from "./agent.js";
import { METHOD_LABELS, offeredMethodLabels } from "./payment-methods.js";
import { methodNamedByBuyer } from "./buyer-method.js";
import type { Transcript } from "./transcript.js";
import { findMerchantByExactOrigin, offeredPaymentMethods, type AppConfig } from "./starter.js";

const MAX_BODY_BYTES = 16 * 1024;
export const MAX_MESSAGE_CHARS = 500;

/** Requests the chat page offers as chips. Display only: the shopper can type anything. */
export const EXAMPLE_REQUESTS = [
  "I'm starting pour-over at home. Set me up for under $80.",
  "Two ceramic mugs and a bag of house blend, please.",
  "Swap the mug for a cheaper one.",
  "That's everything. I'm ready to pay.",
];

export type RequestHandler = (req: IncomingMessage, res: ServerResponse) => Promise<void> | void;

export type ChatDeps = {
  config: AppConfig;
  /** The shopper's cart. The agent route replaces its contents. */
  cart: Cart;
  transcript: Transcript;
  activity: ActivityLog;
  /** The recorded AgentCore client the starter's routes use. A reset cancels its open intents. */
  agentCore: Pick<RecordingClient, "cancelOpenIntents">;
  /** The starter template's request handler, for everything this module doesn't answer. */
  starter: RequestHandler;
  /** Called at the start of a reset, before the conversation is cleared and open intents cancelled. */
  onReset?: () => void;
  /** Defaults to the Strands agent. Tests pass a fake. */
  runAgent?: RunAgent;
};

/** What the chat page shows about the store. */
function storeView() {
  return {
    store: { name: STORE_NAME },
    products: CATALOG.map((product) => ({
      sku: product.sku,
      name: product.name,
      description: product.description,
      price: product.unitPrice,
    })),
    examples: EXAMPLE_REQUESTS,
  };
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
  res.setHeader("Cache-Control", "no-store");
  res.end(JSON.stringify(body));
}

class BodyTooLarge extends Error {}
class InvalidJson extends Error {}

async function readJsonBody(req: IncomingMessage): Promise<unknown> {
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) throw new BodyTooLarge();
  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of req) {
    const buffer = chunk as Buffer;
    total += buffer.length;
    if (total > MAX_BODY_BYTES) throw new BodyTooLarge();
    chunks.push(buffer);
  }
  if (chunks.length === 0) return undefined;
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    throw new InvalidJson();
  }
}

function isJsonRequest(req: IncomingMessage): boolean {
  const type = req.headers["content-type"]?.split(";")[0]?.trim().toLowerCase();
  return type === "application/json";
}

/**
 * Handles the demo's routes and passes everything else to the starter. It reads a request body
 * only on its own POST routes, so requests it passes on reach the starter untouched.
 */
export function createChatHandler(deps: ChatDeps) {
  const { config, cart, transcript, activity, agentCore, starter, onReset, runAgent = runShoppingAgent } = deps;
  /** One agent run at a time: each run reads and replaces the one cart and transcript. */
  let agentRunning = false;
  /**
   * POST /api/checkout requests still being handled. A reset waits for them (409).
   * shortcut: a CreatePaymentIntent call that never settles keeps this above 0, so every reset is
   * refused until the backend restarts (the starter's AWS client sets no request timeout). A real
   * backend would put a timeout on its AgentCore calls.
   */
  let checkoutsInFlight = 0;

  const fromMerchant = (req: IncomingMessage) => findMerchantByExactOrigin(config, req.headers["origin"]) !== undefined;

  /**
   * A read that shows the shopper's conversation or the payment activity. A browser sends no
   * Origin header on a same-origin GET, so the page's own request is recognized by
   * `Sec-Fetch-Site: same-origin` instead. A request from another site carries its Origin or a
   * different Sec-Fetch-Site, and is refused.
   */
  const readByMerchantPage = (req: IncomingMessage) =>
    req.headers["origin"] === undefined ? req.headers["sec-fetch-site"] === "same-origin" : fromMerchant(req);

  const chatView = () => ({ entries: transcript.entries(), order: cart.getOrder() });

  /**
   * The checks every state-changing chat route shares: the merchant's origin, a JSON body of at
   * most 16 KB. Answers the request and returns undefined when one fails.
   */
  async function readChatRequest(req: IncomingMessage, res: ServerResponse): Promise<{ body: unknown } | undefined> {
    if (!fromMerchant(req)) {
      sendJson(res, 404, { error: "NOT_FOUND" });
      return undefined;
    }
    if (!isJsonRequest(req)) {
      sendJson(res, 415, { error: "UNSUPPORTED_MEDIA_TYPE" });
      return undefined;
    }
    try {
      return { body: await readJsonBody(req) };
    } catch (err) {
      if (err instanceof BodyTooLarge) {
        res.setHeader("Connection", "close");
        sendJson(res, 413, { error: "PAYLOAD_TOO_LARGE" });
      } else {
        sendJson(res, 400, { error: "INVALID_JSON" });
      }
      return undefined;
    }
  }

  async function chat(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const read = await readChatRequest(req, res);
    if (!read) return;
    const raw = (read.body as { message?: unknown } | undefined)?.message;
    const message = typeof raw === "string" ? raw.trim() : "";
    if (!message) return sendJson(res, 400, { error: "MESSAGE_REQUIRED" });
    if (message.length > MAX_MESSAGE_CHARS) return sendJson(res, 400, { error: "MESSAGE_TOO_LONG" });
    if (agentRunning) return sendJson(res, 409, { error: "AGENT_BUSY" });

    agentRunning = true;
    try {
      const revision = cart.revision;
      const before = orderKey(cart.getOrder());
      const working = cart.copy();
      const paymentMethods = offeredMethodLabels(config);
      // A method the buyer named in their own words ("pay with PayPal"). It only preselects that
      // option on the checkout card; the model never chooses it (see buyer-method.ts). The agent
      // hears of it only from offer_payment_methods, whose card always selects it (see below).
      const named = methodNamedByBuyer(message, offeredPaymentMethods(config));
      const buyerChoice = named ?? transcript.preferredMethod();
      let outcome;
      try {
        outcome = await runAgent({
          prompt: message,
          history: transcript.history(),
          cart: working,
          paymentMethods,
          ...(buyerChoice ? { buyerChoice: METHOD_LABELS[buyerChoice] } : {}),
        });
      } catch (err) {
        // Log only the error's name: a model error message can echo the shopper's request.
        console.error(`agent run failed: ${err instanceof Error ? err.name : "Error"}`);
        console.error("  If this repeats, check AGENT_MODEL_ID, AWS_REGION, and that these credentials can invoke the model (see the README).");
        return sendJson(res, 502, { error: "AGENT_FAILED" });
      }
      // The cart changed while the agent was running, for example a payment completed and emptied
      // it. The run worked on the old cart, so its changes are dropped rather than undo that.
      if (cart.revision !== revision) return sendJson(res, 409, { error: "CART_CHANGED" });

      // The new cart replaces the old one in one step, once the run has finished.
      const cartChanged = orderKey(working.getOrder()) !== before;
      cart.replaceWith(working);
      const choiceChanged = named !== undefined && transcript.setPreferredMethod(named);
      const offered = outcome.offerPayment && !cart.isEmpty();
      // A method the buyer named shows on a card even when the model didn't offer payment, so the
      // page always matches what the buyer asked for. With this, an open card always selects the
      // buyer's latest named method, which is what offer_payment_methods tells the agent.
      const showCard = (outcome.offerPayment || named !== undefined) && !cart.isEmpty();
      transcript.addTurn({
        shopper: message,
        reply: outcome.reply,
        ...(cartChanged ? { order: cart.getOrder() } : {}),
        cartChanged,
        // A card that is still open stays, so a payment in progress isn't interrupted, unless the
        // cart changed under it or the buyer just named a different method. A replaced card's
        // intent is cancelled when the next checkout starts (see shared-runtime.ts), or by a reset.
        offerCheckout: showCard && (cartChanged || choiceChanged || !transcript.hasOpenCheckout()),
      });
      if (offered) activity.record({ actor: "agent", operation: "offer_payment_methods", methods: paymentMethods, outcome: "ok" });
      sendJson(res, 200, chatView());
    } finally {
      agentRunning = false;
    }
  }

  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const pathname = new URL(req.url ?? "/", "http://localhost").pathname;

    if (req.method === "GET" && pathname === "/api/store") return sendJson(res, 200, storeView());

    if (req.method === "GET" && pathname === "/api/chat") {
      return readByMerchantPage(req) ? sendJson(res, 200, chatView()) : sendJson(res, 404, { error: "NOT_FOUND" });
    }

    if (req.method === "GET" && pathname === "/api/activity") {
      return readByMerchantPage(req)
        ? sendJson(res, 200, { entries: activity.list() })
        : sendJson(res, 404, { error: "NOT_FOUND" });
    }

    if (req.method === "POST" && pathname === "/api/chat") return chat(req, res);

    if (req.method === "POST" && pathname === "/api/chat/checkout") {
      if (!(await readChatRequest(req, res))) return;
      if (cart.isEmpty()) return sendJson(res, 409, { error: "CART_EMPTY" });
      if (!transcript.hasOpenCheckout()) transcript.openCheckout();
      return sendJson(res, 200, chatView());
    }

    if (req.method === "POST" && pathname === "/api/chat/reset") {
      if (!(await readChatRequest(req, res))) return;
      if (agentRunning) return sendJson(res, 409, { error: "AGENT_BUSY" });
      // A checkout still creating its intent would be missed by the cancels below.
      if (checkoutsInFlight > 0) return sendJson(res, 409, { error: "CHECKOUT_IN_PROGRESS" });
      // The page drops the checkout card with the conversation, so an intent whose PSP or wallet
      // step never started would be left open: cancel those, and show the cancels in the activity.
      // The cart is emptied first, so a checkout that arrives meanwhile gets 409 CART_EMPTY.
      onReset?.();
      activity.clear();
      transcript.clear();
      cart.replaceWith(new Cart());
      await agentCore.cancelOpenIntents();
      return sendJson(res, 200, chatView());
    }

    if (req.method === "POST" && pathname === "/api/checkout") {
      checkoutsInFlight += 1;
      try {
        await starter(req, res);
      } finally {
        checkoutsInFlight -= 1;
      }
      return;
    }

    await starter(req, res);
  };
}
