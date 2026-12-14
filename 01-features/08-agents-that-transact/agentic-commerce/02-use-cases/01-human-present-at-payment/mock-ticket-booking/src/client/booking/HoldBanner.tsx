/**
 * What the buyer sees about their hold above the starter's checkout page: how long the tickets
 * stay held, that they stay held while the buyer pays, the booking once AgentCore reports the
 * payment captured, or that the hold ran out.
 *
 * The checkout page itself is the starter's, unchanged. When the backend refuses a step because
 * the hold has ended, that page shows the backend's error code, and this banner says in plain
 * words what happened and what to do.
 */
import type { CSSProperties } from "react";
import { formatCountdown, formatMoney, ticketCount, type HoldState } from "./useHold.js";

export function HoldBanner({ hold: { hold, secondsLeft } }: { hold: HoldState }) {
  return (
    <div role="status" aria-live="polite" style={{ maxWidth: 480, margin: "1rem auto 0", fontFamily: "system-ui, sans-serif" }}>
      {hold && <p style={hold.state === "EXPIRED" || hold.state === "REPLACED" ? ended : banner}>{message(hold, secondsLeft)}</p>}
    </div>
  );
}

function message(hold: NonNullable<HoldState["hold"]>, secondsLeft: number | null): string {
  const what = `${ticketCount(hold.quantity)} for ${hold.eventName} (${hold.date} at ${hold.time})`;
  switch (hold.state) {
    case "HELD":
      return `We're holding ${what} for another ${formatCountdown(secondsLeft ?? 0)}. Approve and start paying before then.`;
    case "PAYING":
      return hold.canStartPayment
        ? `Your ${ticketCount(hold.quantity)} stay held while you pay, for up to another ${formatCountdown(secondsLeft ?? 0)}.`
        : `Your ${ticketCount(hold.quantity)} stay held for up to another ${formatCountdown(secondsLeft ?? 0)} while you finish the payment you started. A new payment can't start now.`;
    case "BOOKED":
      return `You're booked: ${what}, ${formatMoney(hold.total.value, hold.total.currency)}. Your booking reference is ${hold.bookingReference ?? ""}.`;
    case "EXPIRED":
      return `Your hold on ${what} ran out, and the tickets went back on sale. Go back to the events to hold tickets again.`;
    case "REPLACED":
      return "You've held other tickets since, and these went back on sale. Go back to the events to pay for your new hold.";
  }
}

const banner: CSSProperties = {
  border: "1px solid #b6d4c3",
  background: "#f1f8f4",
  borderRadius: 8,
  padding: 12,
  margin: 0,
};
const ended: CSSProperties = {
  border: "1px solid #e0b4b4",
  background: "#fff6f6",
  color: "#9f3a38",
  borderRadius: 8,
  padding: 12,
  margin: 0,
};
