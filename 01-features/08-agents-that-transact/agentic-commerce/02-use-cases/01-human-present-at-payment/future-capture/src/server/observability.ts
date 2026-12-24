/**
 * Optional tracing of the demo's agent (see "Observability" in the README).
 *
 * `npm run dev:server` loads this file before the backend starts. When `.env` sets
 * AGENT_OBSERVABILITY_ENABLED=true, it starts ADOT for JavaScript, which registers an
 * OpenTelemetry tracer provider and sends spans to CloudWatch. The Strands agent's built-in
 * tracing then records the agent run, each model call and each tool call. Otherwise it does
 * nothing, and the agent's tracing stays switched off.
 */
import { createRequire } from "node:module";

try {
  // ADOT reads its settings when it starts, so read `.env` first (main.ts reads it again).
  process.loadEnvFile();
} catch {
  // No .env: use the process environment as it is.
}

if (process.env["AGENT_OBSERVABILITY_ENABLED"] === "true") {
  createRequire(import.meta.url)("@aws/aws-distro-opentelemetry-node-autoinstrumentation/register");
  // ADOT's SIGTERM handler sends the last spans but doesn't end the process, and having a handler
  // turns off Node's own exit on SIGTERM. Exit a second later, so `tsx watch` can restart the
  // backend and `kill` still stops it.
  process.on("SIGTERM", () => setTimeout(() => process.exit(0), 1_000));
  // Ctrl+C sends SIGINT, which ADOT doesn't handle: treat it as SIGTERM, so the last spans go out.
  process.on("SIGINT", () => process.emit("SIGTERM"));
}
