import path from "node:path";
import { readFileSync } from "node:fs";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// The demo reuses the starter template's checkout page and payment wrapper. The client imports
// them through the `@starter` alias; nothing is copied.
const STARTER_ROOT = path.resolve(
  import.meta.dirname,
  "../../../01-getting-started/01-front-end-checkout-starter-template",
);

// The Buyer Approval SDK is imported only by the starter's code, so it is installed in the
// starter's folder (see the starter's README).
const SDK = "@aws/buyer-approval-sdk-agentcore-payments";

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  // The backend listens on 127.0.0.1 at PORT (see main.ts). Use the same address and port here:
  // "localhost" can resolve to IPv6 ::1 first, which the backend doesn't listen on.
  const backend = `http://127.0.0.1:${env["PORT"] || "8787"}`;
  // The demo serves its page over HTTPS, so the dev server needs a certificate for localhost (see
  // the README). A build doesn't, so it never reads one.
  const https =
    command === "serve" && env["DEV_HTTPS_CERT"] && env["DEV_HTTPS_KEY"]
      ? { cert: readFileSync(env["DEV_HTTPS_CERT"]), key: readFileSync(env["DEV_HTTPS_KEY"]) }
      : undefined;
  return {
    plugins: [react()],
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
      port: 5173,
      // The backend's origin check and the approval widget expect exactly this origin
      // (MERCHANT_A_ORIGIN). Fail at startup rather than move to another port if 5173 is taken.
      strictPort: true,
      ...(https ? { https } : {}),
      proxy: {
        // The agent routes and the checkout routes are both served by the Node backend.
        "/api": backend,
      },
    },
  };
});
