/**
 * The purchase this page pays: the payment intent that controlled commerce's scenario D1 created.
 *
 * Controlled commerce's tool Lambda creates the intent with `userId` set to the buyer, and its `./run.sh`
 * records each scenario in `state/last-run.json`. This module reads D1's buyer, intent and cart from
 * there, on the server. The browser never names an intent. A real store would look up the signed-in
 * buyer's checked-out cart instead.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import type { AppConfig, ExistingIntent } from "./starter.js";

export type LastPurchase = { intent: ExistingIntent; order: AppConfig["order"] };

type CatalogItem = { sku: string; name: string };
type D1Evidence = {
  paymentIntentId?: unknown;
  buyerId?: unknown;
  amount?: unknown;
  lineItems?: unknown;
};

const INTENT_ID = /^payment-intent-[A-Za-z0-9_-]{1,64}$/;
const BUYER_ID = /^[A-Za-z0-9_-]{1,64}$/;
const AMOUNT = /^\d{1,7}\.\d{2}$/;

/** Thrown when there is no usable D1 purchase; app.ts answers 409 NO_PURCHASE. */
export class NoPurchase extends Error {}

export function controlledCommerceDir(env: NodeJS.ProcessEnv = process.env): string {
  return path.resolve(env["CONTROLLED_COMMERCE_DIR"] || path.join(import.meta.dirname, "../../../03-controlled-commerce"));
}

function readJson(file: string): unknown {
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch {
    throw new NoPurchase(`could not read ${path.basename(file)}`);
  }
}

/** Reads the files on every call, so a new `./run.sh D1` is picked up without a restart. */
export function readLastPurchase(dir: string): LastPurchase {
  const run = readJson(path.join(dir, "state", "last-run.json")) as { results?: unknown };
  const results = Array.isArray(run.results) ? run.results : [];
  const d1 = results.find((r) => r && typeof r === "object" && (r as { id?: unknown }).id === "D1") as
    | { status?: unknown; evidence?: D1Evidence }
    | undefined;
  if (!d1 || d1.status !== "PASS" || !d1.evidence) throw new NoPurchase("the last controlled commerce run has no passing D1");
  const { paymentIntentId, buyerId, amount, lineItems } = d1.evidence;
  if (typeof paymentIntentId !== "string" || !INTENT_ID.test(paymentIntentId)) throw new NoPurchase("D1 has no intent ID");
  if (typeof buyerId !== "string" || !BUYER_ID.test(buyerId)) throw new NoPurchase("D1 has no buyer ID");
  if (typeof amount !== "string" || !AMOUNT.test(amount)) throw new NoPurchase("D1 has no amount");
  if (!Array.isArray(lineItems) || lineItems.length === 0) throw new NoPurchase("D1 has no line items");

  const catalog = readJson(path.join(dir, "tool", "catalog.json"));
  const names = new Map(
    (Array.isArray(catalog) ? (catalog as CatalogItem[]) : []).map((item) => [item.sku, item.name] as const),
  );
  const lines = lineItems.map((raw) => {
    const line = raw as { sku?: unknown; quantity?: unknown; unitPrice?: unknown };
    if (
      typeof line.sku !== "string" ||
      typeof line.quantity !== "number" ||
      !Number.isInteger(line.quantity) ||
      line.quantity < 1 ||
      typeof line.unitPrice !== "string" ||
      !AMOUNT.test(line.unitPrice)
    ) {
      throw new NoPurchase("D1 has an unreadable line item");
    }
    return {
      sku: line.sku,
      name: names.get(line.sku) ?? line.sku,
      quantity: line.quantity,
      amount: { value: line.unitPrice, currency: "USD" },
    };
  });
  return {
    intent: { paymentIntentId, userId: buyerId },
    order: { lineItems: lines, totalAmount: { value: amount, currency: "USD" } },
  };
}
