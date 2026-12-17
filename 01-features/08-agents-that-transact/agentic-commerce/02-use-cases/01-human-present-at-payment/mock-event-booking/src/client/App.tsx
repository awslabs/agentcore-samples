/**
 * The storefront, then the starter template's checkout page with the hold's countdown above it.
 *
 * The checkout page is imported from the starter template through the `@starter` alias, not
 * copied, and it reads the order of the hold the server keeps. The storefront stays mounted while
 * the buyer is at checkout, so "Back to the performances" returns to the agent's reply and the hold.
 * Leaving the checkout unmounts it, which ends an approval in progress.
 *
 * A provider that sends the buyer to its own page (Amazon Pay) returns to this app with
 * `redirectReturn` set, and the app opens at the checkout so the page can finish the payment.
 */
import { useState } from "react";
import { CheckoutPage } from "@starter/client/checkout/CheckoutPage.js";
import type { RedirectReturn } from "@starter/client/checkout/redirect-return.js";
import { PlayhousePage } from "./booking/PlayhousePage.js";
import { HoldBanner } from "./booking/HoldBanner.js";
import { useHold } from "./booking/useHold.js";

export function App({ redirectReturn }: { redirectReturn: RedirectReturn | null }) {
  const [pendingReturn, setPendingReturn] = useState(redirectReturn);
  const [atCheckout, setAtCheckout] = useState(redirectReturn !== null);
  const hold = useHold();
  return (
    <>
      <div hidden={atCheckout}>
        <PlayhousePage hold={hold} onCheckout={() => setAtCheckout(true)} />
      </div>
      {atCheckout && (
        <>
          <nav aria-label="Store" style={{ maxWidth: 480, margin: "1.5rem auto 0", fontFamily: "system-ui, sans-serif" }}>
            <button
              type="button"
              onClick={() => {
                setPendingReturn(null);
                setAtCheckout(false);
                hold.refresh();
              }}
              style={backButton}
            >
              Back to the performances
            </button>
          </nav>
          <HoldBanner hold={hold} />
          <CheckoutPage redirectReturn={pendingReturn} />
        </>
      )}
    </>
  );
}

const backButton = {
  border: "none",
  background: "none",
  color: "#146c43",
  cursor: "pointer",
  padding: 0,
  textDecoration: "underline",
  font: "inherit",
} as const;
