/**
 * The framework-neutral thin wrapper contract.
 *
 * This file is the single source of truth for how the checkout page talks to any payment
 * processor. It has no React, no Node, and no provider imports, so a developer can read the
 * whole contract in one place and each provider adapter stays replaceable.
 *
 * Two rules shape everything here:
 *
 * 1. The browser never decides that a payment succeeded. An adapter reports only that a
 *    provider interaction returned control (`PROCESSOR_FLOW_RETURNED`). The merchant backend
 *    gets authoritative status from AgentCore `AuthorizePaymentIntent` (or `GetPaymentIntent`).
 * 2. The core owns only honest common behavior: adapter selection, method checks, lifecycle
 *    events, abort handling, and disposal. Everything provider-specific lives in an adapter.
 */

/** Payment methods the merchant offers. Buyer Approval V1 does not model the method; the merchant does. */
export type PaymentMethod = "CARD" | "PAYPAL" | "AMAZON_PAY";

/** Connector types. The merchant backend maps an AgentCore `paymentConnectorId` to one of these. */
export type Processor = "STRIPE" | "PAYPAL" | "AMAZON_PAY";

/**
 * A provider failure reduced to a stable, provider-neutral shape.
 *
 * Adapters MUST map raw provider errors into this before emitting them, so merchant
 * telemetry never receives a raw provider error, a stack trace, or buyer data.
 */
export type SanitizedProviderError = {
  code: "SDK_LOAD_FAILED" | "MOUNT_FAILED" | "PROVIDER_ERROR" | "ABORTED";
  /** Short message safe to log. Never a raw provider payload. */
  message: string;
};

/**
 * The only events an adapter may surface to the page. There is deliberately no
 * `PAYMENT_SUCCEEDED`: success is a backend fact, not a browser event.
 */
export type PaymentInteractionEvent =
  | { type: "LOADING" }
  | { type: "READY" }
  | { type: "BUYER_CANCELED" }
  /**
   * The buyer submitted the provider's form (Stripe's Pay, the PayPal button). The payment may
   * now complete at the provider, so the page stops offering a new checkout until it ends.
   */
  | { type: "SUBMITTED" }
  | { type: "PROCESSOR_FLOW_RETURNED" }
  /** The provider will reload this tab (Amazon Pay). Handle it synchronously, inside the emit. */
  | { type: "REDIRECT_PENDING" }
  | { type: "ERROR"; error: SanitizedProviderError };

/** A mounted provider experience. Disposal is idempotent (see the wrapper). */
export interface MountedPaymentExperience {
  dispose(): Promise<void>;
}

/** What the wrapper hands an adapter when it mounts. */
export type AdapterMountInput<TBootstrap> = {
  container: HTMLElement;
  /**
   * The method the buyer picked (several PSPs, use case 2). Absent for a single-PSP merchant
   * (use case 1): the provider then offers every method it has enabled.
   */
  paymentMethod?: PaymentMethod;
  /** The value this adapter's own `validateBootstrap` returned. */
  bootstrap: TBootstrap;
  /** Always present. Fires when the caller aborts or the wrapper tears down. */
  signal: AbortSignal;
  emit: (event: PaymentInteractionEvent) => void;
};

/**
 * One payment processor's browser integration.
 *
 * `TProcessor` is a plain `string` so production adapters use the real `Processor` set while
 * tests can use their own processor values.
 *
 * `mount` and `validateBootstrap` are declared as methods so a concrete adapter typed to its
 * own bootstrap (for example `PaymentAdapter<"STRIPE", StripeBootstrap>`) registers cleanly
 * against the wrapper's `PaymentAdapter<TProcessor, unknown>` store.
 */
export interface PaymentAdapter<TProcessor extends string = Processor, TBootstrap = unknown> {
  readonly processor: TProcessor;
  readonly supportedPaymentMethods: readonly PaymentMethod[];
  /** Validate the provider bootstrap, reject secret fields, return a typed value. */
  validateBootstrap(partnerIntentData: unknown, paymentMethod?: PaymentMethod): TBootstrap;
  mount(input: AdapterMountInput<TBootstrap>): Promise<MountedPaymentExperience>;
}

/** What the page passes the wrapper to mount the route the merchant backend returned. */
export type WrapperMountInput<TProcessor extends string = Processor> = {
  processor: TProcessor;
  /** Absent for a single-PSP merchant; see `AdapterMountInput.paymentMethod`. */
  paymentMethod?: PaymentMethod;
  container: HTMLElement;
  /** Opaque provider bootstrap from `InitiatePaymentIntent`. Validated by the adapter. */
  partnerIntentData: unknown;
  onEvent: (event: PaymentInteractionEvent) => void;
  signal?: AbortSignal;
};

/**
 * The wrapper the sample constructs once and registers adapters on.
 *
 * The sample uses the default `Processor` set.
 */
export interface PaymentWrapper<TProcessor extends string = Processor> {
  register(adapter: PaymentAdapter<TProcessor>): void;
  mount(input: WrapperMountInput<TProcessor>): Promise<MountedPaymentExperience>;
}
