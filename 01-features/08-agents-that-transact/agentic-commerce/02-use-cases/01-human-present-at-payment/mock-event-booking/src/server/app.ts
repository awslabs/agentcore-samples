/**
 * The backend, put together: the starter template's checkout routes, with the demo's routes in
 * front, the store's name and the hold's order as the starter's settings, and the starter's
 * AgentCore client wrapped so every call is checked against the hold.
 *
 * main.ts starts it. The tests build it with a fake AgentCore client, a fake agent and a clock
 * they move, so they run the starter's real checkout routes against the demo's real configuration.
 */
import { createAgentCoreClient, createRequestHandler, loadConfig, type AgentCoreClient, type AppConfig } from "./starter.js";
import { STORE_NAME } from "./playhouse.js";
import { HoldDesk } from "./holds.js";
import { CheckoutHold } from "./checkout-hold.js";
import { PaymentStarts, guardHolds } from "./hold-guard.js";
import { createBookingAgent, type RunAgent } from "./agent.js";
import { createBookingHandler } from "./booking-routes.js";

export const DEFAULT_HOLD_MINUTES = 10;

export type AppOptions = {
  /** Defaults to process.env. */
  env?: NodeJS.ProcessEnv;
  /** Defaults to the AWS SDK client the starter creates. */
  agentCore?: AgentCoreClient;
  /** Defaults to the Strands agent. */
  runAgent?: RunAgent;
  /** Milliseconds since the epoch. Defaults to Date.now. */
  now?: () => number;
  /** How long to wait for InitiatePaymentIntent. Defaults to INITIATE_TIMEOUT_MS; the tests shorten it. */
  initiateTimeoutMs?: number;
};

/** HOLD_MINUTES: a whole number of minutes from 1 to 60. */
export function readHoldMinutes(env: NodeJS.ProcessEnv): number {
  const raw = env["HOLD_MINUTES"];
  if (raw === undefined || raw.trim() === "") return DEFAULT_HOLD_MINUTES;
  const minutes = Number(raw);
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 60) {
    throw new Error("HOLD_MINUTES must be a whole number of minutes from 1 to 60");
  }
  return minutes;
}

/** The payment window comes from the starter's RETURN_STATE_TTL_MINUTES, which must be at least 1. */
export function checkPaymentWindow(minutes: number): number {
  if (!Number.isFinite(minutes) || minutes < 1) throw new Error("RETURN_STATE_TTL_MINUTES must be at least 1");
  return minutes;
}

/**
 * Time for the payment calls themselves: each window starts when the starter answers. The guard
 * stops waiting for InitiatePaymentIntent after INITIATE_TIMEOUT_MS (50 seconds), so two payment
 * starts always fit.
 */
export const SESSION_SLACK_MINUTES = 2;

/**
 * The starter's checkout session ends SESSION_TTL_MINUTES after checkout starts, and the starter
 * won't complete a payment after that. A payment can start until the hold ends, and another can
 * start within the payment window of the first, each with the window to finish. The session has
 * to outlast all of that, with a little time for the payment calls themselves, because each
 * window starts when the starter answers. Otherwise a buyer could pay and not get their seats.
 */
export function checkSessionCoversHold(holdMinutes: number, paymentWindowMinutes: number, sessionMinutes: number): void {
  const needed = holdMinutes + 2 * paymentWindowMinutes + SESSION_SLACK_MINUTES;
  if (!(sessionMinutes >= needed)) {
    throw new Error(
      `SESSION_TTL_MINUTES must be at least ${needed}: HOLD_MINUTES plus twice RETURN_STATE_TTL_MINUTES, plus ${SESSION_SLACK_MINUTES}, ` +
        "so every payment the hold allows can finish before the starter's checkout session ends",
    );
  }
}

export function createApp(options: AppOptions = {}) {
  const env = options.env ?? process.env;
  const base = loadConfig(env);
  const site = base.merchants[0];
  if (!site) throw new Error("no merchant site configured: set MERCHANT_A_ORIGIN");

  const holdMinutes = readHoldMinutes(env);
  const paymentWindowMinutes = checkPaymentWindow(base.returnStateTtlMinutes);
  checkSessionCoversHold(holdMinutes, paymentWindowMinutes, base.sessionTtlMinutes);

  const desk = new HoldDesk({
    holdMinutes,
    // Once payment has started, the seats stay held for as long as the starter will still
    // complete that payment: its return state lasts RETURN_STATE_TTL_MINUTES.
    paymentWindowMinutes,
    ...(options.now ? { now: options.now } : {}),
  });
  const checkouts = new CheckoutHold(desk);

  const config: AppConfig = {
    ...base,
    // One site, under the store's name. AgentCore shows this name in the buyer approval.
    merchants: [{ ...site, displayName: STORE_NAME }],
    // The starter reads the order while it handles a checkout. In a checkout request this is the
    // order of the hold that request took (see checkout-hold.ts); elsewhere it's the live hold's.
    get order() {
      return checkouts.order();
    },
  };

  const starts = new PaymentStarts();
  const agentCore = guardHolds(
    options.agentCore ?? createAgentCoreClient(config),
    desk,
    checkouts,
    starts,
    options.initiateTimeoutMs,
  );

  const handle = createBookingHandler({
    config,
    desk,
    checkouts,
    starts,
    starter: createRequestHandler(config, agentCore),
    runAgent: options.runAgent ?? createBookingAgent(desk),
  });

  return { config, site, desk, handle };
}
