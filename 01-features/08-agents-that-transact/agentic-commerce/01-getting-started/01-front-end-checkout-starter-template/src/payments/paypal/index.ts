/**
 * PayPal adapter: direct PayPal JavaScript SDK v6 wallet for `PAYPAL/PAYPAL`.
 *
 * Everything PayPal-specific lives here. The wrapper core never imports PayPal. This adapter
 * renders only the wallet path — no Card Fields, vaulting, or subscriptions — and does not add
 * a wrapper-level submit operation.
 *
 * The order is created server-side; the browser only presents the wallet. On approval the
 * adapter emits `PROCESSOR_FLOW_RETURNED` and the backend authorizes and reports status. Buyer
 * cancellation maps to `BUYER_CANCELED`. SDK initialization failures are reported as sanitized
 * `ERROR` events, never as a rejected mount.
 *
 * The SDK starts with the merchant's public PayPal client ID, which the backend adds to the
 * bootstrap. No client token is needed, so the PayPal secret is never used outside AgentCore.
 */
import { loadCoreSdkScript } from "@paypal/paypal-js/sdk-v6";
import {
  asRecord,
  requireString,
  rejectUnexpectedFields,
  type AdapterMountInput,
  type MountedPaymentExperience,
  type PaymentAdapter,
  type PaymentMethod,
} from "../core/index.js";

const LABEL = "PayPal bootstrap";
const ALLOWED_FIELDS = ["clientId", "orderId", "environment"] as const;

export type PayPalBootstrap = {
  /** The merchant's PayPal REST app client ID. Public and browser-safe; never the secret. */
  clientId: string;
  /** The PayPal order created server-side by the merchant backend. */
  orderId: string;
  environment: "sandbox" | "production";
};

export function validatePayPalBootstrap(
  partnerIntentData: unknown,
  _paymentMethod?: PaymentMethod,
): PayPalBootstrap {
  const data = asRecord(partnerIntentData, LABEL);
  rejectUnexpectedFields(data, ALLOWED_FIELDS, LABEL);
  const environment = requireString(data, "environment", LABEL);
  if (environment !== "sandbox" && environment !== "production") {
    throw new Error(`${LABEL}.environment must be "sandbox" or "production"`);
  }
  return {
    clientId: requireString(data, "clientId", LABEL),
    orderId: requireString(data, "orderId", LABEL),
    environment,
  };
}

export const paypalPaymentAdapter: PaymentAdapter<"PAYPAL", PayPalBootstrap> = {
  processor: "PAYPAL",
  supportedPaymentMethods: ["PAYPAL"],
  validateBootstrap: validatePayPalBootstrap,

  async mount(
    input: AdapterMountInput<PayPalBootstrap>,
  ): Promise<MountedPaymentExperience> {
    const { container, bootstrap, signal, emit } = input;
    const doc = container.ownerDocument;

    let sdk: Awaited<ReturnType<typeof loadCoreSdkScript>>;
    try {
      sdk = await loadCoreSdkScript({ environment: bootstrap.environment });
    } catch {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "PayPal SDK failed to load" } });
      return { async dispose() {} };
    }
    if (!sdk || signal.aborted) {
      if (!sdk) emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "PayPal SDK unavailable" } });
      return { async dispose() {} };
    }

    const createInstance = () =>
      sdk.createInstance({
        clientId: bootstrap.clientId,
        components: ["paypal-payments"],
        pageType: "checkout",
      });
    let instance: Awaited<ReturnType<typeof createInstance>>;
    try {
      instance = await createInstance();
    } catch {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "PayPal SDK failed to initialize" } });
      return { async dispose() {} };
    }
    if (signal.aborted) {
      return { async dispose() {} };
    }

    let session: ReturnType<typeof instance.createPayPalOneTimePaymentSession>;
    try {
      session = instance.createPayPalOneTimePaymentSession({
        onApprove: async () => {
          emit({ type: "PROCESSOR_FLOW_RETURNED" });
        },
        onCancel: () => {
          emit({ type: "BUYER_CANCELED" });
        },
        onError: () => {
          emit({ type: "ERROR", error: { code: "PROVIDER_ERROR", message: "PayPal reported an error" } });
        },
      });
    } catch {
      emit({ type: "ERROR", error: { code: "MOUNT_FAILED", message: "PayPal session failed to start" } });
      return { async dispose() {} };
    }

    const button = doc.createElement("button");
    button.type = "button";
    button.textContent = "Continue with PayPal";
    container.appendChild(button);

    async function onClick() {
      button.disabled = true;
      emit({ type: "SUBMITTED" });
      try {
        await session.start({ presentationMode: "popup" }, Promise.resolve({ orderId: bootstrap.orderId }));
      } catch {
        emit({ type: "ERROR", error: { code: "PROVIDER_ERROR", message: "PayPal window did not complete" } });
        button.disabled = false;
      }
    }
    button.addEventListener("click", onClick);
    emit({ type: "READY" });

    let disposed = false;
    const dispose = async () => {
      if (disposed) return;
      disposed = true;
      signal.removeEventListener("abort", dispose);
      button.removeEventListener("click", onClick);
      button.remove();
    };
    signal.addEventListener("abort", dispose, { once: true });

    return { dispose };
  },
};
