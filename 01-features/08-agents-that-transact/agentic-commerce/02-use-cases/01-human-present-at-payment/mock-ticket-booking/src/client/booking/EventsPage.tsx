/**
 * The storefront.
 *
 * The buyer says what they'd like to go to, and the agent in the backend picks an event and the
 * backend holds the tickets. The page shows the agent's reply, the hold and its countdown, then
 * hands over to the checkout. The page never sets a price, a quantity or an amount: the hold is
 * kept by the server, and only the agent's selection creates one.
 */
import { useCallback, useEffect, useState, type CSSProperties } from "react";
import { BookingRequestError, MAX_PROMPT_CHARS, getListings, runAgent, type Listings } from "./api.js";
import { formatCountdown, formatMoney, ticketCount, type HoldState } from "./useHold.js";

type Phase =
  | { name: "loading" }
  | { name: "unavailable" }
  | { name: "ready" }
  | { name: "thinking" }
  | { name: "answered"; held: boolean }
  | { name: "error"; message: string };

const EXAMPLES = [
  "Two tickets for some live music, under $100 in total.",
  "Something hands-on for me and a friend.",
  "A cheap morning out for a family of four.",
];

/** Buyer-facing text for the backend's error codes. */
function errorMessage(err: unknown): string {
  const code = err instanceof BookingRequestError ? err.code : "";
  switch (code) {
    case "PROMPT_TOO_LONG":
      return `That's a long request. Try describing it in under ${MAX_PROMPT_CHARS} characters.`;
    case "PROMPT_REQUIRED":
      return "Tell the assistant what you'd like to go to first.";
    case "PAYMENT_IN_PROGRESS":
      return "You're paying for the tickets you hold. They can't be swapped for others until that payment ends.";
    case "SEATS_TAKEN":
      return "Those seats went while the assistant was choosing. Try asking again.";
    case "AGENT_FAILED":
      return "The assistant couldn't find tickets just now. Try again in a moment.";
    default:
      return "Something went wrong. Try again in a moment.";
  }
}

