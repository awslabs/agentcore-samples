/**
 * The storefront: the shopper says what they want, the agent in the backend builds a cart, and
 * the page shows the agent's reply and the cart before handing over to the checkout. The page
 * never sets a price or an amount. The server holds the cart, and only the agent's tool changes it.
 */
import { useState, type CSSProperties } from "react";
import { STORE_NAME } from "../../store.js";
import { MAX_PROMPT_CHARS, ShopRequestError, runAgent, type Order } from "./api.js";

/** Shopper-facing text for the backend's error codes. */
function errorMessage(err: unknown): string {
  switch (err instanceof ShopRequestError ? err.code : "") {
    case "PROMPT_TOO_LONG":
      return `That's a long request. Try describing it in under ${MAX_PROMPT_CHARS} characters.`;
    case "AGENT_FAILED":
      return "The assistant couldn't build a cart just now. Try again in a moment.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

export function StorefrontPage({ onCheckout }: { onCheckout: () => void }) {
  const [prompt, setPrompt] = useState("");
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ summary: string; order: Order } | null>(null);

  async function ask() {
    setThinking(true);
    setError("");
    try {
      setResult(await runAgent(prompt.trim()));
    } catch (err) {
      // The server keeps the previous cart, so the page keeps showing it next to the error.
      setError(errorMessage(err));
    } finally {
      setThinking(false);
    }
  }

  const order = result?.order;
  const hasCart = order !== undefined && order.lineItems.length > 0;

  return (
    <main style={page}>
      <h1 style={{ marginBottom: 4 }}>{STORE_NAME}</h1>
      <p style={muted}>
        Tell the assistant what you&apos;re shopping for. It puts a cart together, and you review it before you pay.
      </p>

      <label htmlFor="prompt" style={{ fontWeight: 600 }}>
        What are you shopping for?
      </label>
      <textarea
        id="prompt"
        value={prompt}
        onChange={(event) => setPrompt(event.target.value)}
        maxLength={MAX_PROMPT_CHARS}
        rows={3}
        style={textarea}
        placeholder="For example: I'm getting into trail running and have about $150 to spend."
      />
      <button
        type="button"
        onClick={() => void ask()}
        disabled={thinking || !prompt.trim()}
        aria-busy={thinking}
        style={button}
      >
        {thinking ? "Building your cart…" : "Ask the assistant"}
      </button>

      {/* Always rendered, so screen readers announce the reply and the cart when they arrive. */}
      <div aria-live="polite">
        {error && (
          <p role="alert" style={errorBox}>
            {error}
          </p>
        )}
        {result?.summary && <p style={card}>{result.summary}</p>}
        {result && !hasCart && (
          <p style={muted}>Nothing in the store matched that request. Try describing what you need differently.</p>
        )}
        {hasCart && (
          <section aria-label="Your cart" style={card}>
            <h2 style={{ marginTop: 0 }}>Your cart</h2>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <tbody>
                {order.lineItems.map((line) => (
                  <tr key={line.sku}>
                    <td style={{ padding: "4px 0" }}>
                      {line.name}
                      {line.quantity > 1 ? ` × ${line.quantity}` : ""}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {money(Number(line.amount.value) * line.quantity, line.amount.currency)}
                    </td>
                  </tr>
                ))}
                <tr>
                  <th style={{ textAlign: "left", paddingTop: 8 }}>Total</th>
                  <th style={{ textAlign: "right", paddingTop: 8 }}>
                    {money(Number(order.totalAmount.value), order.totalAmount.currency)}
                  </th>
                </tr>
              </tbody>
            </table>
            <button type="button" onClick={onCheckout} style={{ ...button, marginTop: 12 }}>
              Go to checkout
            </button>
          </section>
        )}
      </div>
    </main>
  );
}

/** Display only. The server computes the amounts it charges. */
function money(amount: number, currency: string): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(amount);
}

const page: CSSProperties = {
  maxWidth: 640,
  margin: "2rem auto",
  padding: "0 1rem",
  fontFamily: "system-ui, sans-serif",
  lineHeight: 1.5,
};
const muted: CSSProperties = { color: "#555" };
const card: CSSProperties = { border: "1px solid #e3e3e3", borderRadius: 10, padding: 16, marginTop: 16 };
const errorBox: CSSProperties = { ...card, borderColor: "#e0b4b4", background: "#fff6f6", color: "#9f3a38" };
const textarea: CSSProperties = { width: "100%", margin: "8px 0", padding: 8, font: "inherit", boxSizing: "border-box" };
const button: CSSProperties = {
  padding: "8px 16px",
  border: "none",
  borderRadius: 8,
  background: "#146c43",
  color: "#fff",
  fontWeight: 600,
  cursor: "pointer",
};
