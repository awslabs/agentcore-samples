import { APIGatewayProxyEvent, APIGatewayProxyResult } from 'aws-lambda';
import { DynamoDBClient, PutItemCommand, QueryCommand } from '@aws-sdk/client-dynamodb';
import { Logger } from '@aws-lambda-powertools/logger';
import { randomBytes } from 'crypto';
import { getHeader } from './headers';
import { accessTokenMismatch } from './token-binding';
import { allowedOrigins, corsHeaders } from './cors';

// Initialize logger for security audit trails
const logger = new Logger({ serviceName: 'chat-service' });

// Define types locally
interface ChatRequest {
  message: string;
  sessionId?: string;
}

interface ChatResponse {
  response: string;
  conversationId: string;
  sessionId: string;
}

interface AuthContext {
  userId: string;
  email?: string;
  /** App client ID the verified ID token was issued to */
  clientId?: string;
}

// Security validation errors
class AuthorizationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AuthorizationError';
  }
}

class NotFoundError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'NotFoundError';
  }
}

/** The only API resource this function serves (infrastructure/lib/stacks/api-stack.ts). */
const CHAT_ROUTE = '/api/chat/invoke';

class ValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ValidationError';
  }
}

/** The agent answered with an error (a refusal or a failure), not a reply. */
class AgentError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AgentError';
  }
}

// Initialize AWS SDK clients
const dynamoClient = new DynamoDBClient({ region: process.env.AWS_REGION });

/**
 * Extract and validate user context from Cognito JWT claims
 * This prevents IDOR attacks by ensuring users can only access their own data
 */
function extractUserContext(event: APIGatewayProxyEvent): AuthContext {
  const userId = event.requestContext.authorizer?.claims?.sub;
  const email = event.requestContext.authorizer?.claims?.email;

  if (!userId) {
    logger.error('Missing user ID in JWT claims', {
      requestId: event.requestContext.requestId,
    });
    throw new AuthorizationError('Invalid authentication token - missing user ID');
  }

  logger.info('User authenticated', {
    userId: userId.substring(0, 8) + '...',
    requestId: event.requestContext.requestId,
  });

  return { userId, email, clientId: event.requestContext.authorizer?.claims?.aud };
}

/**
 * Validate that a session belongs to the authenticated user
 */
async function validateSessionOwnership(sessionId: string, userId: string): Promise<boolean> {
  try {
    const result = await dynamoClient.send(
      new QueryCommand({
        TableName: process.env.SESSIONS_TABLE!,
        KeyConditionExpression: 'sessionId = :sessionId',
        FilterExpression: 'userId = :userId',
        ExpressionAttributeValues: {
          ':sessionId': { S: sessionId },
          ':userId': { S: userId },
        },
        Limit: 1,
      })
    );

    return !!(result.Items && result.Items.length > 0);
  } catch (error) {
    // Not "this session isn't yours": DynamoDB failed, which is a 500
    logger.error('Error validating session ownership', {
      sessionId: sessionId.substring(0, 8) + '...',
      userId: userId.substring(0, 8) + '...',
      errorType: error instanceof Error ? error.constructor.name : 'Unknown',
    });
    throw error;
  }
}

/**
 * Invoke AgentCore Runtime using Bearer token authentication
 * Based on AWS documentation: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-oauth.html
 *
 * When AgentCore Runtime is configured with Cognito authentication, we pass the
 * user's Cognito access token as a Bearer token instead of using SigV4 signing.
 */
