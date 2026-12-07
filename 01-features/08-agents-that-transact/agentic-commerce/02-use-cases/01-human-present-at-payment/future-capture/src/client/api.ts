/** The page's calls to the demo's own backend routes. */

export type Money = { value: string; currency: string };

export type Product = { id: string; name: string; description: string; price: Money; inStock: boolean };
export type Shop = { store: { name: string }; waitMinutes: number; products: Product[] };

/** The buyer's order, as the backend describes it (OrderView in orders.ts). */
export type OrderView = {
  state: "PAY" | "WAITING" | "CAPTURING" | "BOUGHT" | "CAPTURE_FAILED" | "EXPIRED" | "CANCELLED" | "REPLACED";
  productName: string;
  price: Money;
  inStock: boolean;
  /** While WAITING: seconds until the shop releases the hold. */
  secondsLeft: number | null;
  paid?: Money;
  orderReference?: string;
  /** While CAPTURING: the shop doesn't know yet whether the capture went through. */
  checking?: boolean;
};

export type AgentResult = { summary: string; ordered: boolean; order: OrderView | null };

/** The longest request the backend accepts (MAX_PROMPT_CHARS in routes.ts). */
export const MAX_PROMPT_CHARS = 500;

/** A failed call, reduced to the backend's error code. */
export class RequestError extends Error {
  readonly code: string;

  constructor(code: string) {
    super(code);
    this.name = "RequestError";
    this.code = code;
  }
}

async function asJson<T>(res: Response): Promise<T> {
  const data: unknown = await res.json().catch(() => undefined);
  if (!res.ok) {
    const code = (data as { error?: unknown } | undefined)?.error;
    throw new RequestError(typeof code === "string" ? code : `HTTP_${res.status}`);
  }
  return data as T;
}

function post<T>(path: string, body: unknown = {}): Promise<T> {
  return fetch(path, {
    method: "POST",
    credentials: "include",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  }).then((res) => asJson<T>(res));
}

export async function getShop(): Promise<Shop> {
  return asJson<Shop>(await fetch("/api/shop", { credentials: "include" }));
}

export async function getOrder(): Promise<OrderView | null> {
  return (await asJson<{ order: OrderView | null }>(await fetch("/api/order", { credentials: "include" }))).order;
}

export function askAgent(prompt: string): Promise<AgentResult> {
  return post<AgentResult>("/api/agent/order", { prompt });
}

export async function cancelOrder(): Promise<OrderView | null> {
  return (await post<{ order: OrderView | null }>("/api/order/cancel")).order;
}

export async function setStock(productId: string, inStock: boolean): Promise<OrderView | null> {
  return (await post<{ order: OrderView | null }>(`/api/store/products/${encodeURIComponent(productId)}`, { inStock })).order;
}
