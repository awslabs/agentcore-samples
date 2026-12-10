/**
 * The merchant-site registry. It answers exactly one question: does this request's `Origin`
 * header exactly match a configured merchant site?
 *
 * The comparison is a full-string `===`. It never accepts a prefix, a suffix, a subdomain, or
 * an origin supplied in a request body. A request whose `Origin` is not configured is treated
 * as unknown and rejected by the caller.
 */
import type { AppConfig, MerchantSite } from "../config/index.js";

export function findMerchantByExactOrigin(
  config: AppConfig,
  origin: string | undefined,
): MerchantSite | undefined {
  if (!origin) return undefined;
  return config.merchants.find((site) => site.origin === origin);
}

export function findMerchantById(config: AppConfig, id: string): MerchantSite | undefined {
  return config.merchants.find((site) => site.id === id);
}
