/**
 * The checkout page.
 *
 * One provider-agnostic flow, for both of the design's use cases:
 *   1. The buyer confirms the cart. With one PSP (use case 1), the backend creates the
 *      PaymentIntent right away. With several (use case 2), the buyer first picks a payment
 *      method, and the backend maps it to that PSP's connector.
 *   2. Capture buyer approval from a user click (never a mount effect).
 *   3. On `CONFIRMED`, the backend initiates payment and returns the processor and bootstrap.
 *   4. Mount that processor's experience through the wrapper.
 *   5. When the provider returns control, the backend authorizes and reports the status. A
 *      redirect-based provider (Amazon Pay) loads the return path in this tab instead; this page
 *      then does this step as it loads (`redirectReturn`).
 *
 * The page contains no provider names or branches. It never treats a browser event as proof
 * of payment: only the backend status is authoritative.
 */
import { useEffect, useRef, useState } from "react";
import { PaymentWrapperError, type PaymentMethod } from "../../payments/core/index.js";
import { recordBuyerApprovalEvent, recordPaymentInteractionEvent } from "../telemetry/index.js";
import { ApprovalWidgetError, isAbortError, type ApprovalCorrelation } from "./approval.js";
import { CheckoutRequestError, discardHeldRedirect, unfinishedHeldReturn, type Cart, type PaymentStatus, type StartedCheckout } from "./backend.js";
import type { RedirectReturn } from "./redirect-return.js";
import { createCheckoutRuntime, type CheckoutRuntime } from "./runtime.js";
import { useExclusiveRun, type Run } from "./useExclusiveRun.js";
import { formatCents, lineTotalCents } from "../../shared/money.js";

type Phase =
  | { name: "loading" }
  | { name: "unavailable"; reason?: "NO_METHODS" | "RETURN_NOT_COMPLETED" }
  | { name: "cart" }
  | { name: "choose-method" }
  | { name: "starting" }
  | { name: "approving" }
  | { name: "preparing" }
  /** submitted: the buyer submitted the provider's form, so the payment may complete there. */
  | { name: "paying"; submitted?: boolean }
  | { name: "completing" }
  /** `notCompleted`: AgentCore refused the payment; nothing was charged. */
  | { name: "status"; status: string; notCompleted?: true }
  | { name: "approval-ended"; outcome: "REJECTED" | "EXPIRED" }
  | { name: "canceled" }
  | { name: "error"; message: string };

/** Where "Try again" resumes: a new checkout, a new approval attempt, or payment after approval. */
type Resume = "checkout" | "approval" | "return" | ApprovalCorrelation;

/**
 * Authoritative PaymentIntent statuses after which paying again makes no sense. Anything else
 * (for example INITIATED, when the provider has not completed the payment, or while an INSTANT
 * capture is still settling) offers Try again. CAPTURE_PENDING is a capture status, not a
 * PaymentIntent status, and the backend never sends it to the page.
 */
const FINISHED_STATUSES = new Set(["AUTHORIZED", "PARTIALLY_CAPTURED", "CAPTURED", "FAILED", "CANCELLED"]);

const METHOD_LABELS: Record<PaymentMethod, string> = {
  CARD: "Credit / debit card",
  PAYPAL: "PayPal",
  AMAZON_PAY: "Amazon Pay",
};

/** A second checkout for the same session arrived while the first replacement was still starting. */
const CHECKOUT_IN_PROGRESS_MESSAGE = "A checkout is still starting. Try again in a moment.";

function statusText(phase: Phase): string {
  switch (phase.name) {
    case "loading":
      return "Loading…";
    case "unavailable":
      if (phase.reason === "NO_METHODS") return "No payment methods are configured.";
      if (phase.reason === "RETURN_NOT_COMPLETED") {
        return "Checkout is unavailable, so your payment isn't confirmed yet. Reload the page to finish.";
      }
      return "Checkout is unavailable.";
    case "cart":
    case "choose-method":
      return "";
    case "starting":
      return "Starting checkout…";
    case "approving":
      return "Approve the payment below.";
    case "preparing":
      return "Preparing payment…";
    case "paying":
      return "Complete your payment below.";
    case "completing":
      return "Confirming your payment…";
    case "status":
      return phase.notCompleted
        ? `Payment not completed (status: ${phase.status}). Choose Try again to pay again.`
        : `Payment status: ${phase.status}`;
    case "approval-ended":
      return phase.outcome === "REJECTED" ? "Payment approval was declined." : "Payment approval expired.";
    case "canceled":
      return "Checkout canceled.";
    case "error":
      return phase.message === "CHECKOUT_IN_PROGRESS"
        ? CHECKOUT_IN_PROGRESS_MESSAGE
        : `Something went wrong: ${phase.message}`;
  }
}