async function invokeAgentCoreRuntime(
  runtimeArn: string,
  sessionId: string,
  // The agent takes the user from the access token and the session from the
  // session header, so the payload carries only the prompt
  payload: { prompt: string },
  bearerToken: string
): Promise<string> {
  // Lambda always sets AWS_REGION; never guess one
  const region = process.env.AWS_REGION;
  if (!region) throw new Error('AWS_REGION is not set');

  // Build the request URL for AgentCore Runtime
  // Format: https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{runtimeArn}/invocations
  // See: https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeAgentRuntime.html
  const host = `bedrock-agentcore.${region}.amazonaws.com`;
  const path = `/runtimes/${encodeURIComponent(runtimeArn)}/invocations`;

  const body = JSON.stringify(payload);

  // Make the HTTP request with Bearer token authentication
  // AgentCore Runtime configured with Cognito expects the user's access token
  const response = await fetch(`https://${host}${path}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      Authorization: `Bearer ${bearerToken}`,
      'X-Amzn-Bedrock-AgentCore-Runtime-Session-Id': sessionId,
    },
    body: body,
  });

  if (!response.ok) {
    // The response body can echo request content; log its size, not its text
    const errorText = await response.text();
    logger.error('AgentCore Runtime invocation failed', {
      status: response.status,
      statusText: response.statusText,
      errorLength: errorText.length,
    });
    throw new AgentError(`The agent could not answer (runtime status ${response.status})`);
  }

  // Handle streaming response
  const contentType = response.headers.get('content-type') || '';

  if (contentType.includes('text/event-stream')) {
    // Handle Server-Sent Events (SSE) streaming response
    const reader = response.body?.getReader();
    if (!reader) {
      throw new Error('No response body');
    }

    const decoder = new TextDecoder();
    let fullResponse = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      const chunk = decoder.decode(value, { stream: true });
      const lines = chunk.split('\n');

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const data = line.substring(6);
          try {
            const parsed = JSON.parse(data);
            if (parsed.response) {
              fullResponse += parsed.response;
            } else if (parsed.text) {
              fullResponse += parsed.text;
            } else if (typeof parsed === 'string') {
              fullResponse += parsed;
            }
          } catch {
            // If not JSON, append as-is
            fullResponse += data;
          }
        }
      }
    }

    return fullResponse;
  } else {
    // Handle standard JSON response. The agent answers every call with HTTP 200
    // and puts refusals and failures in its status field (agent/src/main.py).
    // A parse error's message would quote the reply, so it isn't passed on.
    let responseData: any;
    try {
      responseData = await response.json();
    } catch {
      throw new AgentError('The agent returned a response that is not JSON');
    }
    if (responseData?.status === 'error') {
      throw new AgentError(String(responseData.response || 'The agent could not answer'));
    }
    return responseData.response || responseData.result || JSON.stringify(responseData);
  }
}

export const handler = async (event: APIGatewayProxyEvent): Promise<APIGatewayProxyResult> => {
  const requestId = event.requestContext.requestId;
  const cors = corsHeaders(event.headers, allowedOrigins(process.env.ALLOWED_ORIGINS));

  try {
    const userContext = extractUserContext(event);

    // This function serves one route. Anything else is refused rather than
    // falling through to the chat path.
    if (event.resource !== CHAT_ROUTE || event.httpMethod !== 'POST') {
      throw new NotFoundError('Not found');
    }

    // A parse error's message quotes the body, so it is not passed on or logged
    let body: ChatRequest;
    try {
      body = JSON.parse(event.body || '{}');
    } catch {
      throw new ValidationError('Request body must be JSON');
    }
    // The same rules as the API Gateway schema, so the handler doesn't depend
    // on that configuration. Messages don't quote the body.
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      throw new ValidationError('Request body must be a JSON object');
    }
    if (Object.keys(body).some(k => k !== 'message' && k !== 'sessionId')) {
      throw new ValidationError('Request body may contain only message and sessionId');
    }
    const { message, sessionId } = body;

    if (!message || typeof message !== 'string' || !message.trim()) {
      throw new ValidationError('Message is required and must be a non-empty string');
    }

    if (message.length > 4000) {
      throw new ValidationError('Message too long (max 4000 characters)');
    }

    if (
      sessionId !== undefined &&
      (typeof sessionId !== 'string' || sessionId.length < 33 || sessionId.length > 256)
    ) {
      throw new ValidationError('sessionId must be the sessionId from an earlier response');
    }

    logger.info('Processing chat request', {
      userId: userContext.userId.substring(0, 8) + '...',
      messageLength: message.length,
      sessionId: sessionId ? sessionId.substring(0, 8) + '...' : 'new',
      requestId,
    });

    // Generate user-scoped session ID if not provided
    let currentSessionId: string;

    if (sessionId) {
      const isValidSession = await validateSessionOwnership(sessionId, userContext.userId);
      if (!isValidSession) {
        logger.warn('Unauthorized session access attempt', {
          userId: userContext.userId.substring(0, 8) + '...',
          sessionId: sessionId.substring(0, 8) + '...',
          requestId,
        });
        throw new AuthorizationError('Access denied - session not found or unauthorized');
      }
      currentSessionId = sessionId;
    } else {
      // Use cryptographically secure random bytes for session ID generation
      currentSessionId = `${userContext.userId}-${Date.now()}-${randomBytes(8).toString('hex')}`;
    }

    logger.info('Invoking AgentCore Runtime', {
      userId: userContext.userId.substring(0, 8) + '...',
      sessionId: currentSessionId.substring(0, 8) + '...',
      requestId,
    });

    // Invoke AgentCore Runtime with Bearer token authentication
    // Frontend sends two tokens:
    // - Authorization header: ID token (validated by API Gateway Cognito authorizer)
    // - X-AgentCore-Token header: Access token (validated by AgentCore Runtime)
    const accessToken = getHeader(event.headers, 'X-AgentCore-Token');
    if (!accessToken) {
      throw new AuthorizationError('Missing X-AgentCore-Token header');
    }

    // The access token must belong to the user the authorizer verified
    const mismatch = accessTokenMismatch(accessToken, {
      sub: userContext.userId,
      aud: userContext.clientId,
    });
    if (mismatch) {
      logger.warn('Refused X-AgentCore-Token', { reason: mismatch, requestId });
      throw new AuthorizationError('X-AgentCore-Token does not match the signed-in user');
    }
    const bearerToken = accessToken;

    const runtimeArn = process.env.AGENTCORE_RUNTIME_ARN!;

    const responseText = await invokeAgentCoreRuntime(
      runtimeArn,
      currentSessionId,
      { prompt: message },
      bearerToken
    );

    // Record who owns the session, and nothing of what was said: the
    // conversation lives in AgentCore Memory
    await dynamoClient.send(
      new PutItemCommand({
        TableName: process.env.SESSIONS_TABLE!,
        Item: {
          sessionId: { S: currentSessionId },
          userId: { S: userContext.userId },
          timestamp: { N: Date.now().toString() },
        },
      })
    );

    logger.info('Chat request processed successfully', {
      userId: userContext.userId.substring(0, 8) + '...',
      sessionId: currentSessionId.substring(0, 8) + '...',
      responseLength: responseText.length,
      requestId,
    });

    const finalResponse =
      responseText ||
      'I received your message but was unable to generate a response. Please try again.';

    const response: ChatResponse = {
      response: finalResponse,
      conversationId: currentSessionId,
      sessionId: currentSessionId,
    };

    return {
      statusCode: 200,
      headers: {
        'Content-Type': 'application/json',
        ...cors,
      },
      body: JSON.stringify(response),
    };
  } catch (error) {
    // Log the message only of this function's own errors, whose text it wrote.
    // Anyone else's (a parser, the SDK) can quote the request or the reply.
    const own = [AuthorizationError, NotFoundError, ValidationError, AgentError].some(
      type => error instanceof type
    );
    logger.error('Error processing chat request', {
      error: own ? (error as Error).message : 'not logged',
      errorType: error instanceof Error ? error.constructor.name : 'Unknown',
      requestId,
    });

    if (error instanceof AuthorizationError) {
      return {
        statusCode: 403,
        headers: {
          'Content-Type': 'application/json',
          ...cors,
        },
        body: JSON.stringify({
          error: 'Access denied',
          message: error.message,
        }),
      };
    }

    if (error instanceof NotFoundError) {
      return {
        statusCode: 404,
        headers: { 'Content-Type': 'application/json', ...cors },
        body: JSON.stringify({ error: 'Not found' }),
      };
    }

    if (error instanceof AgentError) {
      return {
        statusCode: 502,
        headers: { 'Content-Type': 'application/json', ...cors },
        body: JSON.stringify({ error: 'Agent error', message: error.message }),
      };
    }

    if (error instanceof ValidationError) {
      return {
        statusCode: 400,
        headers: {
          'Content-Type': 'application/json',
          ...cors,
        },
        body: JSON.stringify({
          error: 'Invalid request',
          message: error.message,
        }),
      };
    }

    return {
      statusCode: 500,
      headers: {
        'Content-Type': 'application/json',
        ...cors,
      },
      body: JSON.stringify({
        error: 'Internal server error',
        message: 'An unexpected error occurred while processing your request',
      }),
    };
  }
};
