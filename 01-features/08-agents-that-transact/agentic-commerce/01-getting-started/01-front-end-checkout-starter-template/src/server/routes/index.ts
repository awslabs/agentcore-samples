/**
 * The merchant backend's HTTP surface.
 *
 * Handlers are transport-agnostic: each takes a normalized request and returns a normalized
 * response, so they are unit-testable without a live socket. The Node entry in `../http.ts`
 * adapts `node:http` to these.
 *
 * The flow, one route per step:
 *   POST /api/checkout            the connector (the only one, or the buyer's method's) → CreatePaymentIntent
 *   POST /api/buyer-approval-url  CreateBuyerApprovalUrl for the exact request origin
 *   POST /api/payments/initiate   after CONFIRMED: check correlation, InitiatePaymentIntent
 *   POST /api/payments/complete   after the PSP returns: one-time state, AuthorizePaymentIntent
 *                                 (Amazon Pay: after the redirect back to RETURN_PATH, with its session ID)
 *   GET  /api/payments/status     optional recovery read (GetPaymentIntent)
 *
 * Security boundary enforced here:
 *   - state-changing requests require an exact `Origin` match and a valid CSRF token;
 *   - every resource id (PaymentIntent, connector) is read from the server-side session, so the
 *     browser cannot address another buyer's checkout;
 *   - the order amount is server-owned, and the connector is chosen by server config;
 *   - a missing or foreign session returns a uniform 404 that discloses nothing;
 *   - completing a provider interaction requires one-time return state.
 */
import { randomUUID } from "node:crypto";
import { AMAZON_CHECKOUT_SESSION_ID, AMAZON_PAY_RETURN_PATH } from "../../payments/amazon-pay/return.js";
import type { AppConfig, MerchantSite } from "../config/index.js";
import {
  serializeSessionCookie,
  type BrowserCheckoutSession,
  type CheckoutSessionStore,
} from "../checkout-session/index.js";
import { findMerchantByExactOrigin } from "../merchant-origin-registry/index.js";
import type { ReturnStateStore } from "../return-state/index.js";
import {
  AgentCoreNotConfiguredError,
  AgentCoreServiceError,
  isDefiniteRefusal,
  type AgentCoreClient,
  type Money,
} from "../agentcore/index.js";
import {
  offeredPaymentMethods,
  processorForConnectorId,
  routeForCheckout,
  singleConnectorId,
} from "../payment-routing/index.js";

export type RouteRequest = {
  method: string;
  path: string;
  origin?: string | undefined;
  csrfToken?: string | undefined;
  cookies: Record<string, string>;
  body: unknown;
};

export type RouteResponse = {
  status: number;
  json: unknown;
  setCookie?: string;
};

/**
 * Supplies the order for one request: `GET /api/cart` shows it and `POST /api/checkout` charges
 * it. A store with a cart per buyer looks the buyer up from the request, for example by cookie.
 * It may throw a `RouteResponse` to refuse the request.
 */
export type GetOrder = (req: RouteRequest) => AppConfig["order"] | Promise<AppConfig["order"]>;

/**
 * A PaymentIntent the store's backend already created, for example in an agent's checkout tool,
 * for the buyer to approve and pay on this page. It is looked up on the server, never named by the
 * browser, and `userId` must be the one the intent was created with.
 */
export type ExistingIntent = { paymentIntentId: string; userId: string };

/**
 * Supplies the existing PaymentIntent for one `POST /api/checkout`, or `undefined` to create a new
 * one from `getOrder` as usual. It may throw a `RouteResponse` to refuse the request.
 */
export type GetExistingIntent = (
  req: RouteRequest,
) => ExistingIntent | undefined | Promise<ExistingIntent | undefined>;

// An existing intent can be taken over only before any approval was recorded or payment started.
const ADOPTABLE_APPROVAL = new Set(["BUYER_APPROVAL_REQUIRED", "BUYER_APPROVAL_IN_PROGRESS", "BUYER_APPROVAL_EXPIRED"]);

