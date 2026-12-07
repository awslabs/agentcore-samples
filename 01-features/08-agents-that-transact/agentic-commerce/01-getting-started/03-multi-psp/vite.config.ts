import path from "node:path";
import { readFileSync } from "node:fs";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// The demo reuses the starter template's checkout page and payment wrapper. The client imports
// them through the `@starter` alias; nothing is copied.
const STARTER_ROOT = path.resolve(import.meta.dirname, "../01-front-end-checkout-starter-template");

// The Buyer Approval SDK is imported only by the starter's code, so it is installed in the
// starter's folder (see the starter's README).
const SDK = "@aws/buyer-approval-sdk-agentcore-payments";

/**
 * The address Vite listens on: the host of MERCHANT_A_ORIGIN, which must be `127.0.0.1` or
 * `localhost` with port 5173, the port Vite listens on below. Never every interface: this is a
 * sample for your own computer.
 */
function listenHost(origin: string): string {
  const { hostname: host, port } = new URL(origin);
  if ((host !== "127.0.0.1" && host !== "localhost") || port !== "5173") {
    throw new Error("MERCHANT_A_ORIGIN must be https://127.0.0.1:5173 or https://localhost:5173 for local development");
  }
  return host;
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  // The backend listens on 127.0.0.1 at PORT (see main.ts). Use the same address and port here:
  // "localhost" can resolve to IPv6 ::1 first, which the backend doesn't listen on.
  const backend = `http://127.0.0.1:${env["PORT"] || "8787"}`;
  // Amazon Pay's Seller Central rejects `localhost` as a JavaScript origin, so the demo's default
  // origin is 127.0.0.1, which Stripe and PayPal accept too.
  const origin = env["MERCHANT_A_ORIGIN"] || "https://127.0.0.1:5173";
  // AgentCore embeds the buyer approval widget only in an HTTPS page, so the dev server needs a
  // certificate for that host (see the README).
  const https =
    env["DEV_HTTPS_CERT"] && env["DEV_HTTPS_KEY"]
      ? { cert: readFileSync(env["DEV_HTTPS_CERT"]), key: readFileSync(env["DEV_HTTPS_KEY"]) }
      : undefined;
  return {
    plugins: [react()],
    // A single-page app: every path that isn't a file, including Amazon Pay's return path
    // /checkout/return, serves index.html, and the page reads the return from the address.
    appType: "spa",
    resolve: {
      alias: { "@starter": path.join(STARTER_ROOT, "src") },
      // The starter's files and the demo's files must share one copy of React. Without this, the
      // starter's files resolve React from the starter's own node_modules, and the build bundles
      // two copies, which breaks hooks.
      dedupe: ["react", "react-dom"],
    },
    build: {
      outDir: "dist-client",
    },
    optimizeDeps: {
      // Serve the SDK's own ES modules in development rather than a pre-bundled copy.
      exclude: [SDK],
    },
    server: {
      host: listenHost(origin),
      port: 5173,
      // The backend's origin check and the approval widget expect exactly this origin
      // (MERCHANT_A_ORIGIN). Fail at startup rather than move to another port if 5173 is taken.
      strictPort: true,
      ...(https ? { https } : {}),
      proxy: {
        // The chat routes and the checkout routes are both served by the Node backend.
        "/api": backend,
      },
    },
  };
});
