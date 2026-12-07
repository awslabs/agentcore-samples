/** The page's calls to the demo's backend routes. */

export type Money = { value: string; currency: string };
export type Product = { id: string; name: string; description: string; price: Money; inStock: boolean };
export type Shop = { store: { name: string }; watchMinutes: number; products: Product[] };

export type WatchState =
  | "APPROVE"
  | "SAVE_CARD"
  | "WATCHING"
  | "BUYING"
  | "BOUGHT"
  | "DECLINED"
  | "NEEDS_BUYER"
  | "CARD_FAILED"
  | "CHARGE_FAILED"
  | "EXPIRED"
  | "STOPPED"
  | "REJECTED";

/** The buyer's watch, as the backend describes it. */
export type WatchView = {
  state: WatchState;
  productName: string;
  ceiling: Money;
  todayPrice: Money;
  inStock: boolean;
  /** While APPROVE, SAVE_CARD or WATCHING: seconds until the watch ends. */
  secondsLeft: number | null;
  paid?: Money;
  orderReference?: string;
  /** While BUYING: the shop hasn't heard yet whether the charge went through. */
  checking?: boolean;
};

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

const get = async <T>(path: string) => asJson<T>(await fetch(path, { credentials: "include" }));
const post = async <T>(path: string, body: unknown = {}) =>
  asJson<T>(
    await fetch(path, {
      method: "POST",
      credentials: "include",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  );

export const getShop = () => get<Shop>("/api/shop");
export const getWatch = async () => (await get<{ watch: WatchView | null }>("/api/watch")).watch;
export const askAgent = (prompt: string) =>
  post<{ summary: string; watching: boolean; watch: WatchView | null }>("/api/agent/watch", { prompt });
export const approvalUrl = async () => (await post<{ buyerApprovalUrl: string }>("/api/watch/approval-url")).buyerApprovalUrl;
/** The buyer cancelled in the approval widget. The backend ends the watch if AgentCore agrees. */
export const approvalRejected = async () => (await post<{ watch: WatchView | null }>("/api/watch/approval-rejected")).watch;
/** After CONFIRMED, pass what the widget returned. To go back to the page later, pass nothing. */
export const saveCardPage = async (confirmed: { paymentIntentId: string; paymentIntentVersion: number } | Record<string, never> = {}) =>
  (await post<{ setupCheckoutUrl: string }>("/api/watch/save-card", confirmed)).setupCheckoutUrl;
export const cardSaved = async () => (await post<{ watch: WatchView | null }>("/api/watch/card-saved")).watch;
export const stopWatch = async () => (await post<{ watch: WatchView | null }>("/api/watch/stop")).watch;
export const updateProduct = async (id: string, change: { priceCents: number; inStock: boolean }) =>
  (await post<{ watch: WatchView | null }>(`/api/store/products/${encodeURIComponent(id)}`, change)).watch;
