/**
 * The demo's own HTTP routes, handled before the starter template's routes:
 *
 *   GET  /api/shop                the store's name, how long the shop waits, and the products
 *   GET  /api/order               the buyer's order, as the page shows it
 *   POST /api/agent/order         run the shopping agent on a request and place the order it chooses
 *   POST /api/order/cancel        the buyer cancels; a payment that's held is released
 *   POST /api/store/products/:id  the store controls: bring a product back in stock or sell it
 *                                 out, then check the order
 *   POST /api/checkout            refuses unless the order is waiting for payment, then passes the
 *                                 request to the starter, which charges that order's cart
 *
 * Every other request goes to the starter template unchanged. The starter's later checkout calls
 * are checked against the order in payment-guard.ts.
 *
 * The demo's POST routes change state, and the agent route spends model tokens on the server's
 * AWS credentials, so each one requires the exact merchant origin (the starter template's check)
 * and a JSON body, which a page on another site can't send without a CORS preflight this server
 * never approves. A request from anywhere else gets a 404.
 *
 * The store controls stand in for the merchant's own inventory system. In a real shop that system
 * triggers the check, and shoppers can't reach it.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import { STORE_NAME, usd, type Catalog } from "./catalog.js";
import { OrderError, type OrderDesk } from "./orders.js";
import type { CheckoutOrder } from "./checkout-order.js";
import { AgentCoreCallFailed } from "./payments.js";
import type { RunAgent } from "./agent.js";
import { findMerchantByExactOrigin, type AppConfig } from "./starter.js";

const MAX_BODY_BYTES = 16 * 1024;
export const MAX_PROMPT_CHARS = 500;

export type RequestHandler = (req: IncomingMessage, res: ServerResponse) => Promise<void> | void;

export type RouteDeps = {
  config: AppConfig;
  catalog: Catalog;
  desk: OrderDesk;
  /** The order the starter's checkout reads: each checkout request's own. */
  checkouts: CheckoutOrder;
  /** The starter template's request handler, for everything this module doesn't answer. */
  starter: RequestHandler;
  /** The shopping agent. Tests pass a fake. */
  runAgent: RunAgent;
};

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(body));
}

class BodyTooLarge extends Error {}
class InvalidJson extends Error {}

async function readJsonBody(req: IncomingMessage): Promise<Record<string, unknown>> {
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) throw new BodyTooLarge();
  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of req) {
    const buffer = chunk as Buffer;
    total += buffer.length;
    if (total > MAX_BODY_BYTES) throw new BodyTooLarge();
    chunks.push(buffer);
  }
  if (chunks.length === 0) return {};
  try {
    const body: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    return body !== null && typeof body === "object" ? (body as Record<string, unknown>) : {};
  } catch {
    throw new InvalidJson();
  }
}

function isJsonRequest(req: IncomingMessage): boolean {
  return req.headers["content-type"]?.split(";")[0]?.trim().toLowerCase() === "application/json";
}

/** An order refusal or an AgentCore failure as a response. Anything else is a 500. */
function sendFailure(res: ServerResponse, err: unknown): void {
  if (err instanceof OrderError) {
    sendJson(res, 409, { error: err.code });
  } else if (err instanceof AgentCoreCallFailed) {
    sendJson(res, err.code === "NOT_CONFIGURED" ? 503 : 502, { error: err.code === "NOT_CONFIGURED" ? "AGENTCORE_NOT_CONFIGURED" : "AGENTCORE_ERROR" });
  } else {
    throw err;
  }
}

function shopView(catalog: Catalog, desk: OrderDesk) {
  return {
    store: { name: STORE_NAME },
    waitMinutes: desk.waitMinutes,
    products: catalog.list().map((product) => ({
      id: product.id,
      name: product.name,
      description: product.description,
      price: usd(product.priceCents),
      inStock: product.inStock,
    })),
  };
}

const PRODUCT_ROUTE = /^\/api\/store\/products\/([A-Z0-9-]+)$/;

/** The demo's POST routes. The starter answers every other POST. */
function isDemoPost(pathname: string): boolean {
  return pathname === "/api/agent/order" || pathname === "/api/order/cancel" || PRODUCT_ROUTE.test(pathname);
}

