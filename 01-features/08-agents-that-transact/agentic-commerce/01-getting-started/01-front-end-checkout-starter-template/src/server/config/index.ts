/**
 * Backend configuration, read once from the environment.
 *
 * Secrets (AgentCore credentials, PSP server keys) are read from the process environment and
 * never hard-coded or sent to the browser. Every value below has a default, so tests need no
 * environment.
 */
import type { PaymentMethod, Processor } from "../../payments/core/index.js";
import { formatCents, lineTotalCents } from "../../shared/money.js";
import type { CaptureStrategy, LineItem, Money } from "../agentcore/index.js";

/** A cart line: what AgentCore records (`amount` is the unit price), plus the name the page shows. */
export type CartLine = LineItem & { name: string };

export type MerchantSite = {
  /** Server-side id stored in the checkout session. Never sent by the browser. */
  id: string;
  /** Exact origin the browser must present. Compared with `===`, never by prefix. */
  origin: string;
  displayName: string;
};

export type AppConfig = {
  port: number;
  cookieName: string;
  sessionTtlMinutes: number;
  returnStateTtlMinutes: number;
  /** Two example sites so the exact-origin behavior is visible. */
  merchants: readonly MerchantSite[];
  /** Empty until configured; the backend then answers 503 AGENTCORE_NOT_CONFIGURED. */
  paymentManagerArn: string;
  /**
   * AWS Region of the payment manager, read from its ARN. Everything else follows from it: the
   * AWS SDK picks the AgentCore endpoint, and AgentCore issues the Buyer Approval URLs.
   */
  region: string;
  captureStrategy: CaptureStrategy;
  /**
   * The cart is server-owned: its lines and total go to AgentCore, and the browser never
   * supplies an amount. In a real store this is the buyer's confirmed cart, which
   * `createRequestHandler`'s `getOrder` option supplies per request.
   */
  order: { lineItems: readonly CartLine[]; totalAmount: Money };
  /**
   * The merchant's routing: payment method → AgentCore `paymentConnectorId`. One distinct
   * connector means use case 1 (no method prompt); several mean use case 2, offered in this order.
   */
  connectorIdByMethod: Readonly<Partial<Record<PaymentMethod, string>>>;
  /** `paymentConnectorId` → connector type. The connector type selects the browser adapter. */
  processorByConnectorId: Readonly<Record<string, Processor>>;
  /**
   * The merchant's Stripe publishable key (`pk_…`, browser-safe). AgentCore returns only the
   * PaymentIntent's client secret, so the backend adds this to the Stripe bootstrap. Empty when
   * not configured.
   */
  stripePublishableKey: string;
  /**
   * The merchant's PayPal REST app client ID (browser-safe; never the secret). AgentCore returns
   * only the PayPal order ID, so the backend adds this to the PayPal bootstrap. Empty when not
   * configured.
   */
  paypalClientId: string;
  /** The credential provider's `amazonPayRegion` (NA or EU), sent to the page. Empty if unused. */
  amazonPayRegion: "" | "NA" | "EU";
};

