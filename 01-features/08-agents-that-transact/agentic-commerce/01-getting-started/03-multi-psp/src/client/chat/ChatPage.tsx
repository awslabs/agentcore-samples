/**
 * The chat page.
 *
 * The shopper talks to the agent, which builds a cart in the backend and then asks how they want
 * to pay. The page shows the conversation, a cart card under each reply that changed the cart,
 * and a checkout card where the agent offered payment: the starter's embedded checkout, which
 * opens on "How would you like to pay?".
 *
 * The page never sets a price, an amount, a PSP or wallet, or a connector. The server holds the
 * cart and the conversation, and only the agent's tools change the cart. The agent's replies are
 * shown as text, never as HTML. Because the server holds the conversation, it survives Amazon
 * Pay's full-page redirect: when the page loads on the return, it shows the conversation again and
 * completes the payment in the card where it started.
 */
import { useCallback, useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import type { RedirectReturn } from "@starter/client/checkout/redirect-return.js";
import {
  ChatRequestError,
  MAX_MESSAGE_CHARS,
  getChat,
  getStore,
  openCheckout,
  resetChat,
  sendMessage,
  type ChatEntry,
  type ChatView,
  type Order,
  type StoreView,
} from "./api.js";
import { ActivityPanel } from "./ActivityPanel.js";
import { CheckoutCard } from "./CheckoutCard.js";
import { RETURN_CARD_ID, liveCheckoutId, returnCardId } from "./live-checkout.js";

type Phase = "loading" | "unavailable" | "ready" | "thinking";

/** Shopper-facing text for the backend's error codes. */
function errorMessage(err: unknown): string {
  const code = err instanceof ChatRequestError ? err.code : "";
  switch (code) {
    case "MESSAGE_TOO_LONG":
      return `That's a long message. Try saying it in under ${MAX_MESSAGE_CHARS} characters.`;
    case "MESSAGE_REQUIRED":
      return "Type what you're shopping for first.";
    case "AGENT_FAILED":
      return "The assistant couldn't answer just now. Your cart hasn't changed. Try again in a moment.";
    case "AGENT_BUSY":
      return "The assistant is still working on your last message.";
    case "CART_CHANGED":
      return "Your cart changed while the assistant was working, so it left it as it is. Ask again.";
    case "CART_EMPTY":
      return "Your cart is empty.";
    case "CHECKOUT_IN_PROGRESS":
      return "A checkout is still starting. Try New conversation again in a moment.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

const CLOSED_NOTES: Record<string, string> = {
  replaced: "This checkout was replaced by a newer one.",
  "cart-changed": "This checkout closed because the cart changed.",
  paid: "Paid. See the status below.",
  open: "Checkout open.",
};

function formatMoney(value: string, currency: string): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(Number(value));
}

/** Display only: the line total the shopper sees. The server computes the amounts it charges. */
function lineTotal(line: Order["lineItems"][number]): string {
  const cents = Math.round(Number(line.amount.value) * 100) * line.quantity;
  return formatMoney((cents / 100).toFixed(2), line.amount.currency);
}

function CartCard({ order, onCheckout }: { order: Order; onCheckout?: (() => void) | undefined }) {
  if (order.lineItems.length === 0) {
    return <div className="card cart-card muted">Your cart is empty.</div>;
  }
  return (
    <div className="card cart-card" aria-label="Cart">
      <table>
        <tbody>
          {order.lineItems.map((line) => (
            <tr key={line.sku}>
              <td>
                {line.name}
                {line.quantity > 1 && (
                  <span className="muted small">
                    {" "}
                    × {line.quantity} at {formatMoney(line.amount.value, line.amount.currency)}
                  </span>
                )}
              </td>
              <td className="num">{lineTotal(line)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th>Total</th>
            <th className="num">{formatMoney(order.totalAmount.value, order.totalAmount.currency)}</th>
          </tr>
        </tfoot>
      </table>
      {onCheckout && (
        <button type="button" className="button button--secondary" onClick={onCheckout}>
          Check out
        </button>
      )}
    </div>
  );
}

function PaymentNote({ entry }: { entry: Extract<ChatEntry, { kind: "payment" }> }) {
  const paid = ["CAPTURED", "AUTHORIZED", "PARTIALLY_CAPTURED"].includes(entry.status);
  return (
    <p className={`payment-note ${paid ? "payment-note--paid" : "payment-note--unpaid"}`} role="status">
      <strong>{entry.status}</strong>
      {entry.method ? ` · ${entry.method}` : ""}
      <span className="muted small"> Status from AuthorizePaymentIntent, reported by the store&apos;s backend.</span>
    </p>
  );
}

export function ChatPage({ redirectReturn }: { redirectReturn: RedirectReturn | null }) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [store, setStore] = useState<StoreView | null>(null);
  const [view, setView] = useState<ChatView | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  /** The card a provider's return completes in, chosen once when the page loads on a return. */
  const [returnCard, setReturnCard] = useState<string | null>(null);
  /** Cards that were live in this page view. */
  const [liveHere, setLiveHere] = useState<ReadonlySet<string>>(new Set());
  /**
   * The buyer submitted the PSP's or wallet's form and the outcome isn't in yet. New conversation,
   * or a message that changes the cart and closes the card, would unmount the card and stop the page
   * completing a payment that may already have happened, so both wait.
   */
  const [paymentInProgress, setPaymentInProgress] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([getStore(), getChat()])
      .then(([loadedStore, loadedChat]) => {
        if (!active) return;
        setStore(loadedStore);
        setView(loadedChat);
        if (redirectReturn) setReturnCard(returnCardId(loadedChat.entries));
        setPhase("ready");
      })
      .catch(() => {
        if (active) setPhase("unavailable");
      });
    return () => {
      active = false;
    };
    // Runs once per page load: `redirectReturn` is read once, before the first render.
  }, []);

  const entries = view?.entries ?? [];
  const live = liveCheckoutId(entries, liveHere, returnCard);

  useEffect(() => {
    if (live && !liveHere.has(live)) setLiveHere((seen) => new Set(seen).add(live));
  }, [live, liveHere]);

  const refresh = useCallback(() => {
    getChat()
      .then(setView)
      .catch(() => {});
  }, []);

  async function act(action: () => Promise<ChatView>, thinking = false) {
    setError(null);
    if (thinking) setPhase("thinking");
    try {
      setView(await action());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setPhase("ready");
    }
  }

  function ask(text: string) {
    const message = text.trim();
    if (!message || phase === "thinking" || paymentInProgress) return;
    setDraft("");
    void act(() => sendMessage(message), true);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    ask(draft);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      ask(draft);
    }
  }

  if (phase === "loading") return <main className="page">Loading…</main>;
  if (phase === "unavailable" || !store || !view) {
    return (
      <main className="page">
        <p role="alert" className="alert">
          The store isn&apos;t available right now. Check that the backend is running, then reload.
        </p>
      </main>
    );
  }

  const thinking = phase === "thinking";
  const hasOpenCard = entries.some((entry) => entry.kind === "checkout" && entry.state === "open");
  // "Check out" shows on the latest cart card while the cart has something in it and no checkout
  // is open, in case the agent didn't offer payment itself.
  const latestCartId = entries.filter((entry) => entry.kind === "assistant" && entry.order).at(-1)?.id;
  const canCheckOut = view.order.lineItems.length > 0 && !hasOpenCard && live === undefined;
  const checkoutCard = (id: string, preferredMethod?: "CARD" | "PAYPAL" | "AMAZON_PAY") => (
    <CheckoutCard
      key={id}
      storeName={store.store.name}
      redirectReturn={id === returnCard ? redirectReturn : null}
      onStatus={refresh}
      onPaymentInProgress={setPaymentInProgress}
      preferredMethod={preferredMethod}
    />
  );

  return (
    <div className="layout">
      <main className="page" aria-label="Shopping assistant">
        <header className="page__header">
          <div>
            <h1>{store.store.name}</h1>
            <p className="muted">
              Tell the assistant what you&apos;re after. It builds your cart, then asks how you&apos;d like to pay: credit or debit card,
              PayPal or Amazon Pay, whichever this store has set up.
            </p>
          </div>
          <button
            type="button"
            className="button button--ghost"
            onClick={() => void act(resetChat)}
            disabled={thinking || paymentInProgress}
          >
            New conversation
          </button>
        </header>

        <ol className="transcript" aria-live="polite">
          {entries.length === 0 && (
            <li className="bubble bubble--assistant">
              Hi! I can put together coffee and brewing gear for you. What are you looking for?
            </li>
          )}
          {entries.map((entry) => {
            switch (entry.kind) {
              case "shopper":
                return (
                  <li key={entry.id} className="bubble bubble--shopper">
                    {entry.text}
                  </li>
                );
              case "assistant":
                return (
                  <li key={entry.id} className="turn">
                    <div className="bubble bubble--assistant">{entry.text}</div>
                    {entry.order && (
                      <CartCard
                        order={entry.order}
                        onCheckout={entry.id === latestCartId && canCheckOut ? () => void act(openCheckout) : undefined}
                      />
                    )}
                  </li>
                );
              case "checkout":
                return (
                  <li key={entry.id} className="turn">
                    {entry.id === live ? checkoutCard(entry.id, entry.preferredMethod) : <p className="muted small closed-note">{CLOSED_NOTES[entry.state]}</p>}
                  </li>
                );
              case "payment":
                return (
                  <li key={entry.id}>
                    <PaymentNote entry={entry} />
                  </li>
                );
            }
          })}
          {live === RETURN_CARD_ID && <li className="turn">{checkoutCard(RETURN_CARD_ID)}</li>}
          {thinking && <li className="bubble bubble--assistant muted">Thinking…</li>}
        </ol>

        {error && (
          <p role="alert" className="alert">
            {error}
          </p>
        )}

        <form className="composer" onSubmit={onSubmit}>
          <label htmlFor="message" className="visually-hidden">
            Message the assistant
          </label>
          <textarea
            id="message"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onKeyDown}
            maxLength={MAX_MESSAGE_CHARS}
            rows={2}
            placeholder="For example: two ceramic mugs and a bag of house blend"
            disabled={thinking || paymentInProgress}
          />
          <button type="submit" className="button" disabled={thinking || paymentInProgress || !draft.trim()} aria-busy={thinking}>
            Send
          </button>
        </form>
        <ul className="chips" aria-label="Try one of these">
          {store.examples.map((example) => (
            <li key={example}>
              <button type="button" className="chip-button" onClick={() => ask(example)} disabled={thinking || paymentInProgress}>
                {example}
              </button>
            </li>
          ))}
        </ul>
      </main>

      <aside className="side">
        <ActivityPanel />
        <details className="card store-list">
          <summary>What&apos;s in the store</summary>
          <ul>
            {store.products.map((product) => (
              <li key={product.sku}>
                <span>{product.name}</span>
                <span className="muted">{formatMoney(product.price.value, product.price.currency)}</span>
              </li>
            ))}
          </ul>
        </details>
      </aside>
    </div>
  );
}
