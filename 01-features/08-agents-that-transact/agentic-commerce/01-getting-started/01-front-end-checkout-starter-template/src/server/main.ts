/** Start the merchant backend. `npm run dev:server`. */
import { startServer } from "./http.js";

// Settings come from the environment; a local `.env` (see env-sample.txt) is read if present.
try {
  process.loadEnvFile();
} catch {
  // No .env: use the process environment as is.
}

startServer();
