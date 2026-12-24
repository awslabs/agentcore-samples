/**
 * CORS response headers for the chat API.
 *
 * The web console and the API share one CloudFront origin, so the browser
 * needs no CORS at all by default. Cross-origin callers (a local dev server,
 * say) are allowed only when their exact origins are configured
 * (CORS_ORIGINS at deploy time, passed in as ALLOWED_ORIGINS). The API uses
 * bearer tokens in headers, not cookies, so credentials are never allowed.
 */
import { getHeader } from './headers';

export function allowedOrigins(value: string | undefined): string[] {
  return (value || '')
    .split(',')
    .map(o => o.trim())
    .filter(o => o.length > 0);
}

export function corsHeaders(
  requestHeaders: Record<string, string | undefined> | null | undefined,
  allowed: string[]
): Record<string, string> {
  const origin = getHeader(requestHeaders, 'Origin');
  if (!origin || !allowed.includes(origin)) {
    return {};
  }
  return { 'Access-Control-Allow-Origin': origin, Vary: 'Origin' };
}
