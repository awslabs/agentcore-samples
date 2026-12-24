/**
 * The chat Lambda's handler, called the way API Gateway calls it. Only the
 * paths that stop before any AWS call are exercised here; the deployed stack
 * covers the rest.
 */
import type { APIGatewayProxyEvent } from 'aws-lambda';
import { handler } from '../../../src/functions/chat/index';

function event(over: Partial<APIGatewayProxyEvent> = {}): APIGatewayProxyEvent {
  return {
    resource: '/api/chat/invoke',
    path: '/api/chat/invoke',
    httpMethod: 'POST',
    headers: {},
    body: JSON.stringify({ message: 'hello' }),
    requestContext: {
      requestId: 'req-1',
      authorizer: { claims: { sub: 'user-1', aud: 'client-1' } },
    },
    ...over,
  } as unknown as APIGatewayProxyEvent;
}

describe('chat handler routing', () => {
  beforeEach(() => {
    process.env.ALLOWED_ORIGINS = 'https://app.example.com';
  });

  it.each([
    ['GET', '/api/chat/history'],
    ['GET', '/api/agent/status'],
    ['GET', '/api/chat/invoke'],
  ])('answers %s %s with 404 instead of falling through to chat', async (httpMethod, resource) => {
    const r = await handler(event({ httpMethod, resource, body: null }));
    expect(r.statusCode).toBe(404);
  });

  it('refuses a chat request without the access token, before calling anything', async () => {
    const r = await handler(event());
    expect(r.statusCode).toBe(403);
  });

  it('sends CORS headers only for a configured origin', async () => {
    const allowed = await handler(event({ headers: { Origin: 'https://app.example.com' } }));
    expect(allowed.headers?.['Access-Control-Allow-Origin']).toBe('https://app.example.com');
    const other = await handler(event({ headers: { Origin: 'https://evil.example' } }));
    expect(other.headers?.['Access-Control-Allow-Origin']).toBeUndefined();
  });
});
