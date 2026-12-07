/**
 * Stripe adapter: the Payment Element, scoped to cards in this sample.
 *
 * Everything Stripe-specific lives in this directory. The wrapper core never imports Stripe.
 * Delete this folder, its dependency, and its env vars, and the sample still builds.
 *
 * The adapter loads Stripe, mounts a Payment Element, renders one Pay button, and confirms.
 * It never decides success: after `confirmPayment` returns without a redirect it emits
 * `PROCESSOR_FLOW_RETURNED` and the backend authorizes and reports status.
 *
 * AgentCore payments offers the payment methods that the merchant turns on in the Stripe
 * Dashboard. This sample is scoped to cards: it declares `supportedPaymentMethods: ["CARD"]`
 * and has no return page for methods that redirect the buyer. The Payment Element shows the
 * methods turned on in the Dashboard, and the walkthrough turns on cards only. To extend this
 * sample, broaden `supportedPaymentMethods`, turn the method on in the Dashboard, and add a
 * return page for any method that redirects.
 */
import { loadStripe, type Stripe, type StripeElements, type StripePaymentElement } from "@stripe/stripe-js";
import {
  asRecord,
  optionalString,
  requireString,
  rejectUnexpectedFields,
  type AdapterMountInput,
  type MountedPaymentExperience,
  type PaymentAdapter,
  type PaymentMethod,
} from "../core/index.js";

const LABEL = "Stripe bootstrap";

/** The only browser-safe fields the Stripe adapter accepts. */
const ALLOWED_FIELDS = ["publishableKey", "clientSecret", "returnUrl"] as const;

export type StripeBootstrap = {
  /** `pk_...`, safe for the browser. */
  publishableKey: string;
  /** PaymentIntent client secret, designed by Stripe for browser use. */
  clientSecret: string;
  /**
   * Where Stripe sends the buyer after a redirect-based method. AgentCore's partner data does
   * not include it (the merchant set `returnUrl` at CreatePaymentIntent), so this page is used.
   */
  returnUrl?: string;
};

export function validateStripeBootstrap(
  partnerIntentData: unknown,
  _paymentMethod?: PaymentMethod,
): StripeBootstrap {
  const data = asRecord(partnerIntentData, LABEL);
  rejectUnexpectedFields(data, ALLOWED_FIELDS, LABEL);
  const returnUrl = optionalString(data, "returnUrl", LABEL);
  return {
    publishableKey: requireString(data, "publishableKey", LABEL),
    clientSecret: requireString(data, "clientSecret", LABEL),
    ...(returnUrl === undefined ? {} : { returnUrl }),
  };
}

export const stripePaymentAdapter: PaymentAdapter<"STRIPE", StripeBootstrap> = {
  processor: "STRIPE",
  supportedPaymentMethods: ["CARD"],
  validateBootstrap: validateStripeBootstrap,

  async mount(
    input: AdapterMountInput<StripeBootstrap>,
  ): Promise<MountedPaymentExperience> {
    const { container, bootstrap, signal, emit } = input;
    const doc = container.ownerDocument;

    let stripe: Stripe | null;
    try {
      stripe = await loadStripe(bootstrap.publishableKey);
    } catch {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "Stripe.js failed to load" } });
      return { async dispose() {} };
    }
    if (!stripe) {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "Stripe.js unavailable" } });
      return { async dispose() {} };
    }
    if (signal.aborted) {
      return { async dispose() {} };
    }

    const elements: StripeElements = stripe.elements({ clientSecret: bootstrap.clientSecret });

    // The Payment Element shows the payment methods turned on in the merchant's Stripe Dashboard.
    const paymentElement: StripePaymentElement = elements.create("payment");

    const mountPoint = doc.createElement("div");
    // Stripe's buyer-facing message when a card is declined or details are invalid. The form
    // stays mounted, so the buyer fixes the card or uses another one in place. The message is
    // shown, never logged or sent to telemetry.
    const message = doc.createElement("p");
    message.setAttribute("role", "alert");
    const submit = doc.createElement("button");
    submit.type = "button";
    submit.textContent = "Pay";
    submit.style.marginTop = "1rem";
    container.append(mountPoint, message, submit);
    paymentElement.mount(mountPoint);

    paymentElement.on("ready", () => emit({ type: "READY" }));

    async function onSubmit() {
      submit.disabled = true;
      emit({ type: "SUBMITTED" });
      try {
        const { error } = await stripe!.confirmPayment({
          elements,
          confirmParams: { return_url: bootstrap.returnUrl ?? doc.location.href },
          // Stay in the page unless the payment method itself redirects (bank redirects, some
          // wallets). Cards, including 3D Secure, complete in the page. This sample has no
          // return page for redirects; see the README.
          redirect: "if_required",
        });
        if (error) {
          submit.disabled = false;
          if (error.type === "card_error" || error.type === "validation_error") {
            message.textContent = error.message ?? "Check your payment details and try again.";
            // Stripe took no payment, and the form is ready for another card.
            emit({ type: "READY" });
            return;
          }
          emit({ type: "ERROR", error: { code: "PROVIDER_ERROR", message: "Stripe declined the confirmation" } });
          return;
        }
        message.textContent = "";
        emit({ type: "PROCESSOR_FLOW_RETURNED" });
      } catch {
        emit({ type: "ERROR", error: { code: "MOUNT_FAILED", message: "Stripe confirmation failed" } });
        submit.disabled = false;
      }
    }
    submit.addEventListener("click", onSubmit);

    let disposed = false;
    const dispose = async () => {
      if (disposed) return;
      disposed = true;
      signal.removeEventListener("abort", dispose);
      submit.removeEventListener("click", onSubmit);
      paymentElement.destroy();
      mountPoint.remove();
      message.remove();
      submit.remove();
    };
    signal.addEventListener("abort", dispose, { once: true });

    return { dispose };
  },
};
