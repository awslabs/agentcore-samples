import { createSafeEmitter } from "./events.js";
import { PaymentWrapperError } from "./errors.js";
import type {
  MountedPaymentExperience,
  PaymentAdapter,
  PaymentWrapper,
  Processor,
} from "./types.js";

/**
 * Wrap a mounted experience so `dispose()` runs its cleanup at most once. A repeat call, or a
 * concurrent call, returns the same in-flight promise instead of disposing twice.
 */
function disposeOnce(mounted: MountedPaymentExperience): MountedPaymentExperience {
  let running: Promise<void> | undefined;
  return {
    dispose() {
      return (running ??= mounted.dispose());
    },
  };
}

/**
 * Build a payment wrapper. The sample constructs one, registers the adapters it wants in a
 * short explicit list, and hands it the processor and method the merchant backend returned
 * from `InitiatePaymentIntent`.
 *
 * `TProcessor` defaults to the real `Processor` set; tests may use their own values.
 *
 * The wrapper contains no provider names or provider branches. It only:
 *   - keeps one adapter per processor,
 *   - checks the requested processor and method against what an adapter declares,
 *   - checks the container,
 *   - honors an abort before it loads a provider script, and
 *   - guarantees sanitized events and idempotent disposal.
 */
export function createPaymentWrapper<
  TProcessor extends string = Processor,
>(): PaymentWrapper<TProcessor> {
  const adapters = new Map<string, PaymentAdapter<TProcessor>>();

  return {
    register(adapter) {
      if (adapters.has(adapter.processor)) {
        throw new PaymentWrapperError(
          "DUPLICATE_ADAPTER",
          `An adapter is already registered for processor ${adapter.processor}`,
        );
      }
      adapters.set(adapter.processor, adapter);
    },

    async mount(input) {
      const adapter = adapters.get(input.processor);
      if (!adapter) {
        throw new PaymentWrapperError(
          "UNKNOWN_PROCESSOR",
          `No adapter registered for processor ${input.processor}`,
        );
      }

      // A single-PSP merchant names no method; the provider then offers all it has enabled.
      if (input.paymentMethod !== undefined && !adapter.supportedPaymentMethods.includes(input.paymentMethod)) {
        throw new PaymentWrapperError(
          "UNSUPPORTED_METHOD",
          `Adapter ${input.processor} does not support method ${input.paymentMethod}`,
        );
      }

      if (!(input.container instanceof HTMLElement) || !input.container.isConnected) {
        throw new PaymentWrapperError(
          "INVALID_CONTAINER",
          "container must be an HTMLElement connected to the document",
        );
      }

      // An abort that has already fired must prevent any provider script from loading.
      if (input.signal?.aborted) {
        throw new PaymentWrapperError("ABORTED", "aborted before mount");
      }

      // The adapter validates its own bootstrap and rejects unexpected (possibly secret) fields.
      // A failure is a bootstrap contract violation: the page shows INVALID_BOOTSTRAP, and the
      // reason stays in the console for the developer.
      let bootstrap: ReturnType<typeof adapter.validateBootstrap>;
      try {
        bootstrap = adapter.validateBootstrap(input.partnerIntentData, input.paymentMethod);
      } catch (err) {
        console.error(`${input.processor} bootstrap rejected: ${(err as Error).message}`);
        throw new PaymentWrapperError("INVALID_BOOTSTRAP", "partnerIntentData failed validation");
      }

      const emit = createSafeEmitter(input.onEvent);
      emit({ type: "LOADING" });

      // Adapters always receive a real signal. If the caller did not pass one, this signal
      // simply never fires, which keeps adapter code free of null checks.
      const signal = input.signal ?? new AbortController().signal;

      const mounted = await adapter.mount({
        container: input.container,
        ...(input.paymentMethod ? { paymentMethod: input.paymentMethod } : {}),
        bootstrap,
        signal,
        emit,
      });

      return disposeOnce(mounted);
    },
  };
}
