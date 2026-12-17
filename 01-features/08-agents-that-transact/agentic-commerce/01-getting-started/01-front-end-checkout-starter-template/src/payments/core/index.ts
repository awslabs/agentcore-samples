/**
 * Public surface of the framework-neutral payment wrapper.
 *
 * The sample and every adapter import the contract from here. Nothing provider-specific and
 * nothing React or Node lives in this directory.
 */
export type {
  AdapterMountInput,
  MountedPaymentExperience,
  PaymentAdapter,
  PaymentInteractionEvent,
  PaymentMethod,
  PaymentWrapper,
  Processor,
  SanitizedProviderError,
  WrapperMountInput,
} from "./types.js";
export { createPaymentWrapper } from "./registry.js";
export { PaymentWrapperError } from "./errors.js";
export type { PaymentWrapperErrorCode } from "./errors.js";
export { createSafeEmitter, sanitizeEvent } from "./events.js";
export { loadExternalScript } from "./script-loader.js";
export { asRecord, optionalString, rejectUnexpectedFields, requireString } from "./bootstrap.js";
