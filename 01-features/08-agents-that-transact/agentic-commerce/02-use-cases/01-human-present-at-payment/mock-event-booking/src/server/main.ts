/**
 * Start the backend (put together in app.ts).
 *
 * Every browser that opens the store shares one hold, because the starter takes a single order
 * from its config. The demo serves one shopper at a time.
 */
import { createServer } from "node:http";
import { STORE_NAME } from "./playhouse.js";
import { createApp } from "./app.js";

try {
  // Settings come from the environment. A local `.env` (see env-sample.txt) is read if present.
  process.loadEnvFile();
} catch {
  // No .env: use the process environment as it is.
}

/** A request that hasn't arrived in full by then is dropped, so a stalled one can't linger. */
const REQUEST_TIMEOUT_MS = 30_000;

const { config, site, desk, handle } = createApp();

const server = createServer((req, res) => {
  handle(req, res).catch((err: unknown) => {
    // Log only the error's name: a message can carry request details.
    console.error(`request failed: ${err instanceof Error ? err.name : "Error"}`);
    if (res.headersSent) {
      res.end();
      return;
    }
    res.statusCode = 500;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ error: "INTERNAL" }));
  });
});
server.requestTimeout = REQUEST_TIMEOUT_MS;

// Loopback only: the backend is reached through the Vite dev server on the same machine.
server.listen(config.port, "127.0.0.1", () => {
  console.log(`${STORE_NAME} backend listening on 127.0.0.1:${config.port}`);
  console.log(`  Agent model: ${process.env["AGENT_MODEL_ID"] ?? "us.anthropic.claude-haiku-5-5"}`);
  console.log(`  AgentCore: ${config.paymentManagerArn ? config.region : "not set (set AGENTCORE_PAYMENT_MANAGER_ARN)"}`);
  console.log(`  Merchant site: ${site.origin}`);
  console.log(`  Holds last ${desk.holdMinutes} min, and ${config.returnStateTtlMinutes} min once payment starts`);
});
