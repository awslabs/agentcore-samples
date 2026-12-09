/**
 * Amazon Pay adapter: Checkout v2 standard for `AMAZON_PAY/AMAZON_PAY`.
 *
 * Amazon Pay ships no npm package; it exposes `window.amazon.Pay` from a region-specific
 * `checkout.js`. This adapter is the one that uses the shared `loadExternalScript` helper.
 *
 * Amazon Pay ends by loading the return URL in this tab, so there is no in-page result. The adapter
 * emits `REDIRECT_PENDING`, so the page keeps its return state, and then renders the button.
 */
import {
  asRecord,
  loadExternalScript,
  optionalString,
  requireString,
  rejectUnexpectedFields,
  type AdapterMountInput,
  type MountedPaymentExperience,
  type PaymentAdapter,
  type PaymentMethod,
} from "../core/index.js";

type AmazonPayRegion = "NA" | "EU";
type AmazonPayPlacement = "Home" | "Product" | "Cart" | "Checkout" | "Other";

/** Minimal shape of the global Amazon Pay button API this adapter uses. */
type AmazonPayButtonConfig = {
  merchantId: string;
  publicKeyId: string;
  ledgerCurrency: string;
  checkoutLanguage?: string;
  productType: "PayAndShip" | "PayOnly";
  placement: AmazonPayPlacement;
  sandbox: boolean;
  /** The signed button payload. The signature is browser-safe; the signing key is not. */
  createCheckoutSessionConfig: {
    payloadJSON: string;
    signature: string;
    /** The signing algorithm. Without it, checkout.js assumes the older AMZN-PAY-RSASSA-PSS. */
    algorithm: string;
    publicKeyId: string;
  };
};

declare global {
  interface Window {
    amazon?: {
      Pay: {
        renderButton: (selector: string, config: AmazonPayButtonConfig) => unknown;
      };
    };
  }
}

const LABEL = "Amazon Pay bootstrap";

/** AgentCore's `partnerIntentData`, plus `region`, which the backend adds from AMAZON_PAY_REGION. */
const ALLOWED_FIELDS = [
  "buttonPayload",
  "signature",
  "algorithm",
  "publicKeyId",
  "merchantId",
  "ledgerCurrency",
  "productType",
  "placement",
  "sandbox",
  "region",
  "checkoutLanguage",
] as const;

/** `checkout.js` host per Amazon Pay region (the merchant's region, not the AWS Region). */
const SCRIPT_BY_REGION: Record<AmazonPayRegion, string> = {
  NA: "https://static-na.payments-amazon.com/checkout.js",
  EU: "https://static-eu.payments-amazon.com/checkout.js",
};

const PLACEMENTS: readonly string[] = ["Home", "Product", "Cart", "Checkout", "Other"];

export type AmazonPayBootstrap = {
  region: AmazonPayRegion;
  merchantId: string;
  publicKeyId: string;
  ledgerCurrency: string;
  productType: "PayAndShip" | "PayOnly";
  placement: AmazonPayPlacement;
  sandbox: boolean;
  checkoutLanguage?: string;
  buttonPayload: string;
  signature: string;
  algorithm: string;
};

