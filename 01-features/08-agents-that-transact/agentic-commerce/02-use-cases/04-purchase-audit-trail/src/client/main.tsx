/** React entry: the starter template's checkout page, imported through the `@starter` alias, not copied. */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { CheckoutPage } from "@starter/client/checkout/CheckoutPage.js";
import { takeRedirectReturn } from "@starter/client/checkout/redirect-return.js";

const root = document.getElementById("root");
if (!root) throw new Error("missing #root element");

// A provider's redirect return is read once, before the first render (as the starter's main.tsx does).
createRoot(root).render(
  <StrictMode>
    <CheckoutPage redirectReturn={takeRedirectReturn()} />
  </StrictMode>,
);
