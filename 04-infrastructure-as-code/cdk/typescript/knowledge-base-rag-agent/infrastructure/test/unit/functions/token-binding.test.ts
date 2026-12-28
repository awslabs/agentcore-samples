/**
 * accessTokenMismatch Tests
 *
 * The chat Lambda forwards X-AgentCore-Token to AgentCore Runtime. It must
 * belong to the user and app client the API Gateway authorizer verified.
 */

import { accessTokenMismatch } from '../../../src/functions/chat/token-binding';

const part = (o: unknown) => Buffer.from(JSON.stringify(o)).toString('base64url');
const jwt = (claims: Record<string, unknown>) => `${part({ alg: 'RS256' })}.${part(claims)}.sig`;

const caller = { sub: 'user-a', aud: 'client-1' };
const good = { sub: 'user-a', client_id: 'client-1', token_use: 'access' };

describe('accessTokenMismatch', () => {
  it('accepts the access token of the verified user and client', () => {
    expect(accessTokenMismatch(jwt(good), caller)).toBeUndefined();
  });

  it.each([
    ['another user', { ...good, sub: 'user-b' }],
    ['another app client', { ...good, client_id: 'client-2' }],
    ['an ID token', { ...good, token_use: 'id' }],
    ['no sub', { client_id: 'client-1', token_use: 'access' }],
  ])('refuses a token for %s', (_label, claims) => {
    expect(accessTokenMismatch(jwt(claims), caller)).toBeDefined();
  });

  it.each([
    ['not a JWT', 'abc'],
    ['unreadable claims', 'a.!!!.c'],
    ['non-object claims', `a.${Buffer.from('1').toString('base64url')}.c`],
  ])('refuses %s', (_label, token) => {
    expect(accessTokenMismatch(token, caller)).toBeDefined();
  });

  it.each([
    ['no sub', { aud: 'client-1' }],
    ['no aud', { sub: 'user-a' }],
  ])('refuses when the verified caller has %s', (_label, c) => {
    expect(accessTokenMismatch(jwt(good), c)).toBeDefined();
  });
});
