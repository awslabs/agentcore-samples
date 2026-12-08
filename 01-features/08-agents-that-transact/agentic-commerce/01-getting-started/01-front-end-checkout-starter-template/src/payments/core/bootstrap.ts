/**
 * Small validation helpers every production adapter uses on its `partnerIntentData`.
 *
 * Browser bootstrap is `unknown` on arrival. An adapter states exactly which browser-safe
 * fields it accepts and rejects anything else. This allowlist is deliberately stricter than a
 * secret-name denylist: provider naming is inconsistent (Stripe's `clientSecret` and PayPal's
 * `clientToken` are browser-safe, while `secretKey` is not), so "reject everything I did not
 * ask for" is the reliable way to keep a server secret out of the browser.
 */

/** Narrow `unknown` to a plain object, or throw. */
export function asRecord(value: unknown, label = "bootstrap"): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be a JSON object`);
  }
  return value as Record<string, unknown>;
}

/**
 * Reject any field the adapter did not explicitly allow. This is the secret-field guard: a
 * server key mistakenly placed in bootstrap is not in the allowlist and fails here.
 */
export function rejectUnexpectedFields(
  data: Record<string, unknown>,
  allowed: readonly string[],
  label = "bootstrap",
): void {
  for (const key of Object.keys(data)) {
    if (!allowed.includes(key)) {
      throw new Error(
        `${label} carries unexpected field "${key}"; browser bootstrap must not include server secrets or unknown fields`,
      );
    }
  }
}

export function requireString(
  data: Record<string, unknown>,
  key: string,
  label = "bootstrap",
): string {
  const value = data[key];
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${label}.${key} must be a non-empty string`);
  }
  return value;
}

export function optionalString(
  data: Record<string, unknown>,
  key: string,
  label = "bootstrap",
): string | undefined {
  const value = data[key];
  if (value === undefined) return undefined;
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${label}.${key} must be a non-empty string when present`);
  }
  return value;
}
