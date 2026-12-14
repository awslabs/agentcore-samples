/**
 * Wrapper-level failures. These are programming or routing errors the wrapper itself
 * detects before or around an adapter. Provider failures use `SanitizedProviderError`
 * on the event stream instead.
 */
export type PaymentWrapperErrorCode =
  /** A second adapter was registered for a processor that already has one. */
  | "DUPLICATE_ADAPTER"
  /** No adapter is registered for the requested processor. */
  | "UNKNOWN_PROCESSOR"
  /** The adapter does not declare support for the requested method. */
  | "UNSUPPORTED_METHOD"
  /** The container was missing or not connected to the document. */
  | "INVALID_CONTAINER"
  /** The caller's `AbortSignal` had already fired before mount. */
  | "ABORTED"
  /** The backend's `partnerIntentData` failed the adapter's validation (see `core/bootstrap.ts`). */
  | "INVALID_BOOTSTRAP";

export class PaymentWrapperError extends Error {
  readonly code: PaymentWrapperErrorCode;

  constructor(code: PaymentWrapperErrorCode, message?: string) {
    super(message ?? code);
    this.name = "PaymentWrapperError";
    this.code = code;
  }
}
