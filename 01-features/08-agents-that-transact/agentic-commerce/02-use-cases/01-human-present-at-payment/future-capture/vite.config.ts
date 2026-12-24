import path from "node:path";
import { existsSync, readFileSync } from "node:fs";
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

/**
 * The dev server's certificate. A clear error, rather than a file-not-found crash, when `.env`
 * names certificate files that haven't been created yet.
 */
function devHttps(env: Record<string, string>) {
  const cert = env["DEV_HTTPS_CERT"];
  const key = env["DEV_HTTPS_KEY"];
  if (!cert || !key) return undefined;
  if (!existsSync(cert) || !existsSync(key)) {
    throw new Error(
      `DEV_HTTPS_CERT or DEV_HTTPS_KEY names a file that doesn't exist (${cert}, ${key}). ` +
        "Create the certificate with the mkcert command in the README.",
    );
  }
  return { cert: readFileSync(cert), key: readFileSync(key) };
}

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, process.cwd(), "");
  // The backend listens on 127.0.0.1 at PORT (see main.ts). Use the same address and port here:
  // "localhost" can resolve to IPv6 ::1 first, which the backend doesn't listen on.
  const backend = `http://127.0.0.1:${env["PORT"] || "8787"}`;
  // The demo serves its page over HTTPS, so the dev server needs a certificate for localhost (see
  // the README).
  // Only the dev server needs it: a build works without one.
  const https = command === "serve" ? devHttps(env) : undefined;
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
