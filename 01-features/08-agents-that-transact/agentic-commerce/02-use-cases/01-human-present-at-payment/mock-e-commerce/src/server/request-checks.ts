/**
 * The checks the agent route makes before it reads a request.
 *
 * The agent route changes state and spends model tokens on the server's AWS credentials, so it
 * gets the same check the starter applies to its own state-changing routes: the request's Origin
 * must exactly match the configured merchant site. It also requires a JSON body, which a page on
 * another site can't send without a CORS preflight that this server never approves.
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import { findMerchantByExactOrigin, type AppConfig } from "./starter.js";

const MAX_BODY_BYTES = 16 * 1024;

export function sendJson(res: ServerResponse, status: number, body: unknown): void {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(body));
}

/** Whether the request's Origin is exactly the merchant site's. */
function isFromMerchant(config: AppConfig, req: IncomingMessage): boolean {
  return findMerchantByExactOrigin(config, req.headers["origin"]) !== undefined;
}

/**
 * The JSON body of a request from the merchant's own page, at most 16 KB. A request that fails a
 * check is answered here, and the result is undefined.
 */
export async function readMerchantJson(
  config: AppConfig,
  req: IncomingMessage,
  res: ServerResponse,
): Promise<{ body: unknown } | undefined> {
  // A foreign origin gets the starter's uniform 404.
  if (!isFromMerchant(config, req)) return refuse(res, 404, "NOT_FOUND");
  const type = req.headers["content-type"]?.split(";")[0]?.trim().toLowerCase();
  if (type !== "application/json") return refuse(res, 415, "UNSUPPORTED_MEDIA_TYPE");
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) return tooLarge(res);

  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of req) {
    total += (chunk as Buffer).length;
    if (total > MAX_BODY_BYTES) return tooLarge(res);
    chunks.push(chunk as Buffer);
  }
  if (chunks.length === 0) return { body: undefined };
  try {
    return { body: JSON.parse(Buffer.concat(chunks).toString("utf8")) };
  } catch {
    return refuse(res, 400, "INVALID_JSON");
  }
}

function refuse(res: ServerResponse, status: number, error: string): undefined {
  sendJson(res, status, { error });
  return undefined;
}

/** Close the connection too, so the client stops sending the rest of the body. */
function tooLarge(res: ServerResponse): undefined {
  res.setHeader("Connection", "close");
  return refuse(res, 413, "PAYLOAD_TOO_LARGE");
}
