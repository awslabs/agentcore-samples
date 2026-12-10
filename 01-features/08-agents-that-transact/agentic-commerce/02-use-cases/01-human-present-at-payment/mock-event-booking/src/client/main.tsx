/** React entry. Mounts the app: the agent storefront, then the starter template's checkout. */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { takeRedirectReturn } from "@starter/client/checkout/redirect-return.js";
import { App } from "./App.js";

const root = document.getElementById("root");
if (!root) throw new Error("missing #root element");

// A provider's redirect return is read once, before the first render (as the starter's main.tsx does).
createRoot(root).render(
  <StrictMode>
    <App redirectReturn={takeRedirectReturn()} />
  </StrictMode>,
);
