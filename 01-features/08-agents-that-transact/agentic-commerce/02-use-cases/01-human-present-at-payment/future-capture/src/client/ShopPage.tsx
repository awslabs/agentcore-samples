/**
 * The shop page.
 *
 * The buyer tells the assistant what they'd like. The agent in the backend places the order, and
 * the buyer approves and pays in the checkout, which only holds the amount. From then on the shop
 * acts on its own. The page never sets a price or an amount, and it isn't involved when the money
 * moves: it shows what the backend reports.
 */
import { useCallback, useEffect, useState } from "react";
import { MAX_PROMPT_CHARS, RequestError, askAgent, getOrder, getShop, type OrderView, type Shop } from "./api.js";
import { OrderCard } from "./OrderCard.js";
import { StoreControls } from "./StoreControls.js";
import { formatMoney, styles } from "./format.js";

const EXAMPLES = [
  "Get me the stand mixer when it's back in stock.",
  "I'd like the chef's knife as soon as you have it again.",
  "Order the gooseneck kettle for me.",
];

function agentErrorText(err: unknown): string {
  const code = err instanceof RequestError ? err.code : "";
  switch (code) {
    case "PROMPT_TOO_LONG":
      return `That's a long request. Try describing it in under ${MAX_PROMPT_CHARS} characters.`;
    case "PROMPT_REQUIRED":
      return "Tell the assistant what you'd like first.";
    case "PAYMENT_HELD":
      return "You already have an order with a payment held. Cancel it before ordering something else.";
    case "AGENT_FAILED":
      return "The assistant couldn't help just now. Try again in a moment.";
    case "AGENTCORE_NOT_CONFIGURED":
      return "The shop isn't set up to take payments yet.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

export function ShopPage({
  order,
  onOrder,
  onPay,
}: {
  order: OrderView | null;
  onOrder: (order: OrderView | null) => void;
  /** Open the checkout for the order. */
  onPay: () => void;
}) {
  const [shop, setShop] = useState<Shop | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [thinking, setThinking] = useState(false);
  const [reply, setReply] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [loadedShop, loadedOrder] = await Promise.all([getShop(), getOrder()]);
      setShop(loadedShop);
      onOrder(loadedOrder);
      setUnavailable(false);
    } catch {
      setUnavailable(true);
    }
  }, [onOrder]);

  useEffect(() => {
    void load();
  }, [load]);

  async function ask(text: string) {
    const request = text.trim();
    if (!request) return;
    setPrompt(request);
    setThinking(true);
    setError("");
    try {
      const result = await askAgent(request);
      setReply(result.summary);
      onOrder(result.order);
      if (!result.ordered) setError("The assistant didn't place an order for that request. Try describing what you'd like differently.");
    } catch (err) {
      setError(agentErrorText(err));
    } finally {
      setThinking(false);
    }
  }

  function storeChanged(next: OrderView | null) {
    onOrder(next);
    getShop().then(setShop).catch(() => {});
  }

  if (unavailable) {
    return (
      <main style={styles.page}>
        <p role="alert" style={styles.errorBox}>
          The shop isn&apos;t available right now.
        </p>
        <button type="button" onClick={() => void load()} style={{ ...styles.primaryButton, marginTop: 12 }}>
          Try again
        </button>
      </main>
    );
  }
  if (!shop) return <main style={styles.page}>Loading…</main>;

  return (
    <main style={styles.page}>
      <header>
        <h1 style={{ marginBottom: 4 }}>{shop.store.name}</h1>
        <p style={styles.muted}>
          Out of stock? Tell the assistant what you&apos;d like. You approve and pay now, and we only hold the amount on
          your card. We charge it when it&apos;s back in stock, or release the hold if it isn&apos;t back within{" "}
          {shop.waitMinutes === 1 ? "1 minute" : `${shop.waitMinutes} minutes`}.
        </p>
      </header>

      <section aria-label="Shopping assistant" style={styles.card}>
        <label htmlFor="prompt" style={{ fontWeight: 600 }}>
          What would you like?
        </label>
        <textarea
          id="prompt"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          maxLength={MAX_PROMPT_CHARS}
          rows={3}
          style={{ width: "100%", margin: "8px 0", padding: 8, font: "inherit", boxSizing: "border-box" }}
          placeholder="For example: get me the stand mixer when it's back in stock."
        />
        <button type="button" onClick={() => void ask(prompt)} disabled={thinking || !prompt.trim()} aria-busy={thinking} style={styles.primaryButton}>
          {thinking ? "Ordering…" : "Ask the assistant"}
        </button>
        <p style={{ ...styles.muted, margin: "12px 0 4px" }}>Or try one of these:</p>
        <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {EXAMPLES.map((example) => (
            <li key={example}>
              <button type="button" onClick={() => void ask(example)} disabled={thinking} style={styles.linkButton}>
                {example}
              </button>
            </li>
          ))}
        </ul>
      </section>

      <div aria-live="polite">
        {error && (
          <p role="alert" style={{ ...styles.errorBox, marginTop: 16 }}>
            {error}
          </p>
        )}
        {reply && (
          <section aria-label="The assistant's reply" style={styles.card}>
            <p style={{ margin: 0 }}>{reply}</p>
          </section>
        )}
        {order && order.state !== "REPLACED" && <OrderCard order={order} onChange={onOrder} onPay={onPay} />}
      </div>

      <section aria-label="Products" style={{ marginTop: 24 }}>
        <h2>Products</h2>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(160px, 1fr))", gap: 12 }}>
          {shop.products.map((product) => (
            <article key={product.id} style={{ ...styles.card, marginTop: 0, padding: 12 }}>
              <h3 style={{ margin: "0 0 4px", fontSize: "1rem" }}>{product.name}</h3>
              <p style={{ ...styles.muted, margin: "0 0 8px" }}>{product.description}</p>
              <p style={{ margin: 0 }}>
                <strong>{formatMoney(product.price)}</strong>
                <span style={styles.muted}> · {product.inStock ? "In stock" : "Out of stock"}</span>
              </p>
            </article>
          ))}
        </div>
      </section>

      <StoreControls products={shop.products} onChange={storeChanged} />
    </main>
  );
}
