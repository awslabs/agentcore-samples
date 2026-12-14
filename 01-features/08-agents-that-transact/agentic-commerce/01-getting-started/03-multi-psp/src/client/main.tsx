/**
 * React entry. Mounts the chat page.
 *
 * A provider's redirect return (Amazon Pay loads /checkout/return in this tab) is read once,
 * here, before the first render. `takeRedirectReturn` also removes Amazon Pay's checkout session
 * ID from the address bar and history. The chat page then completes that payment in the checkout
 * card where it started.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { takeRedirectReturn } from "@starter/client/checkout/redirect-return.js";
import { ChatPage } from "./chat/ChatPage.js";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("missing #root element");

const redirectReturn = takeRedirectReturn();

createRoot(root).render(
  <StrictMode>
    <ChatPage redirectReturn={redirectReturn} />
  </StrictMode>,
);
