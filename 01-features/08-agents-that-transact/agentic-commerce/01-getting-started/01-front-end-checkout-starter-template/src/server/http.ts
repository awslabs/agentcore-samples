/**
 * The Node HTTP entry. It adapts `node:http` to the transport-agnostic router and wires the
 * session store, return-state store, and AgentCore client.
 *
 * Logging is deliberately minimal: only method, path, and status. Buyer Approval URLs,
 * capabilities, cookies, CSRF tokens, bootstrap payloads, and provider errors are never logged.
 */
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { loadConfig, type AppConfig } from "./config/index.js";
import { CheckoutSessionStore, parseCookies } from "./checkout-session/index.js";
import { ReturnStateStore } from "./return-state/index.js";
import type { AgentCoreClient } from "./agentcore/index.js";
import { createAgentCoreClient } from "./agentcore/aws.js";
import {
  createRouter,
  type GetExistingIntent,
  type GetOrder,
  type RouteRequest,
  type RouteResponse,
} from "./routes/index.js";
import { singleConnectorId } from "./payment-routing/index.js";

const MAX_BODY_BYTES = 64 * 1024;

type BodyResult = { tooLarge: true } | { tooLarge: false; body: unknown };

/**
 * Read a JSON body up to `MAX_BODY_BYTES`. An oversized body is reported, not truncated, so the
 * handler can answer 413 instead of routing a request with its body silently dropped. Malformed
 * JSON reads as `undefined`, which every route treats as an empty body.
 */
function readJsonBody(req: IncomingMessage): Promise<BodyResult> {
  if (req.method !== "POST") return Promise.resolve({ tooLarge: false, body: undefined });
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) {
    return Promise.resolve({ tooLarge: true });
  }
  return new Promise((resolve) => {
    const chunks: Buffer[] = [];
    let total = 0;
    let tooLarge = false;
    req.on("data", (chunk: Buffer) => {
      if (tooLarge) return;
      total += chunk.length;
      if (total > MAX_BODY_BYTES) {
        // Stop buffering but keep the socket readable so the 413 can still be written.
        tooLarge = true;
        chunks.length = 0;
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (tooLarge) return resolve({ tooLarge: true });
      if (chunks.length === 0) return resolve({ tooLarge: false, body: undefined });
      try {
        resolve({ tooLarge: false, body: JSON.parse(Buffer.concat(chunks).toString("utf8")) });
      } catch {
        resolve({ tooLarge: false, body: undefined });
      }
    });
    req.on("error", () => resolve({ tooLarge: false, body: undefined }));
  });
}

/**
 * Build the request handler. `agentCore` is injectable so tests can supply a fake client;
 * production uses the credential-driven client. `options.getOrder` supplies each request's order
 * (see `GetOrder`); without it, every request gets `config.order`. `options.getExistingIntent`
 * supplies a PaymentIntent the store already created (see `GetExistingIntent`).
 */
export function createRequestHandler(
  config: AppConfig,
  agentCore: AgentCoreClient = createAgentCoreClient(config),
  options: { getOrder?: GetOrder; getExistingIntent?: GetExistingIntent } = {},
) {
  const router = createRouter({
    config,
    sessions: new CheckoutSessionStore(config.sessionTtlMinutes),
    returnStates: new ReturnStateStore(config.returnStateTtlMinutes),
    agentCore,
    getOrder: options.getOrder,
    getExistingIntent: options.getExistingIntent,
  });

  return async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const url = new URL(req.url ?? "/", "http://localhost");
    const method = req.method ?? "GET";
    const read = await readJsonBody(req);
    // Responses can carry a buyer's own cart (see GetOrder): never let a cache keep one.
    res.setHeader("Cache-Control", "no-store");
    if (read.tooLarge) {
      res.setHeader("Connection", "close");
      res.setHeader("Content-Type", "application/json");
      res.statusCode = 413;
      res.end(JSON.stringify({ error: "PAYLOAD_TOO_LARGE" }));
      console.log(`${method} ${url.pathname} -> 413`);
      return;
    }

    const routeReq: RouteRequest = {
      method,
      path: url.pathname,
      origin: typeof req.headers["origin"] === "string" ? req.headers["origin"] : undefined,
      csrfToken: typeof req.headers["x-csrf-token"] === "string" ? req.headers["x-csrf-token"] : undefined,
      cookies: parseCookies(req.headers["cookie"]),
      body: read.body,
    };

    let response: RouteResponse;
    try {
      response = await router.handle(routeReq);
    } catch {
      response = { status: 500, json: { error: "INTERNAL" } };
    }

    if (response.setCookie) res.setHeader("Set-Cookie", response.setCookie);
    res.setHeader("Content-Type", "application/json");
    res.statusCode = response.status;
    res.end(JSON.stringify(response.json));

    // Redacted access log: method, path, status only.
    console.log(`${routeReq.method} ${routeReq.path} -> ${response.status}`);
  };
}

/** Start the server. Used by `npm run dev`. */
export function startServer(config: AppConfig = loadConfig()): ReturnType<typeof createServer> {
  const server = createServer(createRequestHandler(config));
  // Local development sample: listen on the loopback interface only, so no other machine can reach it.
  server.listen(config.port, "127.0.0.1", () => {
    console.log(`ecommerce-agent-checkout backend listening on :${config.port}`);
    for (const line of describeConfig(config)) console.log(`  ${line}`);
  });
  return server;
}

/** What the backend will do, and what is missing, without printing any secret or full id. */
function describeConfig(config: AppConfig): string[] {
  const routes = Object.entries(config.connectorIdByMethod).map(
    ([method, connectorId]) => `${method} -> ${config.processorByConnectorId[connectorId!]}`,
  );
  const usesStripe = Object.values(config.processorByConnectorId).includes("STRIPE");
  const usesPayPal = Object.values(config.processorByConnectorId).includes("PAYPAL");
  const usesAmazonPay = Object.values(config.processorByConnectorId).includes("AMAZON_PAY");
  return [
    `AgentCore payment manager: ${config.paymentManagerArn ? config.region : "NOT SET (set AGENTCORE_PAYMENT_MANAGER_ARN)"}`,
    `Payment methods: ${routes.length ? routes.join(", ") : "none (set STRIPE_PAYMENT_CONNECTOR_ID)"}`,
    ...(routes.length
      ? [`Checkout flow: ${singleConnectorId(config) ? "use case 1, one PSP or wallet (no payment-method prompt)" : "use case 2, several PSPs and wallets (the buyer picks a method)"}`]
      : []),
    ...(usesStripe ? [`Stripe publishable key: ${config.stripePublishableKey ? "set" : "NOT SET (set STRIPE_PUBLISHABLE_KEY)"}`] : []),
    ...(usesPayPal ? [`PayPal client ID: ${config.paypalClientId ? "set" : "NOT SET (set PAYPAL_CLIENT_ID)"}`] : []),
    ...(usesAmazonPay ? [`Amazon Pay region: ${config.amazonPayRegion || "NOT SET (set AMAZON_PAY_REGION)"}`] : []),
    `Merchant sites: ${config.merchants.map((m) => m.origin).join(", ")}`,
  ];
}
