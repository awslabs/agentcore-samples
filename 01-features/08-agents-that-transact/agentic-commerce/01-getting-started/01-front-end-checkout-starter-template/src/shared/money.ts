/**
 * Money arithmetic for the cart, shared by the backend and the page.
 *
 * AgentCore Payments takes amounts as decimal strings with two decimal places (this sample uses
 * USD). Sums are done in integer cents so they never drift, for example 3 × 0.10.
 */

/** "14.00" → 1400. */
export function toCents(value: string): number {
  return Math.round(Number(value) * 100);
}

/** 1400 → "14.00". */
export function formatCents(cents: number): string {
  return (cents / 100).toFixed(2);
}

/**
 * A cart line's total. A line item's `amount` is the **unit price**, so the line total is
 * `amount × quantity`; AgentCore rejects a cart whose line totals don't add up to `totalAmount`.
 */
export function lineTotalCents(line: { quantity: number; amount: { value: string } }): number {
  return toCents(line.amount.value) * line.quantity;
}
