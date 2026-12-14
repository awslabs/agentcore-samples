/**
 * The buyer approves the watch's limit in the AgentCore approval widget, which shows it as the
 * maximum total.
 *
 * The page asks the backend for a one-time approval URL for each attempt and mounts the widget
 * with the Buyer Approval SDK. `CONFIRMED` records the buyer's approval of that limit; nothing is
 * charged. WatchCard loads this module only when the widget opens, so the page still works, and
 * says the approval couldn't load, if the SDK isn't installed. The page passes the confirmed intent and version back, and the backend checks they
 * match the approval it asked for before it opens the save-card page.
 */
import { BuyerApprovalError, captureBuyerApproval } from "@aws/buyer-approval-sdk-agentcore-payments";
import { approvalUrl } from "./api.js";

export type ApprovalOutcome =
  | { status: "CONFIRMED"; paymentIntentId: string; paymentIntentVersion: number }
  | { status: "REJECTED" | "EXPIRED" }
  | { status: "FAILED"; code: string };

export async function approveLimit(container: HTMLElement, signal: AbortSignal): Promise<ApprovalOutcome> {
  const buyerApprovalUrl = await approvalUrl();
  try {
    const result = await captureBuyerApproval({ container, buyerApprovalUrl, signal });
    return result.status === "CONFIRMED"
      ? { status: "CONFIRMED", paymentIntentId: result.paymentIntentId, paymentIntentVersion: result.paymentIntentVersion }
      : { status: result.status };
  } catch (err) {
    // Keep only the SDK's stable code. An abort passes through.
    if (err instanceof BuyerApprovalError) return { status: "FAILED", code: err.code };
    throw err;
  }
}
