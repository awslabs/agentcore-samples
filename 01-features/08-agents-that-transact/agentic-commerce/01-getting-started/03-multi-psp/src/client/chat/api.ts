/** The chat page's calls to the demo's own backend routes (see chat-routes.ts). */

export type Money = { value: string; currency: string };
export type OrderLine = { sku: string; name: string; quantity: number; amount: Money };
export type Order = { lineItems: OrderLine[]; totalAmount: Money };

export type MethodLabel = "Credit / debit card" | "PayPal" | "Amazon Pay";
export type CheckoutCardState = "open" | "replaced" | "cart-changed" | "paid";

export type ChatEntry =
  | { id: string; kind: "shopper"; text: string }
  | { id: string; kind: "assistant"; text: string; order?: Order }
  | { id: string; kind: "checkout"; state: CheckoutCardState; preferredMethod?: "CARD" | "PAYPAL" | "AMAZON_PAY" }
  | { id: string; kind: "payment"; method?: MethodLabel; status: string };

export type ChatView = { entries: ChatEntry[]; order: Order };

export type StoreView = {
  store: { name: string };
  products: { sku: string; name: string; description: string; price: Money }[];
  examples: string[];
};

export type ActivityEntry = {
  seq: number;
  at: string;
  actor: "agent" | "backend";
  operation: string;
  role?: "agent or backend" | "backend only";
  method?: MethodLabel;
  psp?: string;
  methods?: MethodLabel[];
  status?: string;
  approval?: string;
  intent?: string;
  outcome: "ok" | "error";
  error?: string;
};

/** The longest message the backend accepts (MAX_MESSAGE_CHARS in chat-routes.ts). */
export const MAX_MESSAGE_CHARS = 500;

/** A failed call, reduced to the backend's error code. */
export class ChatRequestError extends Error {
  readonly code: string;

  constructor(code: string) {
    super(code);
    this.name = "ChatRequestError";
    this.code = code;
  }
}

async function asJson<T>(res: Response): Promise<T> {
  const data: unknown = await res.json().catch(() => undefined);
  if (!res.ok) {
    const code = (data as { error?: unknown } | undefined)?.error;
    throw new ChatRequestError(typeof code === "string" ? code : `HTTP_${res.status}`);
  }
  return data as T;
}

const get = async <T>(path: string) => asJson<T>(await fetch(path, { credentials: "include", cache: "no-store" }));

const post = async <T>(path: string, body: unknown) =>
  asJson<T>(
    await fetch(path, {
      method: "POST",
      credentials: "include",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  );

export const getStore = () => get<StoreView>("/api/store");
export const getChat = () => get<ChatView>("/api/chat");
export const getActivity = () => get<{ entries: ActivityEntry[] }>("/api/activity");
export const sendMessage = (message: string) => post<ChatView>("/api/chat", { message });
export const openCheckout = () => post<ChatView>("/api/chat/checkout", {});
export const resetChat = () => post<ChatView>("/api/chat/reset", {});
