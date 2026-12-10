/**
 * One checkout runtime for every checkout card in the chat.
 *
 * The starter's checkout runtime holds the CSRF token of the buyer's current checkout in memory.
 * When a new checkout starts with that token, the starter's backend ends the previous checkout and
 * cancels its payment intent. Each `<CheckoutPage>` would otherwise create its own runtime, so a
 * new card in the chat would start without the token, and the previous intent would be left open.
 * Sharing one runtime keeps that cancel working across cards, as it does for **Change payment
 * method** inside one card.
 *
 * Only one card is live at a time, so the runtime's payment wrapper is never used twice at once.
 */
import { createCheckoutRuntime, type CheckoutRuntime } from "@starter/client/checkout/runtime.js";

let shared: Promise<CheckoutRuntime> | undefined;

export function sharedCheckoutRuntime(): Promise<CheckoutRuntime> {
  shared ??= createCheckoutRuntime().catch((err: unknown) => {
    // A failed load (for example the network dropped) can be tried again by the next card.
    shared = undefined;
    throw err;
  });
  return shared;
}
