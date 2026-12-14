/** The storefront's one call to the demo's backend: run the shopping agent. */

export type Money = { value: string; currency: string };
export type OrderLine = { sku: string; name: string; quantity: number; amount: Money };
export type Order = { lineItems: OrderLine[]; totalAmount: Money };

/** The longest request the backend accepts (MAX_PROMPT_CHARS in shop-routes.ts). */
export const MAX_PROMPT_CHARS = 500;

/** A failed call, reduced to the backend's error code. */
export class ShopRequestError extends Error {
  readonly code: string;

  constructor(code: string) {
    super(code);
    this.name = "ShopRequestError";
    this.code = code;
  }
}

export async function runAgent(prompt: string): Promise<{ summary: string; order: Order }> {
  const res = await fetch("/api/agent/shop", {
    method: "POST",
    credentials: "include",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ prompt }),
  });
  const data: unknown = await res.json().catch(() => undefined);
  if (!res.ok) {
    const code = (data as { error?: unknown } | undefined)?.error;
    throw new ShopRequestError(typeof code === "string" ? code : `HTTP_${res.status}`);
  }
  return data as { summary: string; order: Order };
}
