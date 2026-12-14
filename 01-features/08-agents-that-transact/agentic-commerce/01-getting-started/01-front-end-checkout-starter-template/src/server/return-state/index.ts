/**
 * One-time state for completing a provider interaction.
 *
 * When the backend initiates payment it mints a high-entropy token and stores only its hash,
 * bound to the checkout session, merchant site, PaymentIntent, partner reference, processor, and
 * expiry. The browser presents it once to `/api/payments/complete` — whether the provider
 * returned control in the page or after a redirect — and the backend only then calls
 * `AuthorizePaymentIntent`. The token works once, only for the same session, and only for the
 * expected processor. Anything else fails uniformly.
 */
import { createHash, randomBytes } from "node:crypto";
import type { Processor } from "../../payments/core/index.js";

type ReturnStateRecord = {
  checkoutSessionIdHash: string;
  merchantSiteId: string;
  paymentIntentId: string;
  partnerIntentReference: string;
  processor: Processor;
  expiresAt: number;
  consumed: boolean;
};

export type ConsumeResult =
  | { ok: true; record: ReturnStateRecord }
  | { ok: false; reason: "PROVIDER_REDIRECT_STATE_INVALID" };

function sha256(value: string): string {
  return createHash("sha256").update(value).digest("hex");
}

export class ReturnStateStore {
  private readonly byHash = new Map<string, ReturnStateRecord>();

  constructor(private readonly ttlMinutes: number) {}

  /** Create a return-state token. Returns the raw opaque value; only its hash is stored. */
  create(input: {
    checkoutSessionIdHash: string;
    merchantSiteId: string;
    paymentIntentId: string;
    partnerIntentReference: string;
    processor: Processor;
  }): string {
    const rawToken = randomBytes(32).toString("base64url");
    this.byHash.set(sha256(rawToken), {
      ...input,
      expiresAt: Date.now() + this.ttlMinutes * 60_000,
      consumed: false,
    });
    return rawToken;
  }

  /**
   * Consume a token once. Every mismatch — unknown, already used, expired, wrong session, or
   * wrong processor — returns the same invalid result so a caller learns nothing from probing.
   */
  consume(input: {
    rawToken: string | undefined;
    checkoutSessionIdHash: string;
    expectedProcessor: Processor;
  }): ConsumeResult {
    const invalid: ConsumeResult = { ok: false, reason: "PROVIDER_REDIRECT_STATE_INVALID" };
    if (!input.rawToken) return invalid;

    const key = sha256(input.rawToken);
    const record = this.byHash.get(key);
    if (!record) return invalid;

    // Consume atomically: delete first so a replay cannot find it, even concurrently.
    this.byHash.delete(key);

    if (record.consumed) return invalid;
    if (record.expiresAt <= Date.now()) return invalid;
    if (record.checkoutSessionIdHash !== input.checkoutSessionIdHash) return invalid;
    if (record.processor !== input.expectedProcessor) return invalid;

    record.consumed = true;
    return { ok: true, record };
  }
}
