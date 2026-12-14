/**
 * The demo's one HTTP route, handled in front of the starter template's routes:
 *
 *   POST /api/agent/shop   run the shopping agent on a request and make its cart the shopper's
 *
 * Every other request, checkout included, goes to the starter template unchanged.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Cart } from "./cart.js";
import { readMerchantJson, sendJson } from "./request-checks.js";
import type { AppConfig } from "./starter.js";

export const MAX_PROMPT_CHARS = 500;

export type RunAgent = (prompt: string) => Promise<{ summary: string; cart: Cart }>;
export type RequestHandler = (req: IncomingMessage, res: ServerResponse) => Promise<void> | void;

export type ShopDeps = {
  config: AppConfig;
  runAgent: RunAgent;
  /** Makes a finished run's cart the shopper's cart. */
  setCart: (cart: Cart) => void;
  /** The starter template's request handler, for every other request. */
  starter: RequestHandler;
};

export function createShopHandler({ config, runAgent, setCart, starter }: ShopDeps) {
  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const pathname = new URL(req.url ?? "/", "http://localhost").pathname;
    if (req.method !== "POST" || pathname !== "/api/agent/shop") {
      await starter(req, res);
      return;
    }

    const request = await readMerchantJson(config, req, res);
    if (!request) return;
    const raw = (request.body as { prompt?: unknown } | undefined)?.prompt;
    const prompt = typeof raw === "string" ? raw.trim() : "";
    if (!prompt) return sendJson(res, 400, { error: "PROMPT_REQUIRED" });
    if (prompt.length > MAX_PROMPT_CHARS) return sendJson(res, 400, { error: "PROMPT_TOO_LONG" });

    try {
      // The agent fills a new cart, which replaces the shopper's only once the run has finished.
      const { summary, cart } = await runAgent(prompt);
      setCart(cart);
      sendJson(res, 200, { summary, order: cart.getOrder() });
    } catch (err) {
      // Log only the error's name: a model error message can echo the shopper's request.
      console.error(`agent run failed: ${err instanceof Error ? err.name : "Error"}`);
      console.error("  If this repeats, check AGENT_MODEL_ID, AWS_REGION, and that these credentials can invoke the model.");
      sendJson(res, 502, { error: "AGENT_FAILED" });
    }
  };
}
