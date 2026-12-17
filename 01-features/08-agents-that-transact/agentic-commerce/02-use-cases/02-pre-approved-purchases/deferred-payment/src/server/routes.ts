/**
 * The demo's HTTP routes:
 *
 *   GET  /api/shop                 the store's name, how long a watch lasts, and the products
 *   GET  /api/watch                the buyer's watch, as the page shows it
 *   POST /api/agent/watch          run the shopping agent on a request and set up the watch it chooses
 *   POST /api/watch/approval-url   a one-time approval widget URL, for this attempt
 *   POST /api/watch/approval-rejected  the buyer cancelled in the widget: end the watch, if AgentCore agrees
 *   POST /api/watch/save-card      after CONFIRMED: the provider's page where the buyer saves a card
 *   POST /api/watch/card-saved     the buyer is back from that page: read the intent, then check the watch
 *   POST /api/watch/stop           stop the watch; a watch that hasn't charged is cancelled
 *   POST /api/store/products/:id   the store controls: set a product's price and stock, then check the watch
 *
 * Every POST changes state, and the agent route spends model tokens on the server's AWS
 * credentials, so each one requires the exact merchant origin (the starter template's check) and a
 * JSON body, which a page on another site can't send without a CORS preflight this server never
 * approves. A request from anywhere else gets a 404.
 *
 * The store controls stand in for the merchant's own catalogue or inventory system. In a real
 * shop that system triggers the check, and shoppers can't reach it.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import { STORE_NAME, usd, type Catalog } from "./catalog.js";
import { WatchError, type WatchDesk } from "./watches.js";
import { AgentCoreCallFailed } from "./payments.js";
import type { RunAgent } from "./agent.js";
import { findMerchantByExactOrigin, type AppConfig } from "./starter.js";

const MAX_BODY_BYTES = 16 * 1024;
export const MAX_PROMPT_CHARS = 500;

export type RouteDeps = { config: AppConfig; catalog: Catalog; desk: WatchDesk; runAgent: RunAgent };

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

/** A watch refusal or an AgentCore failure as a response. Anything else is a 500. */
function sendFailure(res: ServerResponse, err: unknown): void {
  if (err instanceof WatchError) {
    sendJson(res, 409, { error: err.code });
  } else if (err instanceof AgentCoreCallFailed) {
    sendJson(res, err.code === "NOT_CONFIGURED" ? 503 : 502, { error: err.code === "NOT_CONFIGURED" ? "AGENTCORE_NOT_CONFIGURED" : "AGENTCORE_ERROR" });
  } else {
    throw err;
  }
}

function shopView(catalog: Catalog, desk: WatchDesk) {
  return {
    store: { name: STORE_NAME },
    watchMinutes: desk.watchMinutes,
    products: catalog.list().map((product) => ({
      id: product.id,
      name: product.name,
      description: product.description,
      price: usd(product.priceCents),
      inStock: product.inStock,
    })),
  };
}

export function createHandler({ config, catalog, desk, runAgent }: RouteDeps) {
  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const pathname = new URL(req.url ?? "/", "http://localhost").pathname;

    if (req.method === "GET" && pathname === "/api/shop") {
      sendJson(res, 200, shopView(catalog, desk));
      return;
    }
    if (req.method === "GET" && pathname === "/api/watch") {
      sendJson(res, 200, { watch: desk.view() });
      return;
    }
    if (req.method !== "POST" || !pathname.startsWith("/api/")) {
      sendJson(res, 404, { error: "NOT_FOUND" });
      return;
    }

    // Every route below changes state: the merchant's own page only, with a JSON body.
    if (!findMerchantByExactOrigin(config, req.headers["origin"])) {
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
      if (pathname === "/api/agent/watch") {
        const prompt = typeof body["prompt"] === "string" ? body["prompt"].trim() : "";
        if (!prompt) return sendJson(res, 400, { error: "PROMPT_REQUIRED" });
        if (prompt.length > MAX_PROMPT_CHARS) return sendJson(res, 400, { error: "PROMPT_TOO_LONG" });
        let result;
        try {
          result = await runAgent(prompt);
        } catch (err) {
          // Log only the error's name: a model error message can echo the shopper's request.
          console.error(`agent run failed: ${err instanceof Error ? err.name : "Error"}`);
          console.error("  If this repeats, check AGENT_MODEL_ID, AWS_REGION, and that these credentials can invoke the model (see the README).");
          return sendJson(res, 502, { error: "AGENT_FAILED" });
        }
        if (result.selection) await desk.start(result.selection.productId, result.selection.ceilingCents);
        return sendJson(res, 200, { summary: result.summary, watching: result.selection !== undefined, watch: desk.view() });
      }

      if (pathname === "/api/watch/approval-url") {
        // The approval URL lets whoever holds it approve for the buyer: send it to this page only, never log it.
        return sendJson(res, 200, { buyerApprovalUrl: await desk.approvalUrl() });
      }

      if (pathname === "/api/watch/approval-rejected") {
        await desk.approvalRejected();
        return sendJson(res, 200, { watch: desk.view() });
      }

      if (pathname === "/api/watch/save-card") {
        // Like the approval URL, the save-card URL is never logged.
        return sendJson(res, 200, { setupCheckoutUrl: await desk.saveCardPage(body) });
      }

      if (pathname === "/api/watch/card-saved") {
        await desk.cardSaved();
        return sendJson(res, 200, { watch: desk.view() });
      }

      if (pathname === "/api/watch/stop") {
        await desk.stop();
        return sendJson(res, 200, { watch: desk.view() });
      }

      const product = /^\/api\/store\/products\/([A-Z0-9-]+)$/.exec(pathname);
      if (product) {
        const id = product[1]!;
        const priceCents = body["priceCents"];
        const inStock = body["inStock"];
        if (!catalog.get(id)) return sendJson(res, 404, { error: "NOT_FOUND" });
        if (typeof priceCents !== "number" || !Number.isInteger(priceCents) || priceCents < 100 || typeof inStock !== "boolean") {
          return sendJson(res, 400, { error: "INVALID_PRODUCT_UPDATE" });
        }
        catalog.update(id, { priceCents, inStock });
        // The change might make the watch ready: the store checks it now, with nobody at the screen.
        await desk.check();
        return sendJson(res, 200, { watch: desk.view() });
      }

      sendJson(res, 404, { error: "NOT_FOUND" });
    } catch (err) {
      sendFailure(res, err);
    }
  };
}
