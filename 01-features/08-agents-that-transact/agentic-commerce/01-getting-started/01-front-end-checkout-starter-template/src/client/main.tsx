/** React entry. Mounts the checkout page. */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { CheckoutPage } from "./checkout/CheckoutPage.js";
import { takeRedirectReturn } from "./checkout/redirect-return.js";

const root = document.getElementById("root");
if (!root) throw new Error("missing #root element");

// StrictMode double-invokes effects in development. Because approval starts from a click
// ("Continue to checkout" or "Continue") and not a mount effect, StrictMode cannot start a second one.
// A provider's redirect return is read once, here, before the first render.
createRoot(root).render(
  <StrictMode>
    <CheckoutPage redirectReturn={takeRedirectReturn()} />
  </StrictMode>,
);