export type RouterDeps = {
  config: AppConfig;
  sessions: CheckoutSessionStore;
  returnStates: ReturnStateStore;
  agentCore: AgentCoreClient;
  /** Defaults to `config.order` for every request. */
  getOrder?: GetOrder | undefined;
  /** Optional. Without it, every checkout creates a new PaymentIntent. */
  getExistingIntent?: GetExistingIntent | undefined;
};

const NOT_FOUND: RouteResponse = { status: 404, json: { error: "NOT_FOUND" } };

// Amazon Pay's return path and session ID format, shared with the checkout page.
const RETURN_PATH = AMAZON_PAY_RETURN_PATH;

function asObject(body: unknown): Record<string, unknown> {
  return typeof body === "object" && body !== null ? (body as Record<string, unknown>) : {};
}

function requireString(body: Record<string, unknown>, key: string): string {
  const value = body[key];
  if (typeof value !== "string" || value.length === 0) {
    throw new BadRequest(`${key} is required`);
  }
  return value;
}

function requirePositiveInteger(body: Record<string, unknown>, key: string): number {
  const value = body[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    throw new BadRequest(`${key} must be a positive integer`);
  }
  return value;
}

/** End the request with a fixed error code. Never pass provider or AgentCore detail here. */
function fail(status: number, error: string): never {
  throw { status, json: { error } } satisfies RouteResponse;
}

class BadRequest extends Error {}

/** An error response thrown on purpose: a 4xx or 5xx status and a JSON body. */
function isThrownResponse(err: unknown): err is RouteResponse {
  if (typeof err !== "object" || err === null) return false;
  const { status, json } = err as { status?: unknown; json?: unknown };
  return typeof status === "number" && status >= 400 && status <= 599 && json !== undefined && typeof json !== "function";
}

/**
 * Copy the fields the backend uses from the order `getOrder` returned, as plain data. A later
 * change to the store's cart can't alter what this request charges or shows, and an order with
 * getters, methods or a Proxy copies like any other. A missing cart is refused as empty; a cart
 * without a usable total is the store's bug, refused as INVALID_ORDER before any AgentCore call.
 */
function copyOrder(order: AppConfig["order"] | undefined): AppConfig["order"] {
  if (!order || !Array.isArray(order.lineItems)) fail(409, "CART_EMPTY");
  // An empty cart has nothing to charge, so one without a total is still just empty.
  if (order.lineItems.length === 0 && !isMoney(order.totalAmount)) fail(409, "CART_EMPTY");
  const lineItems = order.lineItems.map(({ sku, name, quantity, amount }) => ({ sku, name, quantity, amount: moneyOf(amount) }));
  const totalAmount = moneyOf(order.totalAmount);
  if (lineItems.length > 0 && !(Number(totalAmount.value) > 0)) invalidOrder();
  return { lineItems, totalAmount };
}

function isMoney(money: Money | undefined): money is Money {
  return typeof money?.value === "string" && typeof money.currency === "string";
}

function moneyOf(money: Money | undefined): Money {
  if (!isMoney(money)) invalidOrder();
  return { value: money.value, currency: money.currency };
}

/** Logged without the order's contents, so the merchant can find the cause. */
function invalidOrder(): never {
  console.error("getOrder returned an order without a usable amount (see GetOrder in src/server/routes/index.ts)");
  fail(500, "INVALID_ORDER");
}

/**
 * Stripe.js needs the merchant's publishable key. AgentCore's Stripe `partnerIntentData` is the
 * PaymentIntent's `clientSecret` only, so the backend adds the merchant's own key from
 * STRIPE_PUBLISHABLE_KEY. If AgentCore ever includes a key, it takes precedence.
 */
function withStripePublishableKey(partnerIntentData: unknown, publishableKey: string): unknown {
  if (!publishableKey || typeof partnerIntentData !== "object" || partnerIntentData === null) return partnerIntentData;
  if ("publishableKey" in partnerIntentData) return partnerIntentData;
  return { ...partnerIntentData, publishableKey };
}

