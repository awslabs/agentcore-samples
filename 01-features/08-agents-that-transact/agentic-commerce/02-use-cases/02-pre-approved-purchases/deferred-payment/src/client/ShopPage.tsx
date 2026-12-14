/**
 * The shop page.
 *
 * The buyer tells the assistant what to buy and the most they'll pay. The agent in the backend
 * sets up the watch, and the buyer approves the limit and saves a card. From then on the store
 * buys on its own. The page never sets a price or an amount, and it isn't involved when the money
 * moves: it shows what the backend reports.
 */
import { useCallback, useEffect, useState } from "react";
import { MAX_PROMPT_CHARS, RequestError, askAgent, cardSaved, getShop, getWatch, type Shop, type WatchView } from "./api.js";
import { StoreControls } from "./StoreControls.js";
import { WatchCard } from "./WatchCard.js";
import { formatMoney, styles } from "./format.js";

const EXAMPLES = [
  "Buy the espresso machine for me if it drops below $200.",
  "Get me the chef's knife when it's back in stock.",
  "I'd like the stand mixer if it ever goes under $280.",
];

/** While the watch is open, poll it, so the page shows the store buying with nobody pressing anything. */
const POLL_MS = 3000;

function agentErrorText(err: unknown): string {
  const code = err instanceof RequestError ? err.code : "";
  switch (code) {
    case "PROMPT_TOO_LONG":
      return `That's a long request. Try describing it in under ${MAX_PROMPT_CHARS} characters.`;
    case "PROMPT_REQUIRED":
      return "Tell the assistant what you'd like first.";
    case "WATCH_ACTIVE":
      return "You already have a watch you've approved. Stop it before starting another.";
    case "LIMIT_ABOVE_PRICE":
      return "The price changed while the assistant was choosing. Try asking again.";
    case "AGENT_FAILED":
      return "The assistant couldn't help just now. Try again in a moment.";
    case "AGENTCORE_NOT_CONFIGURED":
      return "The shop isn't set up to take payments yet.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

export function ShopPage() {
  const [shop, setShop] = useState<Shop | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [watch, setWatch] = useState<WatchView | null>(null);
  const [prompt, setPrompt] = useState("");
  const [thinking, setThinking] = useState(false);
  const [reply, setReply] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [loadedShop, loadedWatch] = await Promise.all([getShop(), getWatch()]);
      setShop(loadedShop);
      setWatch(loadedWatch);
      setUnavailable(false);
    } catch {
      setUnavailable(true);
    }
  }, []);

  useEffect(() => {
    // Back from the provider's save-card page: the backend reads the intent to see if a card was saved.
    const url = new URL(window.location.href);
    const back = url.searchParams.has("saved");
    if (back) window.history.replaceState(null, "", "/");
    (back ? cardSaved().catch(() => null) : Promise.resolve(null)).then(() => load());
  }, [load]);

  // Poll while the store can move the watch on by itself: including while it waits for approval,
  // since the backend picks up a decision whose answer the page never got.
  const open = watch?.state === "APPROVE" || watch?.state === "SAVE_CARD" || watch?.state === "WATCHING" || watch?.state === "BUYING";
  useEffect(() => {
    if (!open) return;
    const timer = setInterval(() => {
      getWatch().then(setWatch).catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [open]);

  async function ask(text: string) {
    const request = text.trim();
    if (!request) return;
    setPrompt(request);
    setThinking(true);
    setError("");
    try {
      const result = await askAgent(request);
      setReply(result.summary);
      setWatch(result.watch);
      if (!result.watching) setError("The assistant didn't set up a watch for that request. Try describing what you'd like differently.");
    } catch (err) {
      setError(agentErrorText(err));
    } finally {
      setThinking(false);
    }
  }

  function storeChanged(next: WatchView | null) {
    setWatch(next);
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

  const settingUp = watch?.state === "APPROVE" || watch?.state === "SAVE_CARD";

  return (
    <main style={styles.page}>
      <header>
        <h1 style={{ marginBottom: 4 }}>{shop.store.name}</h1>
        <p style={styles.muted}>
          Tell the assistant what you&apos;d like and the most you&apos;ll pay. You approve that amount and save a card,
          and we buy it for you once it&apos;s in stock at your price or less. Nothing is charged until then.
        </p>
      </header>

      <section aria-label="Shopping assistant" style={styles.card}>
        <label htmlFor="prompt" style={{ fontWeight: 600 }}>
          What should we buy for you?
        </label>
        <textarea
          id="prompt"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          maxLength={MAX_PROMPT_CHARS}
          rows={3}
          style={{ width: "100%", margin: "8px 0", padding: 8, font: "inherit", boxSizing: "border-box" }}
          placeholder="For example: buy the espresso machine for me if it drops below $200."
        />
        <button type="button" onClick={() => void ask(prompt)} disabled={thinking || settingUp || !prompt.trim()} aria-busy={thinking} style={styles.primaryButton}>
          {thinking ? "Setting up…" : "Ask the assistant"}
        </button>
        <p style={{ ...styles.muted, margin: "12px 0 4px" }}>Or try one of these:</p>
        <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {EXAMPLES.map((example) => (
            <li key={example}>
              <button type="button" onClick={() => void ask(example)} disabled={thinking || settingUp} style={styles.linkButton}>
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
        {watch && <WatchCard watch={watch} onChange={setWatch} />}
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
