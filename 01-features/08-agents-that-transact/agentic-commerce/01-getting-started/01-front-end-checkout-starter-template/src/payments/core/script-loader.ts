/**
 * Load an external provider `<script>` once, no matter how many times it is requested.
 *
 * This is honest common behavior shared by adapters whose providers ship a global script tag
 * rather than an npm module (Amazon Pay here). Adapters that load through their own npm
 * loader (Stripe's `loadStripe`, PayPal's `loadScript`) do not use this.
 *
 * The loader is keyed by URL: concurrent calls for the same URL share one load, and a URL
 * already present in the document resolves immediately.
 */
const inFlight = new Map<string, Promise<void>>();

export function loadExternalScript(src: string): Promise<void> {
  if (typeof document === "undefined") {
    return Promise.reject(new Error("loadExternalScript requires a browser document"));
  }

  const existing = inFlight.get(src);
  if (existing) {
    return existing;
  }

  const alreadyOnPage = document.querySelector<HTMLScriptElement>(
    `script[data-external-script="${CSS.escape(src)}"]`,
  );
  if (alreadyOnPage?.dataset.loaded === "true") {
    return Promise.resolve();
  }

  const load = new Promise<void>((resolve, reject) => {
    const script = alreadyOnPage ?? document.createElement("script");
    script.src = src;
    script.async = true;
    script.dataset.externalScript = src;
    script.addEventListener(
      "load",
      () => {
        script.dataset.loaded = "true";
        resolve();
      },
      { once: true },
    );
    script.addEventListener(
      "error",
      () => {
        // Let a later attempt retry from scratch.
        inFlight.delete(src);
        script.remove();
        reject(new Error(`Failed to load script: ${src}`));
      },
      { once: true },
    );
    if (!alreadyOnPage) {
      document.head.appendChild(script);
    }
  });

  inFlight.set(src, load);
  return load;
}

/** Test-only reset so a suite does not leak the in-flight cache between cases. */
export function resetScriptLoaderForTests(): void {
  inFlight.clear();
}