export function EventsPage({ hold: holdState, onCheckout }: { hold: HoldState; onCheckout: () => void }) {
  const { hold, secondsLeft, show } = holdState;
  const [phase, setPhase] = useState<Phase>({ name: "loading" });
  const [listings, setListings] = useState<Listings | null>(null);
  const [prompt, setPrompt] = useState("");
  const [summary, setSummary] = useState("");

  const loadListings = useCallback(() => {
    return getListings().then(setListings);
  }, []);

  useEffect(() => {
    let active = true;
    getListings()
      .then((loaded) => {
        if (!active) return;
        setListings(loaded);
        setPhase({ name: "ready" });
      })
      .catch(() => {
        if (active) setPhase({ name: "unavailable" });
      });
    return () => {
      active = false;
    };
  }, []);

  // Seats come back on sale when a hold ends and go when it's booked, so reload the listing then.
  const holdStatus = hold?.state;
  useEffect(() => {
    if (holdStatus) loadListings().catch(() => {});
  }, [holdStatus, loadListings]);

  async function ask(text: string) {
    const request = text.trim();
    if (!request) return;
    setPrompt(request);
    // Clear the last reply, so a request that fails doesn't show it again under the error.
    setSummary("");
    setPhase({ name: "thinking" });
    try {
      const result = await runAgent(request);
      setSummary(result.summary);
      show(result.hold);
      setPhase({ name: "answered", held: result.held });
      loadListings().catch(() => {});
    } catch (err) {
      setPhase({ name: "error", message: errorMessage(err) });
    }
  }

  if (phase.name === "loading") return <main style={page}>Loading…</main>;
  if (phase.name === "unavailable" || !listings) {
    return (
      <main style={page}>
        <p role="alert" style={errorBox}>
          The store isn&apos;t available right now. Try again in a moment.
        </p>
      </main>
    );
  }

  const thinking = phase.name === "thinking";
  const showReply = phase.name === "answered" || phase.name === "error";

  return (
    <main style={page}>
      <header>
        <h1 style={{ marginBottom: 4 }}>{listings.store.name}</h1>
        <p style={muted}>
          Tell the assistant what you&apos;d like to go to. It picks an event, and we hold the tickets
          for {listings.holdMinutes === 1 ? "1 minute" : `${listings.holdMinutes} minutes`} while you
          approve and pay.
        </p>
      </header>

      <section aria-label="Booking assistant" style={card}>
        <label htmlFor="prompt" style={{ fontWeight: 600 }}>
          What would you like to go to?
        </label>
        <textarea
          id="prompt"
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          maxLength={MAX_PROMPT_CHARS}
          rows={3}
          style={textarea}
          placeholder="For example: two tickets for some live music, under $100 in total."
        />
        <button
          type="button"
          onClick={() => void ask(prompt)}
          disabled={thinking || !prompt.trim()}
          aria-busy={thinking}
          style={primaryButton}
        >
          {thinking ? "Finding tickets…" : "Ask the assistant"}
        </button>
        <p style={{ ...muted, margin: "12px 0 4px" }}>Or try one of these:</p>
        <ul style={exampleList}>
          {EXAMPLES.map((example) => (
            <li key={example}>
              <button type="button" onClick={() => void ask(example)} disabled={thinking} style={linkButton}>
                {example}
              </button>
            </li>
          ))}
        </ul>
      </section>

      {/* Always rendered, so screen readers announce the reply and the hold when they change. */}
      <div aria-live="polite">
        {phase.name === "error" && (
          <p role="alert" style={{ ...errorBox, marginTop: 16 }}>
            {phase.message}
            {hold?.state === "HELD" ? " Your held tickets haven't changed." : ""}
          </p>
        )}

        {showReply && summary && (
          <section aria-label="The assistant's reply" style={card}>
            <p style={{ margin: 0 }}>{summary}</p>
          </section>
        )}

        {phase.name === "answered" && !phase.held && (
          <p style={{ ...muted, marginTop: 16 }}>
            The assistant didn&apos;t hold any tickets for that request. Try describing what you&apos;d like
            differently.
          </p>
        )}

        {hold && (
          <section aria-label="Your tickets" style={card}>
            <h2 style={{ marginTop: 0 }}>Your tickets</h2>
            <p style={{ margin: "0 0 4px" }}>
              <strong>{hold.eventName}</strong>, {hold.date} at {hold.time}, {hold.venue}
            </p>
            <p style={{ margin: "0 0 8px" }}>
              {ticketCount(hold.quantity)}, {formatMoney(hold.total.value, hold.total.currency)} in total
            </p>
            {hold.state === "HELD" && (
              <>
                <p style={{ margin: "0 0 12px" }}>
                  Held for you for another <strong>{formatCountdown(secondsLeft ?? 0)}</strong>. Approve and
                  start paying before then, or they go back on sale.
                </p>
                <button type="button" onClick={onCheckout} style={primaryButton}>
                  Pay for your tickets
                </button>
              </>
            )}
            {hold.state === "PAYING" && (
              <>
                <p style={{ margin: "0 0 12px" }}>
                  You&apos;ve started paying. These stay held for up to another{" "}
                  {formatCountdown(secondsLeft ?? 0)}.
                  {hold.canStartPayment ? "" : " The time to start a new payment for them has passed."}
                </p>
                {hold.canStartPayment && (
                  <button type="button" onClick={onCheckout} style={primaryButton}>
                    Back to checkout
                  </button>
                )}
              </>
            )}
            {hold.state === "BOOKED" && (
              <p style={{ margin: 0 }}>
                Booked. Your booking reference is <strong>{hold.bookingReference}</strong>.
              </p>
            )}
            {(hold.state === "EXPIRED" || hold.state === "REPLACED") && (
              <p style={{ ...errorBox, marginTop: 4 }}>
                This hold ran out, and the tickets went back on sale. Ask the assistant again to hold tickets.
              </p>
            )}
          </section>
        )}
      </div>

      <section aria-label="Events" style={{ marginTop: 24 }}>
        <h2>What&apos;s on</h2>
        <div style={grid}>
          {listings.events.map((event) => (
            <article key={event.id} style={eventCard}>
              <h3 style={{ margin: "0 0 4px", fontSize: "1rem" }}>{event.name}</h3>
              <p style={{ ...muted, margin: "0 0 4px" }}>
                {event.date} at {event.time}, {event.venue}
              </p>
              <p style={{ ...muted, margin: "0 0 8px", flex: 1 }}>{event.description}</p>
              <p style={{ margin: 0 }}>
                <strong>{formatMoney(event.price.value, event.price.currency)}</strong>
                <span style={muted}>
                  {" "}
                  · {event.seatsLeft > 0 ? `${event.seatsLeft} ${event.seatsLeft === 1 ? "seat" : "seats"} left` : "Sold out"}
                </span>
              </p>
            </article>
          ))}
        </div>
      </section>
    </main>
  );
}

const page: CSSProperties = {
  maxWidth: 720,
  margin: "2rem auto",
  padding: "0 1rem",
  fontFamily: "system-ui, sans-serif",
  lineHeight: 1.5,
};
const muted: CSSProperties = { color: "#555" };
const card: CSSProperties = { border: "1px solid #e3e3e3", borderRadius: 10, padding: 16, marginTop: 16 };
const errorBox: CSSProperties = {
  border: "1px solid #e0b4b4",
  background: "#fff6f6",
  color: "#9f3a38",
  borderRadius: 8,
  padding: 12,
  margin: 0,
};
const textarea: CSSProperties = {
  width: "100%",
  margin: "8px 0",
  padding: 8,
  fontFamily: "inherit",
  fontSize: "1rem",
  boxSizing: "border-box",
};
const primaryButton: CSSProperties = {
  padding: "8px 16px",
  border: "none",
  borderRadius: 8,
  background: "#146c43",
  color: "#fff",
  fontWeight: 600,
  cursor: "pointer",
};
const exampleList: CSSProperties = { listStyle: "none", padding: 0, margin: 0 };
const linkButton: CSSProperties = {
  border: "none",
  background: "none",
  color: "#146c43",
  cursor: "pointer",
  padding: "2px 0",
  textAlign: "left",
  textDecoration: "underline",
  font: "inherit",
};
const grid: CSSProperties = {
  display: "grid",
  gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))",
  gap: 12,
};
const eventCard: CSSProperties = {
  border: "1px solid #e3e3e3",
  borderRadius: 10,
  padding: 12,
  display: "flex",
  flexDirection: "column",
};
