import { readFileSync } from "node:fs";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

const SDK = "@aws/buyer-approval-sdk-agentcore-payments";

// The client is a small Vite React app. It calls the Node backend through the `/api` proxy.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  // AgentCore embeds the Buyer Approval widget only in an HTTPS page, so local development against
  // AgentCore needs HTTPS. Point these at a certificate for localhost (see the README).
  const https =
    env["DEV_HTTPS_CERT"] && env["DEV_HTTPS_KEY"]
      ? { cert: readFileSync(env["DEV_HTTPS_CERT"]), key: readFileSync(env["DEV_HTTPS_KEY"]) }
      : undefined;
  return {
    plugins: [react()],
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
      https,
      proxy: {
        "/api": "http://127.0.0.1:8787",
      },
    },
  };
});
