/**
 * Which checkout card in the transcript shows the starter's live `<CheckoutPage>`.
 *
 * At most one card is live, because one checkout runs at a time. In order:
 *
 *   1. The open card. Opening a card closes every other, so it's always the latest one.
 *   2. After a provider's full-page redirect back to the store (Amazon Pay), the card the
 *      payment started in: the latest card, whatever its state, so the payment completes in the
 *      chat. With no card in the transcript at all, a card added at the end (`RETURN_CARD_ID`).
 *   3. The latest card once it's paid, if it was live in this page view, so the buyer keeps
 *      seeing the status the starter's checkout reported.
 *
 * Every other card shows a one-line note instead.
 */
import type { ChatEntry } from "./api.js";

/** The id of a card added at the end of the transcript for a return that has no card. */
export const RETURN_CARD_ID = "redirect-return";

type CheckoutEntry = Extract<ChatEntry, { kind: "checkout" }>;

/** The card a provider's return completes in: the latest checkout card, or one added at the end. */
export function returnCardId(entries: readonly ChatEntry[]): string {
  return entries.filter((entry): entry is CheckoutEntry => entry.kind === "checkout").at(-1)?.id ?? RETURN_CARD_ID;
}

export function liveCheckoutId(
  entries: readonly ChatEntry[],
  liveHere: ReadonlySet<string>,
  returnCard: string | null,
): string | undefined {
  const cards = entries.filter((entry): entry is CheckoutEntry => entry.kind === "checkout");
  const latest = cards.at(-1);
  if (latest?.state === "open") return latest.id;
  if (returnCard !== null && (returnCard === RETURN_CARD_ID ? cards.length === 0 : latest?.id === returnCard)) return returnCard;
  if (latest?.state === "paid" && liveHere.has(latest.id)) return latest.id;
  return undefined;
}