/**
 * Handles the demo's routes and passes everything else to the starter. It reads a request body
 * only on its own routes, so requests it passes on reach the starter untouched.
 */
export function createHandler({ config, catalog, desk, checkouts, starter, runAgent }: RouteDeps) {
  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const pathname = new URL(req.url ?? "/", "http://localhost").pathname;

    if (req.method === "GET" && pathname === "/api/shop") {
      sendJson(res, 200, shopView(catalog, desk));
      return;
    }
    if (req.method === "GET" && pathname === "/api/order") {
      sendJson(res, 200, { order: desk.view() });
      return;
    }

    // Only the merchant's own page may start a checkout or use the demo's routes. Requests from
    // anywhere else get the starter's uniform 404: the demo's routes answer it here, and a checkout
    // from a foreign origin is passed on for the starter to refuse.
    const fromMerchant = findMerchantByExactOrigin(config, req.headers["origin"]) !== undefined;

    if (req.method === "POST" && pathname === "/api/checkout" && fromMerchant) {
      // This checkout is for the order as it is now. Every read the starter makes while it handles
      // this request sees that order, whatever the buyer asks the agent in the meantime.
      const order = desk.current();
      const block = desk.blockFor(order);
      if (block || !order) {
        sendJson(res, 409, { error: block ?? "NO_ORDER" });
        return;
      }
      await checkouts.run(order, () => starter(req, res));
      return;
    }

    if (req.method !== "POST" || !isDemoPost(pathname)) {
      await starter(req, res);
      return;
    }

    // Every route below changes state: the merchant's own page only, with a JSON body.
    if (!fromMerchant) {
      sendJson(res, 404, { error: "NOT_FOUND" });
      return;
    }
    if (!isJsonRequest(req)) {
      sendJson(res, 415, { error: "UNSUPPORTED_MEDIA_TYPE" });
      return;
    }
    let body: Record<string, unknown>;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      if (err instanceof BodyTooLarge) {
        res.setHeader("Connection", "close");
        sendJson(res, 413, { error: "PAYLOAD_TOO_LARGE" });
      } else {
        sendJson(res, 400, { error: "INVALID_JSON" });
      }
      return;
    }

    try {
      if (pathname === "/api/agent/order") {
        const prompt = typeof body["prompt"] === "string" ? body["prompt"].trim() : "";
        if (!prompt) return sendJson(res, 400, { error: "PROMPT_REQUIRED" });
        if (prompt.length > MAX_PROMPT_CHARS) return sendJson(res, 400, { error: "PROMPT_TOO_LONG" });
        // A held payment has to be cancelled before a new order: refuse before spending model tokens.
        if (desk.holdsPayment()) return sendJson(res, 409, { error: "PAYMENT_HELD" });
        let result;
        try {
          result = await runAgent(prompt);
        } catch (err) {
          // Log only the error's name: a model error message can echo the shopper's request.
          console.error(`agent run failed: ${err instanceof Error ? err.name : "Error"}`);
          console.error("  If this repeats, check AGENT_MODEL_ID, AWS_REGION, and that these credentials can invoke the model (see the README).");
          return sendJson(res, 502, { error: "AGENT_FAILED" });
        }
        // The new order replaces one the buyer hasn't paid for, once the run has finished.
        if (result.selection) await desk.place(result.selection.productId);
        return sendJson(res, 200, { summary: result.summary, ordered: result.selection !== undefined, order: desk.view() });
      }

      if (pathname === "/api/order/cancel") {
        await desk.cancel();
        return sendJson(res, 200, { order: desk.view() });
      }

      const id = PRODUCT_ROUTE.exec(pathname)![1]!;
      const inStock = body["inStock"];
      if (!catalog.get(id)) return sendJson(res, 404, { error: "NOT_FOUND" });
      if (typeof inStock !== "boolean") return sendJson(res, 400, { error: "INVALID_STOCK_UPDATE" });
      catalog.setStock(id, inStock);
      // The product might be back: the shop checks the order now, with nobody at the screen.
      await desk.check();
      sendJson(res, 200, { order: desk.view() });
    } catch (err) {
      sendFailure(res, err);
    }
  };
}
