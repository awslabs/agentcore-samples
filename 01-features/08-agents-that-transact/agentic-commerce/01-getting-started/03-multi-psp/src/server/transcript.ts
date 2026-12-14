/**
 * The chat transcript, held by the server.
 *
 * Amazon Pay finishes with a full-page redirect back to the store, which reloads the chat page.
 * Keeping the transcript on the server, like the cart, means the page can show the whole
 * conversation again after that reload and finish the payment inside it. Like the cart, there is
 * one transcript: the demo serves one shopper at a time, and a backend restart clears it.
 *
 * Entries:
 *   shopper    what the shopper typed
 *   assistant  the agent's reply, as plain text, with the cart when the reply changed it
 *   checkout   a checkout card: the starter's embedded checkout, opened on "How would you like to pay?"
 *   payment    the status AgentCore returned to the backend's AuthorizePaymentIntent, never
 *              anything the browser or the model said
 */
import type { Order } from "./cart.js";
import type { MethodLabel } from "./payment-methods.js";
import type { PaymentMethod } from "./starter.js";

/**
 * A checkout card is `open` until something ends it: a newer card replaces it, the cart changes,
 * or its payment completes.
 */
export type CheckoutCardState = "open" | "replaced" | "cart-changed" | "paid";

export type ChatEntry =
  | { id: string; kind: "shopper"; text: string }
  | { id: string; kind: "assistant"; text: string; order?: Order }
  /** `preferredMethod`: the method the buyer named in their own words, selected first on the card. */
  | { id: string; kind: "checkout"; state: CheckoutCardState; preferredMethod?: PaymentMethod }
  | { id: string; kind: "payment"; method?: MethodLabel; status: string };

/** One turn of conversation, as the agent's history. */
export type ChatTurn = { role: "user" | "assistant"; text: string };

const MAX_ENTRIES = 200;

export class Transcript {
  private items: ChatEntry[] = [];
  private nextId = 1;
  /** The last method the buyer named (see buyer-method.ts), for the next checkout card. */
  private preferred: PaymentMethod | undefined;

  /** Record the method the buyer named. Returns true when it differs from the one before. */
  setPreferredMethod(method: PaymentMethod): boolean {
    const changed = method !== this.preferred;
    this.preferred = method;
    return changed;
  }

  preferredMethod(): PaymentMethod | undefined {
    return this.preferred;
  }

  /** The entries, oldest first. Copies, so the caller can't change the transcript. */
  entries(): ChatEntry[] {
    return this.items.map((entry) => structuredClone(entry));
  }

  /**
   * Add one finished agent turn in a single step: what the shopper said, the reply, and a
   * checkout card when the turn offers checkout. A run that fails adds nothing, so the
   * conversation never holds a request without its reply.
   */
  addTurn(turn: { shopper: string; reply: string; order?: Order; cartChanged: boolean; offerCheckout: boolean }): void {
    if (turn.cartChanged) this.closeOpenCheckouts("cart-changed");
    this.push({ id: this.id(), kind: "shopper", text: turn.shopper });
    this.push({ id: this.id(), kind: "assistant", text: turn.reply, ...(turn.order ? { order: turn.order } : {}) });
    if (turn.offerCheckout) this.openCheckout();
  }

  /** Open a new checkout card. Any card still open is replaced by it. */
  openCheckout(): void {
    this.closeOpenCheckouts("replaced");
    this.push({ id: this.id(), kind: "checkout", state: "open", ...(this.preferred ? { preferredMethod: this.preferred } : {}) });
  }

  hasOpenCheckout(): boolean {
    return this.items.some((entry) => entry.kind === "checkout" && entry.state === "open");
  }

  /** End every open checkout card, for the reason given. */
  closeOpenCheckouts(state: Exclude<CheckoutCardState, "open">): void {
    for (const entry of this.items) {
      if (entry.kind === "checkout" && entry.state === "open") entry.state = state;
    }
  }

  /** The status the backend got from AuthorizePaymentIntent. */
  addPayment(payment: { method?: MethodLabel | undefined; status: string }): void {
    this.push({ id: this.id(), kind: "payment", status: payment.status, ...(payment.method ? { method: payment.method } : {}) });
  }

  /**
   * The conversation for the agent: the last `maxTurns` exchanges, starting with the shopper
   * and alternating, as the model expects.
   */
  history(maxTurns = 8): ChatTurn[] {
    const turns: ChatTurn[] = [];
    for (const entry of this.items) {
      if (entry.kind === "shopper") turns.push({ role: "user", text: entry.text });
      else if (entry.kind === "assistant" && turns.at(-1)?.role === "user") turns.push({ role: "assistant", text: entry.text });
    }
    // Keep complete exchanges only: drop a trailing request without a reply.
    if (turns.at(-1)?.role === "user") turns.pop();
    return turns.slice(-maxTurns * 2);
  }

  clear(): void {
    this.items = [];
    this.preferred = undefined;
  }

  private id(): string {
    return `e${this.nextId++}`;
  }

  private push(entry: ChatEntry): void {
    this.items.push(entry);
    if (this.items.length > MAX_ENTRIES) this.items = this.items.slice(-MAX_ENTRIES);
  }
}