export function validateAmazonPayBootstrap(
  partnerIntentData: unknown,
  _paymentMethod?: PaymentMethod,
): AmazonPayBootstrap {
  const data = asRecord(partnerIntentData, LABEL);
  rejectUnexpectedFields(data, ALLOWED_FIELDS, LABEL);

  const region = requireString(data, "region", LABEL);
  if (region !== "NA" && region !== "EU") {
    throw new Error(`${LABEL}.region must be "NA" or "EU"`);
  }
  const productType = requireString(data, "productType", LABEL);
  if (productType !== "PayAndShip" && productType !== "PayOnly") {
    throw new Error(`${LABEL}.productType must be "PayAndShip" or "PayOnly"`);
  }
  // AgentCore sends placement; if it's ever missing, the button is always on a checkout step.
  const placement = optionalString(data, "placement", LABEL) ?? "Checkout";
  if (!PLACEMENTS.includes(placement)) {
    throw new Error(`${LABEL}.placement must be one of ${PLACEMENTS.join(", ")}`);
  }
  const algorithm = requireString(data, "algorithm", LABEL);
  if (algorithm !== "AMZN-PAY-RSASSA-PSS-V2") {
    throw new Error(`${LABEL}.algorithm must be "AMZN-PAY-RSASSA-PSS-V2"`);
  }
  // Older payment intents returned sandbox as a string.
  const rawSandbox = data["sandbox"];
  if (rawSandbox !== "true" && rawSandbox !== "false" && typeof rawSandbox !== "boolean") {
    throw new Error(`${LABEL}.sandbox must be "true", "false", or a boolean`);
  }
  const sandbox = rawSandbox === true || rawSandbox === "true";
  const checkoutLanguage = optionalString(data, "checkoutLanguage", LABEL);
  return {
    region,
    productType,
    placement: placement as AmazonPayPlacement,
    sandbox,
    algorithm,
    merchantId: requireString(data, "merchantId", LABEL),
    publicKeyId: requireString(data, "publicKeyId", LABEL),
    ledgerCurrency: requireString(data, "ledgerCurrency", LABEL),
    buttonPayload: requireString(data, "buttonPayload", LABEL),
    signature: requireString(data, "signature", LABEL),
    ...(checkoutLanguage === undefined ? {} : { checkoutLanguage }),
  };
}

let buttonSeq = 0;

export const amazonPayPaymentAdapter: PaymentAdapter<"AMAZON_PAY", AmazonPayBootstrap> = {
  processor: "AMAZON_PAY",
  supportedPaymentMethods: ["AMAZON_PAY"],
  validateBootstrap: validateAmazonPayBootstrap,

  async mount(
    input: AdapterMountInput<AmazonPayBootstrap>,
  ): Promise<MountedPaymentExperience> {
    const { container, bootstrap, signal, emit } = input;
    const doc = container.ownerDocument;

    try {
      await loadExternalScript(SCRIPT_BY_REGION[bootstrap.region]);
    } catch {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "Amazon Pay checkout.js failed to load" } });
      return { async dispose() {} };
    }
    if (signal.aborted) {
      return { async dispose() {} };
    }
    if (!window.amazon) {
      emit({ type: "ERROR", error: { code: "SDK_LOAD_FAILED", message: "Amazon Pay global unavailable" } });
      return { async dispose() {} };
    }

    buttonSeq += 1;
    const buttonId = `amazon-pay-button-${buttonSeq}`;
    const mountPoint = doc.createElement("div");
    mountPoint.id = buttonId;
    container.appendChild(mountPoint);

    // The page keeps its return state now, or ends the run, which aborts the signal.
    emit({ type: "REDIRECT_PENDING" });
    if (signal.aborted) {
      mountPoint.remove();
      return { async dispose() {} };
    }

    try {
      window.amazon.Pay.renderButton(`#${buttonId}`, {
        merchantId: bootstrap.merchantId,
        publicKeyId: bootstrap.publicKeyId,
        ledgerCurrency: bootstrap.ledgerCurrency,
        productType: bootstrap.productType,
        placement: bootstrap.placement,
        sandbox: bootstrap.sandbox,
        ...(bootstrap.checkoutLanguage ? { checkoutLanguage: bootstrap.checkoutLanguage } : {}),
        // Clicking the rendered button redirects to Amazon using this signed payload.
        createCheckoutSessionConfig: {
          payloadJSON: bootstrap.buttonPayload,
          signature: bootstrap.signature,
          algorithm: bootstrap.algorithm,
          publicKeyId: bootstrap.publicKeyId,
        },
      });
    } catch {
      emit({ type: "ERROR", error: { code: "MOUNT_FAILED", message: "Amazon Pay button failed to render" } });
      mountPoint.remove();
      return { async dispose() {} };
    }

    emit({ type: "READY" });

    let disposed = false;
    const dispose = async () => {
      if (disposed) return;
      disposed = true;
      signal.removeEventListener("abort", dispose);
      mountPoint.remove();
    };
    signal.addEventListener("abort", dispose, { once: true });
    return { dispose };
  },
};
