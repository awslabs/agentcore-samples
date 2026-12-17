/**
 * The buyer's watch: approve the limit, save a card, then see the store work on its own.
 *
 * After the card is saved the buyer has nothing left to do. The page only shows what the backend
 * reports, polling while the watch is open: the store decides when to buy and charges the card
 * with nobody at the screen.
 */
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { approvalRejected, getWatch, RequestError, saveCardPage, stopWatch, type WatchView } from "./api.js";
import { formatCountdown, formatMoney, styles } from "./format.js";

type Approval = { name: "idle" } | { name: "open" } | { name: "redirecting" } | { name: "message"; text: string };

export function WatchCard({ watch, onChange }: { watch: WatchView; onChange: (next: WatchView | null) => void }) {
  const [approval, setApproval] = useState<Approval>({ name: "idle" });
  const [error, setError] = useState("");
  const container = useRef<HTMLDivElement>(null);
  const limit = formatMoney(watch.ceiling);

  // Mount the approval widget once the container is on the page.
  useEffect(() => {
    const el = container.current;
    if (approval.name !== "open" || !el) return;
    const abort = new AbortController();
    // Load the approval module, and with it the Buyer Approval SDK, only now, as the starter does:
    // if the SDK isn't installed, this step fails instead of the whole page.
    import("./approval.js")
      .then(({ approveLimit }) => approveLimit(el, abort.signal))
      .then(async (outcome) => {
        if (outcome.status === "CONFIRMED") {
          setApproval({ name: "redirecting" });
          // Send the buyer to the provider's page to save a card. It sends them back here.
          window.location.assign(await saveCardPage({ paymentIntentId: outcome.paymentIntentId, paymentIntentVersion: outcome.paymentIntentVersion }));
        } else if (outcome.status === "REJECTED") {
          // The shop ends a watch whose approval the buyer cancelled, rather than asking again.
          setApproval({ name: "message", text: "You cancelled the approval. Nothing is set up yet." });
          onChange(await approvalRejected());
        } else if (outcome.status === "EXPIRED") {
          setApproval({ name: "message", text: "The approval timed out before you approved." });
        } else {
          setApproval({ name: "message", text: "The approval couldn't load. Try again in a moment." });
        }
      })
      .catch(async (err: unknown) => {
        if ((err as { name?: unknown }).name === "AbortError") {
          // The widget was closed before it answered, but AgentCore may already hold the buyer's
          // decision. The backend reads it on its next check: show where the watch is now.
          onChange(await getWatch().catch(() => watch));
          return;
        }
        setApproval({ name: "message", text: errorText(err) });
        // The backend may have moved the watch on: ended it because the buyer had cancelled its
        // approval, or recorded the approval before the save-card page failed to open, when the
        // page offers Save a card to try again. Show where it is.
        const next = await getWatch().catch(() => watch);
        if (next?.state === "SAVE_CARD") setError(errorText(err));
        onChange(next);
      });
    return () => abort.abort();
  }, [approval.name]);

  async function goToSaveCard() {
    setError("");
    try {
      window.location.assign(await saveCardPage());
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function stop() {
    setError("");
    try {
      onChange(await stopWatch());
    } catch (err) {
      setError(errorText(err));
    }
  }

  const canStop = watch.state === "APPROVE" || watch.state === "SAVE_CARD" || watch.state === "WATCHING";

  return (
    <section aria-label="Your watch" style={styles.card}>
      <h2 style={{ marginTop: 0 }}>{watch.productName}</h2>
      <p style={{ margin: "0 0 8px" }}>
        Your limit: <strong>{limit}</strong>. Today: {formatMoney(watch.todayPrice)}, {watch.inStock ? "in stock" : "out of stock"}.
      </p>

      {watch.state === "APPROVE" && (
        <>
          <p style={{ margin: "0 0 12px" }}>
            Approve up to {limit}, then save a card. Nothing is charged until the shop buys it for you.
          </p>
          {approval.name === "idle" && (
            <button type="button" style={styles.primaryButton} onClick={() => setApproval({ name: "open" })}>
              Approve up to {limit}
            </button>
          )}
          {approval.name === "message" && (
            <>
              <p style={{ margin: "0 0 12px" }}>{approval.text}</p>
              <button type="button" style={styles.primaryButton} onClick={() => setApproval({ name: "open" })}>
                Try again
              </button>
            </>
          )}
          {approval.name === "redirecting" && <p>Taking you to save a card…</p>}
          {approval.name === "open" && <div ref={container} style={{ marginTop: 8 }} />}
        </>
      )}

      {watch.state === "SAVE_CARD" && (
        <>
          <p style={{ margin: "0 0 12px" }}>You approved up to {limit}. Save a card to finish setting up the watch.</p>
          <button type="button" style={styles.primaryButton} onClick={() => void goToSaveCard()}>
            Save a card
          </button>
        </>
      )}

      {watch.state === "WATCHING" && (
        <p style={{ margin: "0 0 12px" }}>
          We&apos;re watching. When it&apos;s in stock at {limit} or less, we buy it for you and charge your saved card.
          The watch ends in {formatCountdown(watch.secondsLeft ?? 0)}.
        </p>
      )}

      {watch.state === "BUYING" && (
        <p style={{ margin: 0 }}>
          {watch.checking
            ? "We're checking whether the payment went through. You won't be charged twice."
            : "We're buying it for you now…"}
        </p>
      )}

      {watch.state === "BOUGHT" && (
        <p style={{ ...banner, margin: 0 }}>
          We bought it for you for <strong>{watch.paid ? formatMoney(watch.paid) : ""}</strong>. Your order reference is{" "}
          <strong>{watch.orderReference}</strong>.
        </p>
      )}

      {watch.state === "DECLINED" && (
        <p style={styles.errorBox}>Your bank declined the payment, and nothing was charged. Ask the assistant again to watch it with another card.</p>
      )}
      {watch.state === "NEEDS_BUYER" && (
        <p style={styles.errorBox}>Your bank wants you to confirm this payment, which the shop can&apos;t do for you. Nothing was charged.</p>
      )}
      {watch.state === "CARD_FAILED" && (
        <p style={styles.errorBox}>Your card wasn&apos;t saved, and nothing was set up. Ask the assistant again to start a new watch.</p>
      )}
      {watch.state === "CHARGE_FAILED" && (
        <p style={styles.errorBox}>We couldn&apos;t charge your card, and the watch has ended. Ask the assistant again to start a new watch.</p>
      )}
      {watch.state === "EXPIRED" && (
        <p style={styles.errorBox}>The watch ended before it was ready to buy. Nothing was charged, and your saved card was removed.</p>
      )}
      {watch.state === "STOPPED" && <p style={styles.muted}>You stopped this watch. Nothing was charged.</p>}
      {watch.state === "REJECTED" && (
        <p style={styles.muted}>You cancelled the approval, and nothing was set up or charged. Ask the assistant again to start a new watch.</p>
      )}

      {canStop && (
        <button type="button" style={{ ...styles.linkButton, marginTop: 12 }} onClick={() => void stop()}>
          Stop watching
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
    case "APPROVAL_MISMATCH":
      return "That approval was for a different watch. Approve again.";
    case "APPROVAL_REJECTED":
      return "You cancelled the approval, and this watch has ended. Ask the assistant again to start a new one.";
    case "APPROVAL_CONFIRMED":
      return "You've already approved this watch. Save a card to finish setting it up.";
    case "WRONG_STATE":
      return "The watch has moved on. Reload the page to see where it is.";
    case "AGENTCORE_NOT_CONFIGURED":
      return "The shop isn't set up to take payments yet.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

const banner: CSSProperties = { border: "1px solid #b6d4c3", background: "#f1f8f4", borderRadius: 8, padding: 12 };