/**
 * PayPal's JavaScript SDK v6 starts with the merchant's public client ID. AgentCore's PayPal
 * `partnerIntentData` is the order ID only, so the backend adds the merchant's own client ID from
 * PAYPAL_CLIENT_ID, and the PayPal environment. The page starts PayPal in sandbox mode, to match a
 * SANDBOX credential provider. Values AgentCore returns take precedence.
 */
function withPayPalClientId(partnerIntentData: unknown, clientId: string): unknown {
  if (!clientId || typeof partnerIntentData !== "object" || partnerIntentData === null) return partnerIntentData;
  return { clientId, environment: "sandbox", ...partnerIntentData };
}

// AgentCore doesn't say which region checkout.js needs, so the backend adds AMAZON_PAY_REGION. It
// takes precedence over a region from AgentCore.
function withAmazonPayRegion(partnerIntentData: unknown, region: string): unknown {
  if (!region || typeof partnerIntentData !== "object" || partnerIntentData === null) return partnerIntentData;
  return { ...partnerIntentData, region };
}

export function createRouter(deps: RouterDeps) {
  const { config, sessions, returnStates, agentCore, getOrder = () => config.order, getExistingIntent } = deps;
  const { paymentManagerArn } = config;


  /** Resolve the session from the cookie, or throw a uniform not-found. */
  function sessionOr404(req: RouteRequest): BrowserCheckoutSession {
    const record = sessions.get(req.cookies[config.cookieName]);
    if (!record) throw NOT_FOUND;
    return record;
  }

  /** For state-changing routes: exact origin match against the session's site, plus CSRF. */
  function assertOriginAndCsrf(req: RouteRequest, session: BrowserCheckoutSession): MerchantSite {
    const site = findMerchantByExactOrigin(config, req.origin);
    if (!site || site.id !== session.merchantSiteId) throw NOT_FOUND;
    if (!sessions.verifyCsrf(session, req.csrfToken)) fail(403, "CSRF_FAILED");
    return site;
  }

  /** The buyer's current session, when the request proves it owns it: cookie, site and CSRF. */
  function ownedSession(req: RouteRequest, site: MerchantSite): BrowserCheckoutSession | undefined {
    const session = sessions.get(req.cookies[config.cookieName]);
    if (!session || session.merchantSiteId !== site.id || !sessions.verifyCsrf(session, req.csrfToken)) return undefined;
    return session;
  }

  /**
   * A new checkout replaces the buyer's previous one, for example when they change payment
   * method: AgentCore fixes the connector when it creates the intent, so another method needs
   * another intent and another approval. It runs after the new intent is created, so a failed
   * create leaves the previous checkout as it was.
   *
   * The previous intent is cancelled, best effort, only when it never reached its PSP or wallet:
   * it was never initiated, or every Initiate was definitely refused. Once Authorize has been
   * attempted, the buyer has been to the provider and back, so the intent is left to AgentCore's
   * payment window even when Authorize was refused. The session is deleted once the cancel
   * settles, so its CSRF token and one-time return states stop working.
   */
  async function replacePreviousCheckout(
    previous: BrowserCheckoutSession | undefined,
    nextPaymentIntentId?: string,
  ): Promise<void> {
    if (!previous || previous.replaced) return;
    sessions.bind(previous, { replaced: true });
    const mayHavePaid = previous.authorizeAttempted === true || previous.initiateClientToken !== undefined;
    // A new checkout of the same existing intent (for example after a reload) must not cancel it.
    const sameIntent = previous.paymentIntentId !== undefined && previous.paymentIntentId === nextPaymentIntentId;
    if (!previous.paymentIntentId || mayHavePaid || sameIntent || !agentCore.cancelPaymentIntent) {
      sessions.delete(previous);
      return;
    }
    // Keep the session findable, with replacementInFlight still set, until the cancel settles:
    // a second checkout with the same cookie then meets the 409 gate instead of finding no session.
    try {
      await agentCore.cancelPaymentIntent({
        paymentManagerArn,
        userId: previous.userId,
        paymentIntentId: previous.paymentIntentId,
        clientToken: randomUUID(),
      });
    } catch (err) {
      // Best effort: an old intent never blocks the new checkout. The AWS client already logged
      // the exception name; an unexpected error is logged by name only, never its message.
      if (!(err instanceof AgentCoreServiceError)) {
        console.error(`CancelPaymentIntent failed: ${err instanceof Error ? err.name : "Error"}`);
      }
    } finally {
      sessions.delete(previous);
    }
  }

  async function handle(req: RouteRequest): Promise<RouteResponse> {
    try {
      // The methods the picker offers. Public: it reveals no connector id.
      // promptForMethod is false for a single-PSP merchant (use case 1): no method to pick.
      if (req.method === "GET" && req.path === "/api/payment-methods") {
        return {
          status: 200,
          json: { paymentMethods: offeredPaymentMethods(config), promptForMethod: !singleConnectorId(config) },
        };
      }

      // The server-owned cart the buyer confirms: config.order, or the buyer's own cart from
      // getOrder. It holds no session or resource id. Every response is sent with
      // Cache-Control: no-store (see http.ts), so a shared cache can't serve one buyer's cart to another.
      if (req.method === "GET" && req.path === "/api/cart") {
        return { status: 200, json: copyOrder(await getOrder(req)) };
      }

      // Start a checkout: the only route that creates a session. The merchant is derived from
      // the exact request Origin and the cart from `getOrder` (server config by default), never
      // from the body. The body names a method only when the buyer picked one (use case 2).
      if (req.method === "POST" && req.path === "/api/checkout") {
        const site = findMerchantByExactOrigin(config, req.origin);
        if (!site) return NOT_FOUND;
        const method = asObject(req.body)["paymentMethod"];
        // An intent the store already created: checked, then used instead of a new one. Its
        // connector was fixed when it was created, so the buyer doesn't pick a method.
        const existing = getExistingIntent ? await getExistingIntent(req) : undefined;
        const adopted = existing
          ? await agentCore.getPaymentIntent({
              paymentManagerArn,
              userId: existing.userId,
              paymentIntentId: existing.paymentIntentId,
            })
          : undefined;
        if (
          adopted &&
          (adopted.status !== "CREATED" ||
            !ADOPTABLE_APPROVAL.has(adopted.buyerApprovalStatus) ||
            processorForConnectorId(config, adopted.paymentConnectorId) === undefined)
        ) {
          fail(409, "INTENT_NOT_PAYABLE");
        }
        const route = adopted ? { paymentConnectorId: adopted.paymentConnectorId } : routeForCheckout(config, method);
        if (!route) fail(400, method == null ? "PAYMENT_METHOD_REQUIRED" : "UNSUPPORTED_PAYMENT_METHOD");
        // Copy the order once, so the PaymentIntent and the amount the page shows are the same
        // cart, even if the store changes it while AgentCore responds. For an existing intent,
        // getOrder must return the cart that intent was created for.
        const order = copyOrder(await getOrder(req));
        if (order.lineItems.length === 0) fail(409, "CART_EMPTY");

        const userId = existing?.userId ?? randomUUID();
        // Amazon Pay ends by loading returnUrl in the checkout tab, so it gets the return path.
        const returnPath =
          processorForConnectorId(config, route.paymentConnectorId) === "AMAZON_PAY" ? RETURN_PATH : "/";
        // Mark the previous checkout as being replaced before the create await, so its page
        // can't start a payment while the new intent is pending. A failed create restores it.
        const previous = ownedSession(req, site);
        if (previous) {
          // One replacement at a time per previous session: a second create would leave its own
          // intent orphaned, because the first replacement ends the session.
          // shortcut: a create that never settles holds this session's checkout (409
          // CHECKOUT_IN_PROGRESS) until the session TTL (SESSION_TTL_MINUTES, default 30); a
          // cancel that never settles holds it the same way; a production backend would bound the
          // AgentCore calls.
          if ((previous.replacementInFlight ?? 0) > 0) fail(409, "CHECKOUT_IN_PROGRESS");
          sessions.bind(previous, { replacementInFlight: (previous.replacementInFlight ?? 0) + 1 });
        }
        let intent;
        try {
          intent = adopted ?? await agentCore.createPaymentIntent({
            paymentManagerArn,
            userId,
            paymentConnectorId: route.paymentConnectorId,
            checkoutDetails: {
              totalAmount: order.totalAmount,
              merchant: { name: site.displayName, website: site.origin },
              lineItems: order.lineItems.map(({ sku, quantity, amount }) => ({ sku, quantity, amount })),
              returnUrl: `${site.origin}${returnPath}`,
            },
            captureStrategy: config.captureStrategy,
            clientToken: randomUUID(),
          });
        } catch (err) {
          if (previous) {
            sessions.bind(previous, {
              replacementInFlight: Math.max(0, (previous.replacementInFlight ?? 1) - 1),
            });
          }
          throw err;
        }
        // Only now that the new intent exists: a failed create left the previous checkout usable.
        await replacePreviousCheckout(previous, intent.paymentIntentId);
        const created = sessions.create(site.id, userId);
        sessions.bind(created.record, {
          ...(route.paymentMethod ? { paymentMethod: route.paymentMethod } : {}),
          paymentConnectorId: route.paymentConnectorId,
          paymentIntentId: intent.paymentIntentId,
        });
        return {
          status: 200,
          json: {
            amount: order.totalAmount.value,
            currency: order.totalAmount.currency,
            merchant: { name: site.displayName },
            ...(route.paymentMethod ? { paymentMethod: route.paymentMethod } : {}),
            csrfToken: created.rawCsrfToken,
          },
          // `Secure` follows the site's scheme: every HTTPS site gets it, and local HTTP
          // development still works in Safari, which drops Secure cookies on http://localhost.
          setCookie: serializeSessionCookie(
            config.cookieName,
            created.rawSessionId,
            config.sessionTtlMinutes,
            site.origin.startsWith("https://"),
          ),
        };
      }

      // One approval attempt. Every call uses a new clientToken, so it is also how the page
      // retries after REJECTED or EXPIRED. The URL is a bearer capability: returned to the
      // same-origin browser, never logged.
      if (req.method === "POST" && req.path === "/api/buyer-approval-url") {
        const session = sessionOr404(req);
        const site = assertOriginAndCsrf(req, session);
        if (!session.paymentIntentId) return NOT_FOUND;
        // No replacement guard here: minting another approval URL cannot reach money once the
        // checkout is being replaced, because Initiate is refused with CHECKOUT_BEING_REPLACED
        // and the session is deleted when the old intent's cancel settles.
        const created = await agentCore.createBuyerApprovalUrl({
          paymentManagerArn,
          userId: session.userId,
          paymentIntentId: session.paymentIntentId,
          parentOrigin: site.origin,
          clientToken: randomUUID(),
        });
        if (created.paymentIntentId !== session.paymentIntentId) fail(502, "AGENTCORE_ERROR");
        sessions.bind(session, { approvalPaymentIntentVersion: created.paymentIntentVersion });
        return { status: 200, json: { buyerApprovalUrl: created.buyerApprovalUrl } };
      }

      // After the SDK resolves CONFIRMED. The browser echoes the SDK's PaymentIntent identity
      // only so it can be checked against this session; AgentCore itself verifies approval.
      if (req.method === "POST" && req.path === "/api/payments/initiate") {
        const session = sessionOr404(req);
        assertOriginAndCsrf(req, session);
        if (!session.paymentIntentId || !session.paymentConnectorId) {
          return NOT_FOUND;
        }
        // A new checkout is being created to replace this one. Its old payment must not reach a
        // provider now, or it would complete after the replacement and get a 404 here.
        if ((session.replacementInFlight ?? 0) > 0) fail(409, "CHECKOUT_BEING_REPLACED");
        const body = asObject(req.body);
        const paymentIntentId = requireString(body, "paymentIntentId");
        const paymentIntentVersion = requirePositiveInteger(body, "paymentIntentVersion");
        if (
          paymentIntentId !== session.paymentIntentId ||
          paymentIntentVersion !== session.approvalPaymentIntentVersion
        ) {
          fail(409, "APPROVAL_MISMATCH");
        }

        session.initiateClientToken ??= randomUUID();
        sessions.bind(session, { initiateInFlight: (session.initiateInFlight ?? 0) + 1 });
        let initiated: Awaited<ReturnType<AgentCoreClient["initiatePaymentIntent"]>>;
        try {
          initiated = await agentCore.initiatePaymentIntent({
            paymentManagerArn,
            userId: session.userId,
            paymentIntentId: session.paymentIntentId,
            clientToken: session.initiateClientToken,
          });
        } catch (err) {
          const inFlight = Math.max(0, (session.initiateInFlight ?? 1) - 1);
          const definite = isDefiniteRefusal(err);
          sessions.bind(session, {
            initiateInFlight: inFlight,
            // A timeout, a 5xx, a throttle or a conflict may have reached the provider.
            ...(definite ? {} : { initiateMayHaveRun: true }),
          });
          // Reopen only when every attempt was definitely refused and none is in flight. A
          // refused concurrent request must not reopen an intent another request initiated.
          if (definite && inFlight === 0 && session.initiateMayHaveRun !== true) {
            delete session.initiateClientToken;
          }
          throw err;
        }
        sessions.bind(session, {
          initiateInFlight: Math.max(0, (session.initiateInFlight ?? 1) - 1),
          initiateMayHaveRun: true,
        });
        // A replacement may have started while AgentCore ran. Do not hand the old page a provider
        // form that can no longer complete; leave the intent alone for AgentCore's payment window.
        if ((session.replacementInFlight ?? 0) > 0) fail(409, "CHECKOUT_BEING_REPLACED");
        if (initiated.paymentConnectorId !== session.paymentConnectorId) fail(502, "CONNECTOR_MISMATCH");
        const processor = processorForConnectorId(config, initiated.paymentConnectorId);
        if (!processor) fail(502, "CONNECTOR_NOT_CONFIGURED");

        sessions.bind(session, { processor, partnerIntentReference: initiated.partnerIntentReference });
        const partnerIntentData =
          processor === "STRIPE"
            ? withStripePublishableKey(initiated.partnerIntentData, config.stripePublishableKey)
            : processor === "PAYPAL"
              ? withPayPalClientId(initiated.partnerIntentData, config.paypalClientId)
              : processor === "AMAZON_PAY"
                ? withAmazonPayRegion(initiated.partnerIntentData, config.amazonPayRegion)
                : initiated.partnerIntentData;
        const returnState = returnStates.create({
          checkoutSessionIdHash: session.checkoutSessionIdHash,
          merchantSiteId: session.merchantSiteId,
          paymentIntentId: session.paymentIntentId,
          partnerIntentReference: initiated.partnerIntentReference,
          processor,
        });

        return {
          status: 200,
          json: {
            processor,
            ...(session.paymentMethod ? { paymentMethod: session.paymentMethod } : {}),
            partnerIntentData,
            returnState,
          },
        };
      }

      // The provider returned control (in page or after a redirect). Authorize once, then report
      // the authoritative status AgentCore returns.
      if (req.method === "POST" && req.path === "/api/payments/complete") {
        const session = sessionOr404(req);
        assertOriginAndCsrf(req, session);
        if (!session.paymentIntentId || !session.processor) return NOT_FOUND;
        const body = asObject(req.body);
        // Check the ID's format before using the one-time state. AgentCore checks that the Amazon
        // Pay session belongs to this payment intent.
        let partnerCallbackResult: string | undefined;
        if (session.processor === "AMAZON_PAY") {
          const raw = body["partnerCallbackResult"];
          if (typeof raw !== "string" || !AMAZON_CHECKOUT_SESSION_ID.test(raw)) {
            fail(400, "PARTNER_CALLBACK_RESULT_INVALID");
          }
          partnerCallbackResult = raw;
        }
        // A real backend would retry AuthorizePaymentIntent with the same clientToken when an answer
        // is lost. This sample uses a new one each time, so the page reads the status instead.
        const consumed = returnStates.consume({
          rawToken: typeof body["returnState"] === "string" ? body["returnState"] : undefined,
          checkoutSessionIdHash: session.checkoutSessionIdHash,
          expectedProcessor: session.processor,
        });
        if (!consumed.ok) fail(400, consumed.reason);

        // From the first Authorize attempt on, money may have moved, so a replacement must not
        // cancel this intent. That holds for every outcome, including a definite refusal: the
        // buyer has already been to the provider and back.
        sessions.bind(session, { authorizeAttempted: true });
        let intent;
        try {
          intent = await agentCore.authorizePaymentIntent({
            paymentManagerArn,
            userId: session.userId,
            paymentIntentId: session.paymentIntentId,
            clientToken: randomUUID(),
            ...(partnerCallbackResult ? { partnerCallbackResult } : {}),
          });
        } catch (err) {
          // Amazon Pay and PayPal: only a first-attempt ValidationException proves AgentCore
          // refused the payment before charging anything, so it is "not completed". Any other
          // error, including a retried or metadata-less ValidationException, leaves the result
          // unknown. AccessDeniedException and ResourceNotFoundException stay generic 502s.
          const notCompleted =
            (session.processor === "AMAZON_PAY" || session.processor === "PAYPAL") &&
            err instanceof AgentCoreServiceError &&
            err.code === "ValidationException" &&
            isDefiniteRefusal(err);
          if (notCompleted) {
            return { status: 402, json: { error: "PAYMENT_NOT_COMPLETED" } };
          }
          throw err;
        }
        return { status: 200, json: { status: intent.status } };
      }

      // Optional recovery read, for example after a lost response.
      if (req.method === "GET" && req.path === "/api/payments/status") {
        const session = sessionOr404(req);
        if (!session.paymentIntentId) return NOT_FOUND;
        const intent = await agentCore.getPaymentIntent({
          paymentManagerArn,
          userId: session.userId,
          paymentIntentId: session.paymentIntentId,
        });
        return {
          status: 200,
          json: { status: intent.status, buyerApprovalStatus: intent.buyerApprovalStatus },
        };
      }

      return NOT_FOUND;
    } catch (err) {
      if (err instanceof BadRequest) {
        return { status: 400, json: { error: err.message } };
      }
      if (err instanceof AgentCoreServiceError) {
        // A state conflict is the caller's to resolve (for example, approval already confirmed);
        // anything else is reported generically.
        return err.code === "ConflictException"
          ? { status: 409, json: { error: "CONFLICT" } }
          : { status: 502, json: { error: "AGENTCORE_ERROR" } };
      }
      if (err instanceof AgentCoreNotConfiguredError) {
        console.error(err.message);
        const error = err.missing === "CLIENT_PACKAGE" ? "AGENTCORE_CLIENT_MISSING" : "AGENTCORE_NOT_CONFIGURED";
        return { status: 503, json: { error } };
      }
      // A thrown RouteResponse (uniform 404, CSRF 403, fixed error codes, or a refusal from
      // getOrder) is returned as its status and JSON body only, so a refusal can't set a cookie.
      // Anything else, such as a fetch Response, becomes a 500.
      if (isThrownResponse(err)) return { status: err.status, json: err.json };
      throw err;
    }
  }

  return { handle };
}
