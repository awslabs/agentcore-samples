/**
 * The shop, then the starter template's checkout page with a note about the order above it.
 *
 * The checkout page is imported from the starter template through the `@starter` alias, not
 * copied, and it charges the cart of the order the server keeps. The shop stays mounted while the
 * buyer is at checkout, so "Back to the shop" returns to the agent's reply and the order. Leaving
 * the checkout unmounts it, which ends an approval in progress.
 */
import { useCallback, useEffect, useState } from "react";
import { CheckoutPage } from "@starter/client/checkout/CheckoutPage.js";
import { getOrder, type OrderView } from "./api.js";
import { ShopPage } from "./ShopPage.js";
import { formatMoney, styles } from "./format.js";

/** While the shop is working on the order, poll it, so the page shows it acting with nobody pressing anything. */
const POLL_MS = 3000;

export function App() {
  const [atCheckout, setAtCheckout] = useState(false);
  const [order, setOrder] = useState<OrderView | null>(null);
  const refresh = useCallback(() => {
    getOrder().then(setOrder).catch(() => {});
  }, []);

  const working = order?.state === "WAITING" || order?.state === "CAPTURING" || (atCheckout && order?.state === "PAY");
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [working, refresh]);

  return (
    <>
      <div hidden={atCheckout}>
        <ShopPage order={order} onOrder={setOrder} onPay={() => setAtCheckout(true)} />
      </div>
      {atCheckout && (
        <>
          <nav aria-label="Store" style={{ maxWidth: 480, margin: "1.5rem auto 0", fontFamily: "system-ui, sans-serif" }}>
            <button
              type="button"
              onClick={() => {
                setAtCheckout(false);
                refresh();
              }}
              style={styles.linkButton}
            >
              Back to the shop
            </button>
          </nav>
          {order && <CheckoutNote order={order} />}
          <CheckoutPage />
        </>
      )}
    </>
  );
}

/** What paying here does, and, once the order has moved on, where to follow it. */
function CheckoutNote({ order }: { order: OrderView }) {
  return (
    <p style={{ maxWidth: 480, margin: "1rem auto 0", fontFamily: "system-ui, sans-serif", ...styles.muted }}>
      {order.state === "PAY"
        ? `Paying here only holds ${formatMoney(order.price)} on your card. We charge it when the product is in stock.`
        : "Go back to the shop to follow your order."}
    </p>
  );
}
