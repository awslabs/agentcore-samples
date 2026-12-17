/**
 * The store's side: change a product's price or stock, as the merchant's catalogue or inventory
 * system would. Each change makes the backend check the watch at once, and buy if it's ready.
 */
import { useState, type CSSProperties } from "react";
import { updateProduct, type Product, type WatchView } from "./api.js";
import { styles } from "./format.js";

export function StoreControls({ products, onChange }: { products: Product[]; onChange: (watch: WatchView | null) => void }) {
  return (
    <section aria-labelledby="store-controls" style={{ ...styles.card, background: "#fafafa" }}>
      <h2 id="store-controls" style={{ marginTop: 0, fontSize: "1.1rem" }}>
        Store controls
      </h2>
      <p style={{ ...styles.muted, marginTop: 0 }}>Change a price or the stock, the way the store&apos;s own systems would.</p>
      {products.map((product) => (
        <ProductRow key={product.id} product={product} onChange={onChange} />
      ))}
    </section>
  );
}

function ProductRow({ product, onChange }: { product: Product; onChange: (watch: WatchView | null) => void }) {
  const [price, setPrice] = useState(product.price.value);
  const [inStock, setInStock] = useState(product.inStock);
  const [status, setStatus] = useState("");
  const cents = Math.round(Number(price) * 100);
  const valid = /^\d+(\.\d{1,2})?$/.test(price.trim()) && cents >= 100;

  async function save() {
    setStatus("");
    try {
      onChange(await updateProduct(product.id, { priceCents: cents, inStock }));
      setStatus("Updated");
    } catch {
      setStatus("Not updated");
    }
  }

  const id = `price-${product.id}`;
  return (
    <div style={row}>
      <label htmlFor={id} style={{ fontWeight: 600 }}>
        {product.name}
      </label>
      <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
        $<input id={id} value={price} onChange={(event) => setPrice(event.target.value)} inputMode="decimal" style={input} />
      </span>
      <label style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <input type="checkbox" checked={inStock} onChange={(event) => setInStock(event.target.checked)} /> In stock
      </label>
      <button type="button" onClick={() => void save()} disabled={!valid} style={styles.primaryButton}>
        Update
      </button>
      <span aria-live="polite" style={styles.muted}>
        {status}
      </span>
    </div>
  );
}

const row: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "180px 110px 100px auto 1fr",
  alignItems: "center",
  gap: 12,
  padding: "6px 0",
};
const input: CSSProperties = { width: 80, padding: 6, font: "inherit" };