function readNumber(env: NodeJS.ProcessEnv, name: string, fallback: number): number {
  const raw = env[name];
  if (raw === undefined) return fallback;
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function readString(env: NodeJS.ProcessEnv, name: string, fallback: string): string {
  const raw = env[name];
  return raw === undefined || raw === "" ? fallback : raw;
}

/**
 * Build config from the environment. Only these named variables are read; anything else in
 * the environment is ignored, so a stray secret cannot leak into config by accident.
 */
export function loadConfig(env: NodeJS.ProcessEnv = process.env): AppConfig {
  // A method is offered only when its connector is configured, so the buyer is never offered a
  // provider the merchant has not set up in AgentCore.
  const stripe = readString(env, "STRIPE_PAYMENT_CONNECTOR_ID", "");
  const paypal = readString(env, "PAYPAL_PAYMENT_CONNECTOR_ID", "");
  const amazonPay = readString(env, "AMAZON_PAY_PAYMENT_CONNECTOR_ID", "");

  const processorByConnectorId: Record<string, Processor> = {};
  const connectorIdByMethod: Partial<Record<PaymentMethod, string>> = {};
  const map = (method: PaymentMethod, connectorId: string, processor: Processor) => {
    if (!connectorId) return;
    // A connector has one type; the same id in two provider settings is a configuration mistake.
    const existing = processorByConnectorId[connectorId];
    if (existing && existing !== processor) {
      throw new Error(`payment connector ${connectorId} is configured for both ${existing} and ${processor}`);
    }
    connectorIdByMethod[method] = connectorId;
    processorByConnectorId[connectorId] = processor;
  };
  map("CARD", stripe, "STRIPE");
  map("PAYPAL", paypal, "PAYPAL");
  map("AMAZON_PAY", amazonPay, "AMAZON_PAY");

  const paymentManagerArn = readString(env, "AGENTCORE_PAYMENT_MANAGER_ARN", "");
  const stripePublishableKey = readString(env, "STRIPE_PUBLISHABLE_KEY", "");
  // This value reaches the browser. This sample is sandbox-only, so the backend refuses anything
  // but a sandbox publishable key: a secret or restricted key pasted by mistake, or a `pk_live_…`
  // key. For production use, replace this check with `/^pk_(test|live)_[A-Za-z0-9]+$/` and apply
  // the security review this sample skips (auth, logging, origin and CORS, CSP, rate limits,
  // handling of real payment data).
  if (stripePublishableKey && !/^pk_test_[A-Za-z0-9]+$/.test(stripePublishableKey)) {
    throw new Error("STRIPE_PUBLISHABLE_KEY must be a Stripe sandbox publishable key (pk_test_…)");
  }
  const paypalClientId = readString(env, "PAYPAL_CLIENT_ID", "");
  // This value also reaches the browser. A PayPal client ID uses only letters, digits, "-" and "_", so
  // anything else (for example a value pasted with quotes or spaces) stops the backend at startup.
  if (paypalClientId && !/^[A-Za-z0-9_-]{20,128}$/.test(paypalClientId)) {
    throw new Error("PAYPAL_CLIENT_ID must be a PayPal REST app client ID (letters, digits, - and _)");
  }
  const amazonPayRegion = readString(env, "AMAZON_PAY_REGION", "") as AppConfig["amazonPayRegion"];
  if ((amazonPay || amazonPayRegion) && amazonPayRegion !== "NA" && amazonPayRegion !== "EU") {
    throw new Error('AMAZON_PAY_REGION must be "NA" or "EU", the credential provider\'s amazonPayRegion');
  }

  return {
    port: readNumber(env, "PORT", 8787),
    cookieName: "ecommerce_checkout_session",
    sessionTtlMinutes: readNumber(env, "SESSION_TTL_MINUTES", 30),
    returnStateTtlMinutes: readNumber(env, "RETURN_STATE_TTL_MINUTES", 15),
    merchants: [
      {
        id: "site-a",
        origin: readString(env, "MERCHANT_A_ORIGIN", "https://localhost:5173"),
        displayName: "Example Store A",
      },
      {
        id: "site-b",
        origin: readString(env, "MERCHANT_B_ORIGIN", "https://localhost:5174"),
        displayName: "Example Store B",
      },
    ],
    paymentManagerArn,
    region: paymentManagerArn ? regionOf(paymentManagerArn) : "",
    captureStrategy: "INSTANT",
    order: cartOf([
      { sku: "SKU-SUNGLASSES-01", name: "Trail sunglasses", quantity: 1, amount: { value: "14.00", currency: "USD" } },
      { sku: "SKU-BOOTS-02", name: "Hiking boots", quantity: 1, amount: { value: "28.00", currency: "USD" } },
    ]),
    connectorIdByMethod,
    processorByConnectorId,
    stripePublishableKey,
    paypalClientId,
    amazonPayRegion,
  };
}

/**
 * A cart whose total is the sum of its line totals. Each line's `amount` is the unit price, and
 * AgentCore requires the sum of `amount × quantity` across the lines to equal `totalAmount`.
 */
export function cartOf(lineItems: CartLine[]): AppConfig["order"] {
  const cents = lineItems.reduce((sum, line) => sum + lineTotalCents(line), 0);
  return { lineItems, totalAmount: { value: formatCents(cents), currency: lineItems[0]!.amount.currency } };
}

/** `arn:aws:bedrock-agentcore:<region>:<account>:payment-manager/<id>` → `<region>`. */
function regionOf(paymentManagerArn: string): string {
  const match = /^arn:aws[a-z-]*:bedrock-agentcore:([a-z]{2}(?:-[a-z]+)+-\d+):\d{12}:payment-manager\/\S+$/.exec(paymentManagerArn);
  if (!match) throw new Error("AGENTCORE_PAYMENT_MANAGER_ARN must be a payment manager ARN");
  return match[1]!;
}
