/**
 * The chat Lambda's handler, called the way API Gateway calls it. DynamoDB
 * and the AgentCore Runtime call are stand-ins; the deployed stack covers the
 * real ones.
 */
import type { APIGatewayProxyEvent } from 'aws-lambda';
import * as path from 'path';
import { handler } from '../../../src/functions/chat/index';

// No test may reach AWS: fake credentials and no instance metadata, so a call
// that misses its stand-in fails here instead of using the host's role
process.env.AWS_ACCESS_KEY_ID = 'AKIDEXAMPLE';
process.env.AWS_SECRET_ACCESS_KEY = 'fake';
process.env.AWS_EC2_METADATA_DISABLED = 'true';

// The chat function bundles its own copy of the SDK (src/functions/chat/node_modules);
// stub that copy, the one the handler calls
const chatDir = path.join(__dirname, '../../../src/functions/chat');
const { DynamoDBClient } = jest.requireActual(
  require.resolve('@aws-sdk/client-dynamodb', { paths: [chatDir] })
);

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

describe('chat handler storage', () => {
  const accessToken = (claims: object) =>
    ['h', Buffer.from(JSON.stringify(claims)).toString('base64url'), 's'].join('.');

  afterEach(() => jest.restoreAllMocks());

  it('records who owns the session, and nothing that was said', async () => {
    process.env.AWS_REGION = 'us-west-2';
    process.env.SESSIONS_TABLE = 'AgentCore-Sessions';
    process.env.AGENTCORE_RUNTIME_ARN =
      'arn:aws:bedrock-agentcore:us-west-2:111111111111:runtime/r';
    const sent: any[] = [];
    jest.spyOn(DynamoDBClient.prototype, 'send').mockImplementation(async (command: any) => {
      sent.push(command);
      return {};
    });
    jest.spyOn(global, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ response: 'the private answer' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    );

    const r = await handler(
      event({
        headers: {
          'X-AgentCore-Token': accessToken({
            token_use: 'access',
            sub: 'user-1',
            client_id: 'client-1',
          }),
        },
        body: JSON.stringify({ message: 'the private question' }),
      })
    );

    expect(r.statusCode).toBe(200);
    const puts = sent.filter(c => c.constructor.name === 'PutItemCommand');
    expect(puts).toHaveLength(1);
    expect(Object.keys(puts[0].input.Item).sort()).toEqual(['sessionId', 'timestamp', 'userId']);
    expect(puts[0].input.Item.userId).toEqual({ S: 'user-1' });
    expect(JSON.stringify(puts[0].input)).not.toContain('private');
  });
});
