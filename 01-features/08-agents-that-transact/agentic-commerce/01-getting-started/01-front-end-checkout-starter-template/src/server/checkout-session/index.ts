/**
 * The anonymous browser checkout session.
 *
 * This is the trust anchor for every browser request. The browser holds one opaque cookie; the
 * server holds everything sensitive and every resource id. The browser never addresses a
 * PaymentIntent or connector — the server reads those from the session it looked up by cookie.
 * After buyer approval the browser echoes the SDK's `paymentIntentId` and version, but only so
 * the server can check they match this session; they never select a resource.
 *
 * The store keeps only hashes of the cookie value and the CSRF token, so a store dump does not
 * reveal a usable credential. It is in-memory for the sample; a real backend would use a shared
 * store with the same shape.
 */
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import type { PaymentMethod, Processor } from "../../payments/core/index.js";

/** Server-side record. Resource ids live here, never in the browser. */
export type BrowserCheckoutSession = {
  checkoutSessionIdHash: string;
  merchantSiteId: string;
  /**
   * The AgentCore `userId` for this checkout. The sample has no buyer accounts, so it is an
   * opaque random id; a store with accounts would use its own stable customer id instead.
   */
  userId: string;
  /** The method the buyer picked (use case 2 only). Buyer Approval V1 does not model it. */
  paymentMethod?: PaymentMethod;
  /** Chosen by the server before the PaymentIntent is created: the only one, or the method's. */
  paymentConnectorId?: string;
  paymentIntentId?: string;
  /** Version from the latest `CreateBuyerApprovalUrl`. The SDK result must echo it. */
  approvalPaymentIntentVersion?: number;
  /** Minted once and replayed, so `InitiatePaymentIntent` stays idempotent for this checkout. */
  initiateClientToken?: string;
  /**
   * Per-intent Initiate state, so a refused concurrent request can't reopen an intent another
   * request already initiated. `initiateMayHaveRun` is set on success or an unknown outcome; the
   * token is cleared only when every attempt was definitely refused and none is in flight.
   */
  initiateInFlight?: number;
  initiateMayHaveRun?: boolean;
  /**
   * Set before the first `AuthorizePaymentIntent`. From then on money may have moved, so the
   * backend never cancels this intent on the buyer's behalf, whatever the Authorize outcome.
   */
  authorizeAttempted?: boolean;
  /**
   * A new checkout is being created to replace this session. While it is pending, this session's
   * Initiate is refused, so the old payment can't reach a provider after the replacement.
   */
  replacementInFlight?: number;
  /** Set once a successful replacement has consumed this session. */
  replaced?: boolean;
  /** Connector type resolved from the connector AgentCore returned on initiate. */
  processor?: Processor;
  partnerIntentReference?: string;
  csrfSecretHash: string;
  createdAt: string;
  expiresAt: string;
};

function sha256(value: string): string {
  return createHash("sha256").update(value).digest("hex");
}

/** Constant-time compare of two hex digests of equal length. */
function safeEqualHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  return timingSafeEqual(Buffer.from(a, "hex"), Buffer.from(b, "hex"));
}

export class CheckoutSessionStore {
  private readonly byHash = new Map<string, BrowserCheckoutSession>();

  constructor(private readonly ttlMinutes: number) {}

  /**
   * Create a session for a known merchant site. Returns the raw cookie value and CSRF token
   * exactly once; only their hashes are stored.
   */
  create(merchantSiteId: string, userId: string): {
    rawSessionId: string;
    rawCsrfToken: string;
    record: BrowserCheckoutSession;
  } {
    const rawSessionId = randomBytes(32).toString("base64url");
    const rawCsrfToken = randomBytes(32).toString("base64url");
    const now = Date.now();
    const record: BrowserCheckoutSession = {
      checkoutSessionIdHash: sha256(rawSessionId),
      merchantSiteId,
      userId,
      csrfSecretHash: sha256(rawCsrfToken),
      createdAt: new Date(now).toISOString(),
      expiresAt: new Date(now + this.ttlMinutes * 60_000).toISOString(),
    };
    this.byHash.set(record.checkoutSessionIdHash, record);
    return { rawSessionId, rawCsrfToken, record };
  }

  /** Look up a live session by its raw cookie value. Expired sessions are dropped. */
  get(rawSessionId: string | undefined): BrowserCheckoutSession | undefined {
    if (!rawSessionId) return undefined;
    const record = this.byHash.get(sha256(rawSessionId));
    if (!record) return undefined;
    if (Date.parse(record.expiresAt) <= Date.now()) {
      this.byHash.delete(record.checkoutSessionIdHash);
      return undefined;
    }
    return record;
  }

  /** Verify a CSRF token against the session. Constant-time, hash-based. */
  verifyCsrf(record: BrowserCheckoutSession, rawCsrfToken: string | undefined): boolean {
    if (!rawCsrfToken) return false;
    return safeEqualHex(record.csrfSecretHash, sha256(rawCsrfToken));
  }

  /** Bind server-side resource ids to the session. The browser never supplies these. */
  bind(record: BrowserCheckoutSession, patch: Partial<BrowserCheckoutSession>): void {
    Object.assign(record, patch);
  }

  /** End a session: its cookie and CSRF token stop working at once. */
  delete(record: BrowserCheckoutSession): void {
    this.byHash.delete(record.checkoutSessionIdHash);
  }
}

/** Cookie flags every session cookie carries. `secure` is true for every HTTPS site. */
export function serializeSessionCookie(
  name: string,
  value: string,
  ttlMinutes: number,
  secure: boolean,
): string {
  const parts = [
    `${name}=${value}`,
    "HttpOnly",
    "SameSite=Lax",
    "Path=/",
    `Max-Age=${ttlMinutes * 60}`,
  ];
  if (secure) parts.push("Secure");
  return parts.join("; ");
}

/** Parse a `Cookie` header into a name→value map. */
export function parseCookies(header: string | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  if (!header) return out;
  for (const pair of header.split(";")) {
    const index = pair.indexOf("=");
    if (index === -1) continue;
    const key = pair.slice(0, index).trim();
    const value = pair.slice(index + 1).trim();
    if (key) out[key] = value;
  }
  return out;
}
