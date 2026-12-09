/**
 * The buyer's order: pay once, then see the shop work on its own.
 *
 * After paying, the buyer has nothing left to do. The page only shows what the backend reports,
 * polling while the payment is held: the shop decides when to charge, with nobody at the screen.
 */
import { useState, type CSSProperties } from "react";
import { cancelOrder, RequestError, type OrderView } from "./api.js";
import { formatCountdown, formatMoney, styles } from "./format.js";

export function OrderCard({
  order,
  onChange,
  onPay,
}: {
  order: OrderView;
  onChange: (next: OrderView | null) => void;
  /** Open the checkout for this order. */
  onPay: () => void;
}) {
  const [error, setError] = useState("");
  const price = formatMoney(order.price);

  async function cancel() {
    setError("");
    try {
      onChange(await cancelOrder());
    } catch (err) {
      setError(errorText(err));
    }
  }

  const canCancel = order.state === "PAY" || order.state === "WAITING";

  return (
    <section aria-label="Your order" style={styles.card}>
      <h2 style={{ marginTop: 0 }}>{order.productName}</h2>
      <p style={{ margin: "0 0 8px" }}>
        {price}, {order.inStock ? "in stock" : "out of stock"}.
      </p>

      {order.state === "PAY" && (
        <>
          <p style={{ margin: "0 0 12px" }}>
            Approve and pay {price}. Your card is only held for that amount, and charged when we send it.
          </p>
          <button type="button" style={styles.primaryButton} onClick={onPay}>
            Approve and pay {price}
          </button>
        </>
      )}

      {order.state === "WAITING" && (
        <p style={{ margin: "0 0 12px" }}>
          Your payment of {price} is held, not charged. When it&apos;s back in stock we send it and charge your card. If it
          isn&apos;t back in {formatCountdown(order.secondsLeft ?? 0)}, we release the hold.
        </p>
      )}

      {order.state === "CAPTURING" && (
        <p style={{ margin: 0 }}>
          {order.checking
            ? "We're checking whether the payment went through. You won't be charged twice."
            : "It's back in stock. We're charging your card now…"}
        </p>
      )}

      {order.state === "BOUGHT" && (
        <p style={{ ...banner, margin: 0 }}>
          It&apos;s on its way. We charged <strong>{order.paid ? formatMoney(order.paid) : price}</strong>, and your order
          reference is <strong>{order.orderReference}</strong>.
        </p>
      )}

      {order.state === "CAPTURE_FAILED" && (
        <p style={styles.errorBox}>We couldn&apos;t take the payment, so the order has ended and the hold was released.</p>
      )}
      {order.state === "EXPIRED" && (
        <p style={styles.errorBox}>It didn&apos;t come back in time. Nothing was charged, and the hold was released.</p>
      )}
      {order.state === "CANCELLED" && <p style={styles.muted}>You cancelled this order. Nothing was charged.</p>}

      {canCancel && (
        <button type="button" style={{ ...styles.linkButton, marginTop: 12 }} onClick={() => void cancel()}>
          Cancel order
        </button>
      )}
      {error && (
        <p role="alert" style={{ ...styles.errorBox, marginTop: 12 }}>
          {error}
        </p>
      )}
    </section>
  );
}

function errorText(err: unknown): string {
  const code = err instanceof RequestError ? err.code : "";
  switch (code) {
    case "WRONG_STATE":
      return "The order has moved on. Reload the page to see where it is.";
    case "AGENTCORE_NOT_CONFIGURED":
      return "The shop isn't set up to take payments yet.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

const banner: CSSProperties = { border: "1px solid #b6d4c3", background: "#f1f8f4", borderRadius: 8, padding: 12 };
