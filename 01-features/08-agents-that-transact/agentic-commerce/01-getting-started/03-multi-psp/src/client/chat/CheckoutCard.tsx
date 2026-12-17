/**
 * The checkout card: the starter template's checkout page, embedded in the chat.
 *
 * `embedded` drops the starter's page heading and cart table, because the chat already showed
 * the cart. With several connectors configured, the card opens on "How would you like to pay?".
 * The buyer's choice there goes straight to the backend (`POST /api/checkout {paymentMethod}`),
 * which maps it to that method's connector and creates the payment intent. Then the card shows
 * the AgentCore approval widget, then that PSP's or wallet's own payment step, then the status
 * AuthorizePaymentIntent returned. **Change payment method** in the card cancels the old intent and
 * starts again with a new one, which needs a new approval.
 *
 * The approval widget enables its approve button only while it is fully on screen, so the card
 * scrolls its payment area into view whenever what is mounted there changes size. Nothing over the chat
 * column is fixed or sticky, and the card has no transform or opacity, for the same reason.
 */
import { useEffect, useRef } from "react";
import { CheckoutPage } from "@starter/client/checkout/CheckoutPage.js";
import type { RedirectReturn } from "@starter/client/checkout/redirect-return.js";
import { sharedCheckoutRuntime } from "./shared-runtime.js";

export function CheckoutCard({
  storeName,
  redirectReturn,
  onStatus,
  onPaymentInProgress,
  preferredMethod,
}: {
  storeName: string;
  /** Set only on the card a provider's return completes in. */
  redirectReturn: RedirectReturn | null;
  onStatus: (status: string) => void;
  /** True from the buyer's submit in the PSP's or wallet's form until the payment's outcome. */
  onPaymentInProgress: (inProgress: boolean) => void;
  /** The method the buyer named in the chat, selected first. The buyer still confirms with Continue. */
  preferredMethod?: "CARD" | "PAYPAL" | "AMAZON_PAY" | undefined;
}) {
  const cardRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    card.scrollIntoView({ block: "nearest" });
    const area = card.querySelector('[aria-label="Payment area"]');
    if (!area) return;
    // The approval widget, then the PSP's or wallet's form, mount here and grow as they load:
    // bring the whole area into view each time it changes size.
    const observer = new ResizeObserver(() => {
      if (area.childElementCount > 0) area.scrollIntoView({ block: "nearest" });
    });
    observer.observe(area);
    return () => observer.disconnect();
  }, []);

  return (
    <section ref={cardRef} className="card checkout-card" aria-label={`Checkout at ${storeName}`}>
      <p className="checkout-card__title">Checkout</p>
      <CheckoutPage
        embedded
        createRuntime={sharedCheckoutRuntime}
        redirectReturn={redirectReturn}
        onStatus={onStatus}
        onPaymentInProgress={onPaymentInProgress}
        {...(preferredMethod ? { preferredMethod } : {})}
      />
    </section>
  );
}
