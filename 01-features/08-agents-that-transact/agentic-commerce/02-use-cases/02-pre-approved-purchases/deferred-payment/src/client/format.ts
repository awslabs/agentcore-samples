/** Formatting and shared styles for the page. */
import type { CSSProperties } from "react";
import type { Money } from "./api.js";

export function formatMoney(money: Money): string {
  return new Intl.NumberFormat("en-US", { style: "currency", currency: money.currency }).format(Number(money.value));
}

/** "9:05" for 545 seconds, "1:00:00" for an hour. */
export function formatCountdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rest = String(s % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${rest}` : `${m}:${rest}`;
}

export const styles = {
  page: { maxWidth: 720, margin: "2rem auto", padding: "0 1rem", fontFamily: "system-ui, sans-serif", lineHeight: 1.5 },
  muted: { color: "#555" },
  card: { border: "1px solid #e3e3e3", borderRadius: 10, padding: 16, marginTop: 16 },
  errorBox: { border: "1px solid #e0b4b4", background: "#fff6f6", color: "#9f3a38", borderRadius: 8, padding: 12, margin: 0 },
  primaryButton: {
    padding: "8px 16px",
    border: "none",
    borderRadius: 8,
    background: "#146c43",
    color: "#fff",
    fontWeight: 600,
    cursor: "pointer",
  },
  linkButton: {
    border: "none",
    background: "none",
    color: "#146c43",
    cursor: "pointer",
    padding: "2px 0",
    textAlign: "left",
    textDecoration: "underline",
    font: "inherit",
  },
} satisfies Record<string, CSSProperties>;
