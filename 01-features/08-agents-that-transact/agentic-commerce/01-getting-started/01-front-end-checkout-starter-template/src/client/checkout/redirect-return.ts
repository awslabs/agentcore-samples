/**
 * Amazon Pay's return to this tab. A payment returns to `/checkout/return`, and a cancel to the
 * button's page, both with `amazonCheckoutSessionId`. The ID is removed from the address bar.
 */
import {
  AMAZON_CHECKOUT_SESSION_ID,
  AMAZON_CHECKOUT_SESSION_ID_PARAM,
  AMAZON_PAY_RETURN_PATH,
} from "../../payments/amazon-pay/return.js";
import { discardHeldRedirect, markHeldRedirectReturning, unfinishedHeldReturn } from "./backend.js";

export type RedirectReturn =
  /** `resumed`: a reload found a return that the backend hasn't answered yet. */
  | { partnerCallbackResult: string; resumed?: true }
  | { invalid: true }
  | { canceled: true };

let taken: RedirectReturn | null | undefined;

export function takeRedirectReturn(): RedirectReturn | null {
  if (taken !== undefined) return taken;
  const url = new URL(window.location.href);
  const sessionId = url.searchParams.get(AMAZON_CHECKOUT_SESSION_ID_PARAM);
  if (url.pathname === AMAZON_PAY_RETURN_PATH) {
    window.history.replaceState(null, "", "/");
    if (sessionId && AMAZON_CHECKOUT_SESSION_ID.test(sessionId)) {
      markHeldRedirectReturning(sessionId);
      taken = { partnerCallbackResult: sessionId };
    } else {
      taken = { invalid: true };
    }
  } else if (sessionId !== null) {
    // A cancel at Amazon Pay: nothing completes.
    url.searchParams.delete(AMAZON_CHECKOUT_SESSION_ID_PARAM);
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    discardHeldRedirect();
    taken = { canceled: true };
  } else {
    const unfinished = unfinishedHeldReturn();
    if (unfinished) {
      // A reload before the backend answered: the payment may be complete, so resume the return.
      taken = { partnerCallbackResult: unfinished, resumed: true };
    } else {
      discardHeldRedirect();
      taken = null;
    }
  }
  return taken;
}
