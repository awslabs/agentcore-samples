// Kept separate from index.ts so it has no AWS SDK imports and unit tests can load it.

/**
 * Check that the access token forwarded to AgentCore belongs to the caller
 * the API Gateway authorizer verified.
 *
 * The authorizer verifies the ID token in the Authorization header. The access
 * token travels in X-AgentCore-Token and AgentCore Runtime verifies its
 * signature, but without this check a caller could send their own ID token
 * with someone else's access token. Its claims are read here unverified; a
 * forged token that passes this check still fails AgentCore's verification.
 *
 * Returns the reason the token is refused, or undefined when it matches.
 */
export function accessTokenMismatch(
  accessToken: string,
  caller: { sub?: unknown; aud?: unknown }
): string | undefined {
  const parts = accessToken.split('.');
  if (parts.length !== 3) return 'not a JWT';

  let claims: Record<string, unknown>;
  try {
    claims = JSON.parse(Buffer.from(parts[1], 'base64url').toString('utf-8'));
  } catch {
    return 'claims are not readable';
  }
  if (!claims || typeof claims !== 'object') return 'claims are not an object';

  if (claims.token_use !== 'access') return 'not an access token';
  if (typeof caller.sub !== 'string' || !caller.sub || claims.sub !== caller.sub) {
    return 'issued to a different user';
  }
  // An ID token's aud and an access token's client_id are both the app client ID
  if (typeof caller.aud !== 'string' || !caller.aud || claims.client_id !== caller.aud) {
    return 'issued to a different app client';
  }
  return undefined;
}
