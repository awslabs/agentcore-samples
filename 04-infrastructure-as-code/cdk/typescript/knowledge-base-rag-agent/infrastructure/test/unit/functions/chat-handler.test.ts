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

// Stub the copy of the SDK the handler resolves from its own folder (the
// sample's root node_modules after npm ci)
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
    const fetchSpy = jest.spyOn(global, 'fetch');
    const r = await handler(event());
    expect(r.statusCode).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });

  it('sends CORS headers only for a configured origin', async () => {
    const allowed = await handler(event({ headers: { Origin: 'https://app.example.com' } }));
    expect(allowed.headers?.['Access-Control-Allow-Origin']).toBe('https://app.example.com');
    const other = await handler(event({ headers: { Origin: 'https://evil.example' } }));
    expect(other.headers?.['Access-Control-Allow-Origin']).toBeUndefined();
  });
});

// Stand-ins for DynamoDB and the AgentCore Runtime call. `items` is what the
// session-ownership query finds; `agent` is the runtime's JSON reply.
function stubs(opts: { items?: object[]; agent?: object } = {}) {
  process.env.AWS_REGION = 'us-west-2';
  process.env.SESSIONS_TABLE = 'AgentCore-Sessions';
  process.env.AGENTCORE_RUNTIME_ARN = 'arn:aws:bedrock-agentcore:us-west-2:111111111111:runtime/r';
  const sent: any[] = [];
  jest.spyOn(DynamoDBClient.prototype, 'send').mockImplementation(async (command: any) => {
    sent.push(command);
    return command.constructor.name === 'QueryCommand' ? { Items: opts.items ?? [] } : {};
  });
  const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation(
    async () =>
      new Response(JSON.stringify(opts.agent ?? { response: 'the answer', status: 'success' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
  );
  const puts = () => sent.filter(c => c.constructor.name === 'PutItemCommand');
  return { sent, fetchSpy, puts };
}

const token = (claims: object) =>
  ['h', Buffer.from(JSON.stringify(claims)).toString('base64url'), 's'].join('.');
const userToken = token({ token_use: 'access', sub: 'user-1', client_id: 'client-1' });
const chatEvent = (body: object | string, accessToken = userToken) =>
  event({
    headers: { 'X-AgentCore-Token': accessToken },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  });

describe('chat handler security', () => {
  afterEach(() => jest.restoreAllMocks());

  it("forwards the user's own access token, in a new session that starts with their ID", async () => {
    const { fetchSpy } = stubs();
    const r = await handler(chatEvent({ message: 'hello' }));
    expect(r.statusCode).toBe(200);
    const [, init] = fetchSpy.mock.calls[0];
    const headers = (init as RequestInit).headers as Record<string, string>;
    expect(headers.Authorization).toBe(`Bearer ${userToken}`);
    const sessionId = headers['X-Amzn-Bedrock-AgentCore-Runtime-Session-Id'];
    expect(sessionId.startsWith('user-1-')).toBe(true);
    expect(JSON.parse(r.body).sessionId).toBe(sessionId);
  });

  it.each([
    ['another user', { token_use: 'access', sub: 'user-2', client_id: 'client-1' }],
    ['another app client', { token_use: 'access', sub: 'user-1', client_id: 'client-2' }],
    ['an ID token', { token_use: 'id', sub: 'user-1', client_id: 'client-1' }],
  ])('refuses an access token of %s, before calling the agent', async (_, claims) => {
    const { fetchSpy, puts } = stubs();
    const r = await handler(chatEvent({ message: 'hello' }, token(claims)));
    expect(r.statusCode).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(puts()).toHaveLength(0);
  });

  it("refuses a session the user doesn't own, before calling the agent", async () => {
    const { fetchSpy } = stubs({ items: [] });
    const r = await handler(chatEvent({ message: 'hello', sessionId: `user-2-${'x'.repeat(40)}` }));
    expect(r.statusCode).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it.each([
    ['a numeric sessionId', { message: 'hello', sessionId: 12345 }],
    ['a null sessionId', { message: 'hello', sessionId: null }],
    ['an empty sessionId', { message: 'hello', sessionId: '' }],
    ['a sessionId under 33 characters', { message: 'hello', sessionId: 'x'.repeat(32) }],
    ['a sessionId over 256 characters', { message: 'hello', sessionId: 'x'.repeat(257) }],
    ['an extra field', { message: 'hello', extra: 1 }],
    ['an array', [{ message: 'hello' }]],
    ['a JSON null', 'null'],
  ])('refuses %s with 400, before looking up the session or calling the agent', async (_, body) => {
    const { sent, fetchSpy } = stubs();
    const r = await handler(chatEvent(body as object | string));
    expect(r.statusCode).toBe(400);
    expect(sent).toHaveLength(0);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('accepts a sessionId of 33 and of 256 characters (control)', async () => {
    for (const sessionId of [`user-1-${'x'.repeat(26)}`, `user-1-${'x'.repeat(249)}`]) {
      stubs({ items: [{ sessionId: { S: sessionId }, userId: { S: 'user-1' } }] });
      const r = await handler(chatEvent({ message: 'hello', sessionId }));
      expect(r.statusCode).toBe(200);
      jest.restoreAllMocks();
    }
  });

  it('answers an agent refusal or failure with 502, and records no session', async () => {
    const { puts } = stubs({ agent: { response: 'Not authorized.', status: 'error' } });
    const r = await handler(chatEvent({ message: 'hello' }));
    expect(r.statusCode).toBe(502);
    expect(puts()).toHaveLength(0);
  });

  it("logs no message from another component's error, which could quote the chat", async () => {
    stubs();
    jest.spyOn(DynamoDBClient.prototype, 'send').mockImplementation(async (command: any) => {
      if (command.constructor.name === 'PutItemCommand') throw new Error('rejected item PRIV9Y');
      return {};
    });
    const written: string[] = [];
    // The logger writes errors to stderr and the rest to stdout
    for (const stream of [process.stdout, process.stderr]) {
      jest.spyOn(stream, 'write').mockImplementation((chunk: any) => {
        written.push(String(chunk));
        return true;
      });
    }
    for (const level of ['log', 'info', 'warn', 'error', 'debug'] as const) {
      jest.spyOn(console, level).mockImplementation((...a: unknown[]) => {
        written.push(a.map(String).join(' '));
      });
    }
    const r = await handler(chatEvent({ message: 'hello' }));
    expect(r.statusCode).toBe(500);
    // Positive control: the error was logged, just not its message
    expect(written.join('\n')).toContain('Error processing chat request');
    expect(written.join('\n')).not.toContain('PRIV9Y');
  });

  it('answers a runtime HTTP error with 502, and records no session', async () => {
    const { puts } = stubs();
    jest.spyOn(global, 'fetch').mockResolvedValue(new Response('busy', { status: 503 }));
    const r = await handler(chatEvent({ message: 'hello' }));
    expect(r.statusCode).toBe(502);
    expect(puts()).toHaveLength(0);
  });

  it('answers a DynamoDB failure in the ownership check with 500, not 403', async () => {
    stubs();
    jest.spyOn(DynamoDBClient.prototype, 'send').mockImplementation(async (command: any) => {
      if (command.constructor.name === 'QueryCommand') throw new Error('throttled');
      return {};
    });
    const r = await handler(chatEvent({ message: 'hello', sessionId: `user-1-${'x'.repeat(40)}` }));
    expect(r.statusCode).toBe(500);
  });

  it("answers a runtime reply that isn't JSON with 502, logging none of it", async () => {
    stubs();
    jest.restoreAllMocks();
    jest.spyOn(DynamoDBClient.prototype, 'send').mockImplementation(async () => ({}) as any);
    jest
      .spyOn(global, 'fetch')
      .mockResolvedValue(
        new Response('PRIV8X', { status: 200, headers: { 'content-type': 'application/json' } })
      );
    const written: string[] = [];
    // The logger writes errors to stderr and the rest to stdout
    for (const stream of [process.stdout, process.stderr]) {
      jest.spyOn(stream, 'write').mockImplementation((chunk: any) => {
        written.push(String(chunk));
        return true;
      });
    }
    for (const level of ['log', 'info', 'warn', 'error', 'debug'] as const) {
      jest.spyOn(console, level).mockImplementation((...a: unknown[]) => {
        written.push(a.map(String).join(' '));
      });
    }
    const r = await handler(chatEvent({ message: 'hello' }));
    expect(r.statusCode).toBe(502);
    expect(written.join('\n')).toContain('Error processing chat request');
    expect(written.join('\n')).not.toContain('PRIV8X');
    expect(r.body).not.toContain('PRIV8X');
  });

  it.each([['   '], ['\n\t']])('refuses a message of only whitespace (%j)', async message => {
    const { fetchSpy } = stubs();
    expect((await handler(chatEvent({ message }))).statusCode).toBe(400);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("refuses a body that isn't JSON without logging any of it", async () => {
    stubs();
    const written: string[] = [];
    // The logger writes errors to stderr and the rest to stdout
    for (const stream of [process.stdout, process.stderr]) {
      jest.spyOn(stream, 'write').mockImplementation((chunk: any) => {
        written.push(String(chunk));
        return true;
      });
    }
    for (const level of ['log', 'info', 'warn', 'error', 'debug'] as const) {
      jest.spyOn(console, level).mockImplementation((...a: unknown[]) => {
        written.push(a.map(String).join(' '));
      });
    }
    // Short enough that a JSON.parse error message would quote all of it
    const r = await handler(chatEvent('PRIV8X'));
    expect(r.statusCode).toBe(400);
    expect(written.join('\n')).toContain('Error processing chat request');
    expect(written.join('\n')).not.toContain('PRIV8X');
    expect(r.body).not.toContain('PRIV8X');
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