export type CheckoutPageProps = {
  createRuntime?: () => Promise<CheckoutRuntime>;
  /** Set when this page load is a provider's return; the page then completes that payment. */
  redirectReturn?: RedirectReturn | null;
  /**
   * For a host that already showed the cart, such as an agent's chat: no page heading or cart
   * table, and with several PSPs and wallets the checkout opens on "How would you like to pay?".
   * The buyer's click there (or on "Continue to checkout" with one PSP or wallet) still starts the
   * approval.
   */
  embedded?: boolean;
  /** Called with each authoritative status from the backend, for example to tell the agent. */
  onStatus?: (status: string) => void;
  /**
   * Called with true when the buyer submits the PSP's or wallet's form, and with false once the
   * payment has a status, an error or a cancel (or the page unmounts). In between, the payment may
   * complete at the provider, so a host should offer nothing that would end this page, such as a
   * chat's New conversation.
   */
  onPaymentInProgress?: (inProgress: boolean) => void;
  /**
   * A method to select first on "How would you like to pay?", for example one the buyer named in
   * a chat. Ignored unless the merchant offers it. It only selects the option: the buyer still
   * confirms with Continue, and the backend still maps the method to its connector.
   */
  preferredMethod?: PaymentMethod;
};

export function CheckoutPage({
  createRuntime = createCheckoutRuntime,
  redirectReturn = null,
  embedded = false,
  onStatus,
  onPaymentInProgress,
  preferredMethod,
}: CheckoutPageProps = {}) {
  const [phase, setPhase] = useState<Phase>(
    redirectReturn && !("canceled" in redirectReturn) ? { name: "completing" } : { name: "loading" },
  );
  const [cart, setCart] = useState<Cart | null>(null);
  const [methods, setMethods] = useState<readonly PaymentMethod[]>([]);
  const [promptForMethod, setPromptForMethod] = useState(false);
  const [methodsLoaded, setMethodsLoaded] = useState(false);
  const [selected, setSelected] = useState<PaymentMethod | null>(null);
  const [summary, setSummary] = useState<StartedCheckout | null>(null);

  const runtimeRef = useRef<CheckoutRuntime | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const resumeRef = useRef<Resume>("checkout");
  /** The method of the last checkout attempt (none in use case 1), so Try again can repeat it. */
  const methodRef = useRef<PaymentMethod | undefined>(undefined);
  const start = useExclusiveRun(containerRef, showError);
  const preferredRef = useRef(preferredMethod);
  /** The return state works once, so the return is completed once even if the effect runs again. */
  const returnStartedRef = useRef(false);

  useEffect(() => {
    let active = true;
    createRuntime()
      .then(async (runtime) => {
        if (!active) return;
        runtimeRef.current = runtime;
        // A provider's return completes first, without waiting for the cart: the buyer has paid.
        if (redirectReturn && !("canceled" in redirectReturn) && !returnStartedRef.current) {
          returnStartedRef.current = true;
          start((run) => completeReturn(run, redirectReturn, "resumed" in redirectReturn));
        }
        const [loadedCart, options] = await Promise.all([runtime.backend.getCart(), runtime.backend.listPaymentMethods()]);
        if (!active) return;
        setCart(loadedCart);
        setMethods(options.paymentMethods);
        setPromptForMethod(options.promptForMethod);
        setMethodsLoaded(true);
        // Read once, at load: a preference that arrives later doesn't move the buyer's selection.
        const preferred = preferredRef.current;
        setSelected(preferred && options.paymentMethods.includes(preferred) ? preferred : (options.paymentMethods[0] ?? null));
        if (!redirectReturn) {
          setPhase(
            !options.paymentMethods.length
              ? { name: "unavailable", reason: "NO_METHODS" }
              : embedded && options.promptForMethod
                ? { name: "choose-method" }
                : { name: "cart" },
          );
        } else if ("canceled" in redirectReturn) {
          // Shown once the payment methods are known, so Try again can offer them again.
          setPhase({ name: "canceled" });
        }
      })
      .catch(() => {
        if (!active) return;
        if (!redirectReturn || "canceled" in redirectReturn) setPhase({ name: "unavailable" });
        else if (!runtimeRef.current) setPhase({ name: "unavailable", reason: "RETURN_NOT_COMPLETED" });
        // Otherwise the return is completing, and shows its own outcome; the cart only matters afterwards.
      });
    return () => {
      active = false;
    };
    // Runs once per page load: `redirectReturn` is read once, before the first render.
  }, [createRuntime, embedded]);

  const onStatusRef = useRef(onStatus);
  onStatusRef.current = onStatus;
  useEffect(() => {
    if (phase.name === "status") onStatusRef.current?.(phase.status);
  }, [phase]);

  // From the buyer's submit until the backend reports the outcome, the payment may complete at the
  // provider: tell the host, and tell it again when that ends or this page unmounts.
  const paymentInProgress = (phase.name === "paying" && phase.submitted === true) || phase.name === "completing";
  const onPaymentInProgressRef = useRef(onPaymentInProgress);
  onPaymentInProgressRef.current = onPaymentInProgress;
  useEffect(() => {
    if (!paymentInProgress) return;
    onPaymentInProgressRef.current?.(true);
    return () => onPaymentInProgressRef.current?.(false);
  }, [paymentInProgress]);

  /** Set before any action button renders. */
  const runtime = () => runtimeRef.current!;

  // ── The flow ────────────────────────────────────────────────────────────────────────────

  /** `paymentMethod` is absent for a single-PSP merchant: the backend uses its only connector. */
  async function checkout(run: Run, paymentMethod?: PaymentMethod) {
    methodRef.current = paymentMethod;
    discardHeldRedirect();
    setPhase({ name: "starting" });
    const started = await runtime().backend.startCheckout(paymentMethod ? { paymentMethod } : {});
    if (!run.isCurrent()) return;
    setSummary(started);
    resumeRef.current = "approval";
    await approve(run);
  }

  async function approve(run: Run) {
    setPhase({ name: "approving" });
    const outcome = await runtime().runApproval({ container: containerRef.current!, signal: run.signal });
    if (!run.isCurrent()) return;
    recordBuyerApprovalEvent({ type: "OUTCOME", status: outcome.status });
    if (outcome.status !== "CONFIRMED") {
      // After a rejection, Try again starts a new checkout, with a new payment intent and a new
      // approval, because the buyer turned that payment down; the backend cancels the old intent.
      // An approval that only expired can be asked for again on the same intent.
      if (outcome.status === "REJECTED") resumeRef.current = "checkout";
      setPhase({ name: "approval-ended", outcome: outcome.status });
      return;
    }
    const approval = { paymentIntentId: outcome.paymentIntentId, paymentIntentVersion: outcome.paymentIntentVersion };
    resumeRef.current = approval;
    await pay(run, approval);
  }

  async function pay(run: Run, approval: ApprovalCorrelation) {
    const { backend, wrapper } = runtime();
    setPhase({ name: "preparing" });
    const initiated = await backend.initiatePayment(approval);
    if (!run.isCurrent()) return;
    setPhase({ name: "paying" });
    const mounted = await wrapper.mount({
      processor: initiated.processor,
      ...(initiated.paymentMethod ? { paymentMethod: initiated.paymentMethod } : {}),
      container: containerRef.current!,
      partnerIntentData: initiated.partnerIntentData,
      signal: run.signal,
      onEvent: (event) => {
        recordPaymentInteractionEvent(initiated.processor, event);
        if (!run.isCurrent()) return;
        if (event.type === "PROCESSOR_FLOW_RETURNED") {
          complete(run, initiated.returnState).catch((err) => run.isCurrent() && showError(err));
        } else if (event.type === "SUBMITTED" || event.type === "READY") {
          // Until the payment ends, a submitted form hides Change payment method and Start over:
          // the buyer may already have paid. READY after a submit means the PSP or wallet took no
          // payment.
          setPhase((current) => (current.name === "paying" ? { name: "paying", submitted: event.type === "SUBMITTED" } : current));
        } else if (event.type === "REDIRECT_PENDING") {
          // The provider will reload this tab on the return path; the payment completes then. If the
          // browser can't keep the return state, end the run now, before the provider is offered.
          if (!backend.holdForRedirect(initiated.returnState)) {
            // End the run first: the adapter checks the signal before it shows the button.
            run.end();
            setPhase({ name: "error", message: "REDIRECT_STATE_UNAVAILABLE" });
          }
        } else if (event.type === "BUYER_CANCELED") {
          if (initiated.processor === "PAYPAL") {
            // PayPal's SDK reports a closed window as a cancel even when the buyer approved but
            // the popup's approval message was lost. Ask the backend to authorize once. A real
            // cancel is expected to surface as a first-attempt ValidationException (402
            // PAYMENT_NOT_COMPLETED); any other outcome falls back to the status instead of
            // assuming a cancellation.
            reconcileCancel(run, initiated.returnState).catch((err) => run.isCurrent() && showError(err));
          } else {
            cancel(run);
          }
        } else if (event.type === "ERROR") {
          setPhase({ name: "error", message: event.error.code });
          run.end();
        }
      },
    });
    await run.adopt(mounted);
  }

  /** The browser flow returned. Authoritative status comes only from the backend. */
  async function complete(run: Run, returnState: string) {
    setPhase({ name: "completing" });
    const { backend } = runtime();
    const result = await backend.completePayment({ returnState }).catch(() => backend.getStatus());
    if (!run.isCurrent()) return;
    setPhase({ name: "status", status: result.status });
    // The provider surface has done its job; clear it so a finished payment cannot be resubmitted.
    run.end();
  }

  async function completeReturn(run: Run, ret: Exclude<RedirectReturn, { canceled: true }>, retry = false) {
    setPhase({ name: "completing" });
    const { backend } = runtime();
    setSummary(backend.heldRedirectSummary() ?? null);
    resumeRef.current = "checkout";
    if ("invalid" in ret) {
      discardHeldRedirect();
      throw new CheckoutRequestError(400, "CHECKOUT_SESSION_ID_INVALID");
    }
    let result: { status: string };
    let refused = false;
    try {
      result = await backend.completeRedirectedPayment(ret);
    } catch (err) {
      // No answer (a network failure): Try again sends the same return again.
      if (!(err instanceof CheckoutRequestError)) {
        resumeRef.current = "return";
        throw err;
      }
      // On Try again, the state may already be used: the first request may have completed, so read
      // the status.
      if (err.status === 400 && !(retry && err.code === "PROVIDER_REDIRECT_STATE_INVALID")) {
        discardHeldRedirect();
        throw err;
      }
      refused = err.code === "PAYMENT_NOT_COMPLETED";
      // An earlier request may still be authorizing, so Try again only reads the status until it's
      // final, AgentCore refused the payment, or the return can no longer be resumed.
      resumeRef.current = "return";
      result = await backend.getStatus();
      if (FINISHED_STATUSES.has(result.status) || !unfinishedHeldReturn()) {
        discardHeldRedirect();
        resumeRef.current = "checkout";
      }
    }
    if (!run.isCurrent()) return;
    const notCompleted = refused && !FINISHED_STATUSES.has(result.status);
    setPhase({ name: "status", status: result.status, ...(notCompleted ? { notCompleted: true as const } : {}) });
    run.end();
  }

  /** End the run so the provider surface cannot still complete a canceled checkout. */
  function cancel(run: Run) {
    setPhase({ name: "canceled" });
    run.end();
  }

  /**
   * A provider-reported cancel that may hide an approval: authorize once. A definite refusal
   * (402 PAYMENT_NOT_COMPLETED) means the buyer did not approve, so it ends as canceled. For any
   * other failure the result is unknown: read the authoritative status and show it, like
   * complete(). A failed status read is an error, never a cancellation.
   */
  async function reconcileCancel(run: Run, returnState: string) {
    setPhase({ name: "completing" });
    const { backend } = runtime();
    let result: PaymentStatus | undefined;
    try {
      result = await backend.completePayment({ returnState });
    } catch (err) {
      if (err instanceof CheckoutRequestError && err.status === 402 && err.code === "PAYMENT_NOT_COMPLETED") {
        if (!run.isCurrent()) return;
        cancel(run);
        return;
      }
      result = await backend.getStatus().catch(() => undefined);
    }
    if (!run.isCurrent()) return;
    if (!result) {
      setPhase({ name: "error", message: "PAYMENT_STATUS_UNKNOWN" });
    } else {
      setPhase({ name: "status", status: result.status });
    }
    run.end();
  }

  function showError(err: unknown) {
    if (isAbortError(err)) {
      recordBuyerApprovalEvent({ type: "ABORTED" });
      setPhase({ name: "canceled" });
    } else if (err instanceof ApprovalWidgetError) {
      recordBuyerApprovalEvent({ type: "ERROR", code: err.code });
      setPhase({ name: "error", message: err.code });
    } else if (err instanceof PaymentWrapperError || err instanceof CheckoutRequestError) {
      setPhase({ name: "error", message: err.code });
    } else {
      setPhase({ name: "error", message: "checkout failed" });
    }
  }

  // ── User actions ────────────────────────────────────────────────────────────────────────

  /** Use case 1 starts checkout from the cart; use case 2 asks for a payment method first. */
  function onContinueToCheckout() {
    if (promptForMethod) setPhase({ name: "choose-method" });
    else start((run) => checkout(run));
  }

  function onContinue() {
    const paymentMethod = selected;
    if (paymentMethod) start((run) => checkout(run, paymentMethod));
  }

  /**
   * Resume from the step that failed: start checkout again (same method), ask for a new approval,
   * or, after a confirmed approval, pay again with it.
   */
  function onTryAgain() {
    const resume = resumeRef.current;
    if (resume === "checkout") {
      // After an Amazon Pay cancel, the page has reloaded and forgotten the method: ask again.
      if (promptForMethod && !methodRef.current) setPhase({ name: "choose-method" });
      else start((run) => checkout(run, methodRef.current));
    } else if (resume === "approval") start(approve);
    else if (resume === "return") {
      if (redirectReturn && "partnerCallbackResult" in redirectReturn) {
        start((run) => completeReturn(run, redirectReturn, true));
      }
    }
    else start((run) => pay(run, resume));
  }

  /*
   * Start over creates a new PaymentIntent. If the backend's answer was lost while the provider was
   * still authorizing, the first payment can still complete, so the buyer could pay twice. The
   * sample, which runs against provider sandboxes, keeps Start over available so the buyer is never
   * stuck, except from the moment the buyer submits the provider's form until that payment ends. A
   * real app would hide it until the payment's status is final.
   */
  function onStartOver() {
    start(async (run) => {
      resumeRef.current = "checkout";
      // Abandon any payment still open at a provider: its return can no longer complete here.
      discardHeldRedirect();
      setSummary(null);
      let prompt = promptForMethod;
      if (!cart || !methodsLoaded) {
        // The cart or the payment methods didn't load (for example on a return): load them now.
        try {
          const { backend } = runtime();
          const [loadedCart, options] = await Promise.all([backend.getCart(), backend.listPaymentMethods()]);
          if (!run.isCurrent()) return;
          setCart(loadedCart);
          setMethods(options.paymentMethods);
          setPromptForMethod(options.promptForMethod);
          prompt = options.promptForMethod;
          const preferred = preferredRef.current;
          setSelected(preferred && options.paymentMethods.includes(preferred) ? preferred : (options.paymentMethods[0] ?? null));
          setMethodsLoaded(true);
          if (!options.paymentMethods.length) {
            setPhase({ name: "unavailable", reason: "NO_METHODS" });
            return;
          }
        } catch {
          if (run.isCurrent()) setPhase({ name: "unavailable" });
          return;
        }
      }
      setPhase(embedded && prompt ? { name: "choose-method" } : { name: "cart" });
    });
  }

  /**
   * Use case 2: pick another method. AgentCore fixes the PSP or wallet when it creates the intent,
   * so this ends the current run (unmounting the widget or the PSP's or wallet's form) and the next
   * checkout creates a new intent and asks for a new approval. The backend cancels the old intent
   * if it can.
   */
  function onChangeMethod() {
    start(async () => {
      resumeRef.current = "checkout";
      // A redirect payment left open at the old provider can no longer complete here.
      discardHeldRedirect();
      setSummary(null);
      setPhase({ name: "choose-method" });
    });
  }

  const finished = phase.name === "status" && FINISHED_STATUSES.has(phase.status);
  const ended =
    phase.name === "approval-ended" ||
    phase.name === "canceled" ||
    phase.name === "error" ||
    (phase.name === "status" && !finished);
  // A new checkout waits for the payment methods; resuming a return doesn't need them. Start over
  // is always offered, and loads the cart if it's missing.
  const canRetry = ended && (methodsLoaded || resumeRef.current !== "checkout");
  // Once the buyer submitted the provider's form, the payment may complete there, so the page
  // offers neither a new method nor Start over until it ends: either would replace that payment.
  const submitted = phase.name === "paying" && phase.submitted === true;
  const canChangeMethod =
    promptForMethod && methods.length > 1 && summary !== null && !finished && phase.name !== "completing" && !submitted;
  const canStartOver = ended || phase.name === "status" || (phase.name === "paying" && !submitted);

  const Shell = embedded ? "section" : "main";
  return (
    <Shell
      aria-label={embedded ? "Checkout" : undefined}
      style={embedded ? { fontFamily: "inherit" } : { maxWidth: 480, margin: "2rem auto", fontFamily: "system-ui, sans-serif" }}
    >
      {!embedded && <h1>Agent checkout</h1>}
      {summary && (
        <p>
          {summary.merchant.name} — {summary.amount} {summary.currency}
        </p>
      )}

      {phase.name === "cart" && cart && embedded && (
        <p>
          <button type="button" onClick={onContinueToCheckout}>
            Continue to checkout ({cart.totalAmount.value} {cart.totalAmount.currency})
          </button>
        </p>
      )}

      {phase.name === "cart" && cart && !embedded && (
        <section aria-label="Cart">
          <h2>Your cart</h2>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <tbody>
              {cart.lineItems.map((line) => (
                <tr key={line.sku} style={{ borderBottom: "1px solid #ddd" }}>
                  <td style={{ padding: "0.5rem 0" }}>
                    {line.name}
                    {line.quantity > 1 && (
                      <>
                        {` × ${line.quantity}`}
                        <div style={{ fontSize: "0.85em", color: "#555" }}>
                          {line.amount.value} {line.amount.currency} each
                        </div>
                      </>
                    )}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    {/* A line item's amount is the unit price; show the line total. */}
                    {formatCents(lineTotalCents(line))} {line.amount.currency}
                  </td>
                </tr>
              ))}
              <tr>
                <th style={{ textAlign: "left", padding: "0.5rem 0" }}>Total</th>
                <th style={{ textAlign: "right" }}>
                  {cart.totalAmount.value} {cart.totalAmount.currency}
                </th>
              </tr>
            </tbody>
          </table>
          <button type="button" onClick={onContinueToCheckout} style={{ marginTop: "0.75rem" }}>
            Continue to checkout
          </button>
        </section>
      )}

      {phase.name === "choose-method" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onContinue();
          }}
        >
          <fieldset>
            <legend>How would you like to pay?</legend>
            {methods.map((method) => (
              <label key={method} style={{ display: "block", padding: "0.25rem 0" }}>
                <input
                  type="radio"
                  name="payment-method"
                  value={method}
                  checked={selected === method}
                  onChange={() => setSelected(method)}
                />{" "}
                {METHOD_LABELS[method]}
              </label>
            ))}
          </fieldset>
          <p style={{ marginTop: "0.75rem" }}>
            <button type="submit" disabled={!selected}>
              Continue
            </button>{" "}
            {!embedded && (
              <button type="button" onClick={() => setPhase({ name: "cart" })}>
                Back to cart
              </button>
            )}
          </p>
        </form>
      )}

      <p role="status">{statusText(phase)}</p>

      {phase.name === "unavailable" && phase.reason === "RETURN_NOT_COMPLETED" && (
        <p>
          <button type="button" onClick={() => window.location.reload()}>
            Reload
          </button>
        </p>
      )}
      {(canChangeMethod || canStartOver) && (
        <p>
          {canRetry && (
            <button type="button" onClick={onTryAgain}>
              Try again
            </button>
          )}{" "}
          {canChangeMethod && (
            <>
              <button type="button" onClick={onChangeMethod}>
                Change payment method
              </button>{" "}
            </>
          )}
          {canStartOver && (
            <button type="button" onClick={onStartOver}>
              Start over
            </button>
          )}
        </p>
      )}

      {/* The approval widget and then the payment experience mount here. It stays mounted:
          removing it aborts an approval in progress. Minimum 320×320 CSS pixels. */}
      <div
        ref={containerRef}
        aria-label="Payment area"
        style={{ minWidth: 320, minHeight: 320, marginTop: "1rem" }}
      />
    </Shell>
  );
}
