/**
 * The store's side: bring a product back in stock, or sell it out, as the merchant's inventory
 * system would. Each change makes the backend check the order at once, and charge it if the
 * product is back.
 */
import { useState, type CSSProperties } from "react";
import { setStock, type OrderView, type Product } from "./api.js";
import { styles } from "./format.js";

export function StoreControls({ products, onChange }: { products: Product[]; onChange: (order: OrderView | null) => void }) {
  return (
    <section aria-labelledby="store-controls" style={{ ...styles.card, background: "#fafafa" }}>
      <h2 id="store-controls" style={{ marginTop: 0, fontSize: "1.1rem" }}>
        Store controls
      </h2>
      <p style={{ ...styles.muted, marginTop: 0 }}>Change the stock, the way the store&apos;s own systems would.</p>
      {products.map((product) => (
        <ProductRow key={product.id} product={product} onChange={onChange} />
      ))}
    </section>
  );
}

function ProductRow({ product, onChange }: { product: Product; onChange: (order: OrderView | null) => void }) {
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  async function toggle() {
    setStatus("");
    setBusy(true);
    try {
      onChange(await setStock(product.id, !product.inStock));
    } catch {
      setStatus("Not updated");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={row}>
      <span style={{ fontWeight: 600 }}>{product.name}</span>
      <span>{product.inStock ? "In stock" : "Out of stock"}</span>
      <button type="button" onClick={() => void toggle()} disabled={busy} style={styles.primaryButton}>
        {product.inStock ? "Sell out" : "Restock"}
      </button>
      <span aria-live="polite" style={styles.muted}>
        {status}
      </span>
    </div>
  );
}

const row: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "180px 110px auto 1fr",
  alignItems: "center",
  gap: 12,
  padding: "6px 0",
};
