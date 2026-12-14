/**
 * The demo's own HTTP routes, handled before the starter template's routes:
 *
 *   GET  /api/performances the store's name, the hold length, and each performance with its
 *                          prices and seats free
 *   GET  /api/hold         the buyer's most recent hold, with its seat map, for the countdown and
 *                          the booking
 *   POST /api/agent/book   run the booking agent on a request and hold the seats it selects
 *   POST /api/checkout     refuses unless the buyer's hold is still live, then passes the request
 *                          to the starter, which charges that hold's seats
 *   POST /api/payments/initiate
 *                          passed to the starter; if it fails, the hold goes back to its own
 *                          countdown (see PaymentStarts in hold-guard.ts)
 *
 * Every other request goes to the starter template unchanged. The starter's later checkout calls
 * are checked against the hold in hold-guard.ts.
 *
 * The agent route changes state and spends model tokens on the server's AWS credentials, so it
 * gets the same check the starter applies to its own state-changing routes: the request's Origin
 * must exactly match the configured merchant site. It also requires a JSON body, which a page on
 * another site can't send without a CORS preflight that this server never approves.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import { PERFORMANCES, STORE_NAME, performanceDate, showOf } from "./playhouse.js";
import { HoldError, type HoldDesk } from "./holds.js";
import type { CheckoutHold } from "./checkout-hold.js";
import type { PaymentStarts } from "./hold-guard.js";
import type { RunAgent } from "./agent.js";
import { findMerchantByExactOrigin, type AppConfig } from "./starter.js";

const MAX_BODY_BYTES = 16 * 1024;
export const MAX_PROMPT_CHARS = 500;

export type RequestHandler = (req: IncomingMessage, res: ServerResponse) => Promise<void> | void;

export type BookingDeps = {
  config: AppConfig;
  /** The seat holds. The agent route places a new one. */
  desk: HoldDesk;
  /** The hold and order the starter's checkout reads: each checkout request's own. */
  checkouts: CheckoutHold;
  /** Undoes a payment start when the starter's initiate route fails. */
  starts: PaymentStarts;
  /** The starter template's request handler, for everything this module doesn't answer. */
  starter: RequestHandler;
  /** The booking agent. Tests pass a fake. */
  runAgent: RunAgent;
};

/** What the storefront shows: the store, the hold length, and each performance's public fields. */
function performancesView(desk: HoldDesk) {
  const now = desk.clock();
  return {
    store: { name: STORE_NAME },
    holdMinutes: desk.holdMinutes,
    performances: PERFORMANCES.map((performance) => {
      const show = showOf(performance);
      return {
        id: performance.id,
        showName: show.name,
        description: show.description,
        date: performanceDate(performance, now),
        time: performance.time,
        prices: show.prices,
        seatsLeft: desk.seatsLeft(performance.id),
      };
    }),
  };
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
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
 * only on the agent route, so requests it passes on reach the starter untouched.
 */
export function createBookingHandler(deps: BookingDeps) {
  const { config, desk, checkouts, starts, starter, runAgent } = deps;

  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const pathname = new URL(req.url ?? "/", "http://localhost").pathname;

    if (req.method === "GET" && pathname === "/api/performances") {
      sendJson(res, 200, performancesView(desk));
      return;
    }

    if (req.method === "GET" && pathname === "/api/hold") {
      sendJson(res, 200, { hold: desk.view() });
      return;
    }

    // Only the merchant's own page may start a checkout or run the agent. Requests from anywhere
    // else get the starter's uniform 404: the agent route answers it here, and a checkout from a
    // foreign origin is passed on for the starter to refuse.
    const fromMerchant = findMerchantByExactOrigin(config, req.headers["origin"]) !== undefined;

    if (req.method === "POST" && pathname === "/api/checkout" && fromMerchant) {
      // This checkout is for the buyer's hold as it is now. Every read the starter makes while it
      // handles this request sees that hold, whatever the buyer holds in the meantime.
      const hold = desk.current();
      const block = desk.blockFor(hold);
      if (block || !hold) {
        sendJson(res, 409, { error: block ?? "NO_HOLD" });
        return;
      }
      await checkouts.run(hold, () => starter(req, res));
      return;
    }

    if (req.method === "POST" && pathname === "/api/payments/initiate") {
      await starts.run(
        () => starter(req, res),
        () => res.statusCode === 200,
      );
      return;
    }

    if (req.method === "POST" && pathname === "/api/agent/book") {
      if (!fromMerchant) {
        sendJson(res, 404, { error: "NOT_FOUND" });
        return;
      }
      if (!isJsonRequest(req)) {
        sendJson(res, 415, { error: "UNSUPPORTED_MEDIA_TYPE" });
        return;
      }

      let body: unknown;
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

      const raw = (body as { prompt?: unknown } | undefined)?.prompt;
      const prompt = typeof raw === "string" ? raw.trim() : "";
      if (!prompt) {
        sendJson(res, 400, { error: "PROMPT_REQUIRED" });
        return;
      }
      if (prompt.length > MAX_PROMPT_CHARS) {
        sendJson(res, 400, { error: "PROMPT_TOO_LONG" });
        return;
      }
      // While the buyer is paying, the seats they're paying for can't be swapped for others.
      if (desk.current()?.state === "PAYING") {
        sendJson(res, 409, { error: "PAYMENT_IN_PROGRESS" });
        return;
      }

      let result;
      try {
        result = await runAgent(prompt);
      } catch (err) {
        // Log only the error's name: a model error message can echo the shopper's request.
        console.error(`agent run failed: ${err instanceof Error ? err.name : "Error"}`);
        console.error("  If this repeats, check AGENT_MODEL_ID, AWS_REGION, and that these credentials can invoke the model (see the README).");
        sendJson(res, 502, { error: "AGENT_FAILED" });
        return;
      }

      if (result.selection) {
        try {
          // The new hold replaces the buyer's previous one in one step, once the run has finished.
          desk.place(result.selection.performanceId, result.selection.seats);
        } catch (err) {
          // The seats went, or a payment started, while the agent was working.
          const code = err instanceof HoldError && err.code === "PAYMENT_IN_PROGRESS" ? "PAYMENT_IN_PROGRESS" : "SEATS_TAKEN";
          sendJson(res, 409, { error: code });
          return;
        }
      }
      sendJson(res, 200, { summary: result.summary, held: result.selection !== undefined, hold: desk.view() });
      return;
    }

    await starter(req, res);
  };
}
