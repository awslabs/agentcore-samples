# API Usage Examples

This document shows how to call the sample's API from code.

## Endpoints

`ApiEndpoint` is an output of `AgentCoreApiStack` and the SSM parameter
`/AgentCoreTemplate/ApiEndpoint`. It ends in `/v1/`, so append paths without a
leading slash:

| Method | Path                            | Auth                      |
| ------ | ------------------------------- | ------------------------- |
| POST   | `${ApiEndpoint}api/chat/invoke` | ID token and access token |
| GET    | `${ApiEndpoint}api/health`      | None                      |
| GET    | `${ApiEndpoint}api/auth-health` | ID token                  |

Both health routes answer from API Gateway itself, without calling a Lambda.
`api/auth-health` checks only that the ID token is accepted.

```bash
# Set AWS_REGION to your deploy Region first
API_ENDPOINT=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)
```

## Request and response

Request body for chat:

```json
{ "message": "...", "sessionId": "<sessionId from an earlier response>" }
```

- `message`: required, 1 to 4000 characters, and not only whitespace.
- `sessionId`: omit it on the first message of a conversation. The response
  returns a `sessionId`; send that value on each follow-up message to continue
  the conversation.
- Any other field is rejected with 400.

The API accepts only session IDs it created for the signed-in user. A session ID
the client makes up fails: under 33 characters API Gateway returns 400, and
otherwise the chat Lambda returns 403.

Response body:

```json
{ "response": "...", "sessionId": "...", "conversationId": "..." }
```

`conversationId` has the same value as `sessionId`. When the guardrail blocks
the message or the reply, the response is still a 200, with the refusal text in
`response`.

### Status codes

| Status | From                       | When                                                                                                                                                           |
| ------ | -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 200    | Chat Lambda                | The agent answered, or the guardrail refused (the refusal text is the reply)                                                                                   |
| 400    | API Gateway or chat Lambda | The body fails the request model, isn't JSON, or has a `message` that is empty or only whitespace                                                              |
| 401    | API Gateway                | The ID token is missing or invalid                                                                                                                             |
| 403    | Chat Lambda                | The access token is missing or belongs to another user or app client, or the `sessionId` wasn't created for this user                                          |
| 403    | API Gateway                | Any other path or method (`Missing Authentication Token`, or an Authorization header error when a token is sent)                                               |
| 429    | API Gateway                | Throttled                                                                                                                                                      |
| 500    | Chat Lambda                | Any other internal error, for example DynamoDB unavailable during the ownership check or the session write                                                     |
| 502    | Chat Lambda                | The agent refused the request or failed, including when the runtime call returned an HTTP error or a reply that isn't JSON; the body has `error` and `message` |
| 504    | API Gateway                | The request took longer than 29 seconds                                                                                                                        |

The chat Lambda records a new session only when the agent answers, so a
`sessionId` is returned only with a 200.

## Authentication

Every chat request needs two Cognito tokens:

| Header                          | Token        | Checked by                                             |
| ------------------------------- | ------------ | ------------------------------------------------------ |
| `Authorization: Bearer <token>` | ID token     | API Gateway Cognito authorizer                         |
| `X-AgentCore-Token: <token>`    | Access token | AgentCore Runtime, which the chat Lambda calls with it |

Header names are case-insensitive. A missing or invalid ID token gets 401 from
API Gateway. A missing access token, or one issued to a different user or app
client than the ID token, gets 403 from the chat Lambda.

### Get the tokens

The user pool client allows SRP sign-in only (`ALLOW_USER_SRP_AUTH`), so the
password never leaves the client. The AWS CLI has no SRP flow; sign in from code
with Amplify, as the web console does. `UserPoolId` and `UserPoolClientId` are
outputs of `AgentCoreCognitoStack`.

```javascript
import { Amplify } from 'aws-amplify';
import { signIn, fetchAuthSession } from 'aws-amplify/auth';

Amplify.configure({
  Auth: {
    Cognito: {
      userPoolId: '<UserPoolId>',
      userPoolClientId: '<UserPoolClientId>',
    },
  },
});

await signIn({ username: 'user@example.com', password: 'your-password' });
const { tokens } = await fetchAuthSession();
const idToken = tokens.idToken.toString();
const accessToken = tokens.accessToken.toString();
```

A first sign-in with a temporary password returns
`CONFIRM_SIGN_IN_WITH_NEW_PASSWORD_REQUIRED`; complete it with `confirmSignIn`
before fetching the session.

## Chat API Examples

### Basic Chat Request

```javascript
// apiEndpoint ends in /v1/
async function send(body) {
  const res = await fetch(`${apiEndpoint}api/chat/invoke`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${idToken}`,
      'X-AgentCore-Token': accessToken,
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`API error: ${res.status}`);
  return res.json();
}

// First message: no sessionId
const first = await send({ message: 'What is Amazon Bedrock AgentCore?' });
console.log(first.response);

// Follow-up: send the sessionId the first response returned
const next = await send({
  message: 'What does its runtime provide?',
  sessionId: first.sessionId,
});
console.log(next.response);
```

### Python Example

```python
import requests

def chat_with_agent(message, id_token, access_token, api_endpoint, session_id=None):
    # api_endpoint ends in /v1/
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {id_token}',
        'X-AgentCore-Token': access_token,
    }

    payload = {'message': message}
    if session_id:
        payload['sessionId'] = session_id

    response = requests.post(f'{api_endpoint}api/chat/invoke',
                             headers=headers,
                             json=payload)
    response.raise_for_status()
    data = response.json()
    return data['response'], data['sessionId']

# Usage
api_endpoint = "https://your-api-gateway-url/v1/"
answer, session_id = chat_with_agent(
    "What memory strategies does AgentCore support?",
    "your-id-token", "your-access-token", api_endpoint)
print(answer)

# Follow-up in the same conversation
answer, _ = chat_with_agent(
    "Which one should I use for user preferences?",
    "your-id-token", "your-access-token", api_endpoint,
    session_id=session_id)
print(answer)
```

### cURL Example

```bash
# First message: no sessionId. Save the returned one.
SESSION_ID=$(curl -s -X POST "${API_ENDPOINT}api/chat/invoke" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -H "X-AgentCore-Token: $ACCESS_TOKEN" \
  -d '{"message": "Tell me about knowledge bases"}' | jq -r .sessionId)

# Follow-up in the same conversation
curl -X POST "${API_ENDPOINT}api/chat/invoke" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -H "X-AgentCore-Token: $ACCESS_TOKEN" \
  -d "{\"message\": \"How do I add documents to one?\", \"sessionId\": \"$SESSION_ID\"}"
```

### Health Check

```bash
curl "${API_ENDPOINT}api/health"

# With an ID token: checks that the Cognito authorizer accepts it
curl -H "Authorization: Bearer $ID_TOKEN" "${API_ENDPOINT}api/auth-health"
```

## Session Management

Keep the `sessionId` the API returns and send it with each follow-up. To start a
new conversation, omit it again.

```javascript
class AgentCoreClient {
  constructor(apiEndpoint, idToken, accessToken) {
    this.apiEndpoint = apiEndpoint; // ends in /v1/
    this.idToken = idToken;
    this.accessToken = accessToken;
    this.sessionId = undefined; // set by the first response
  }

  async chat(message) {
    const body = { message };
    if (this.sessionId) body.sessionId = this.sessionId;

    const response = await fetch(`${this.apiEndpoint}api/chat/invoke`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${this.idToken}`,
        'X-AgentCore-Token': this.accessToken,
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error(`API error: ${response.status}`);

    const data = await response.json();
    this.sessionId = data.sessionId;
    return data.response;
  }

  newConversation() {
    this.sessionId = undefined;
  }
}

// Usage - the second message continues the first one's conversation
const client = new AgentCoreClient(
  'https://your-api-url/v1/',
  idToken,
  accessToken
);
const response1 = await client.chat('What is Amazon Bedrock AgentCore?');
const response2 = await client.chat('Can you give me an example?');
```

## Error Handling

```javascript
// sessionId is undefined on a conversation's first message
async function chatWithErrorHandling(
  message,
  sessionId,
  idToken,
  accessToken,
  apiEndpoint
) {
  const body = sessionId ? { message, sessionId } : { message };
  try {
    const response = await fetch(`${apiEndpoint}api/chat/invoke`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${idToken}`,
        'X-AgentCore-Token': accessToken,
      },
      body: JSON.stringify(body),
    });

    if (!response.ok) {
      if (response.status === 400) {
        throw new Error('Bad request - check the message length and fields');
      } else if (response.status === 401) {
        throw new Error('Authentication failed - ID token missing or expired');
      } else if (response.status === 403) {
        throw new Error(
          'Forbidden - access token missing or for another user, or a sessionId this user does not own'
        );
      } else if (response.status === 429) {
        throw new Error('Rate limit exceeded - please wait before retrying');
      } else if (response.status === 502) {
        // The agent refused the request or failed: { error, message }
        const { message } = await response.json();
        throw new Error(`Agent error - ${message}`);
      } else if (response.status >= 500) {
        throw new Error('Server error - please try again later');
      } else {
        throw new Error(`API error: ${response.status}`);
      }
    }

    return await response.json(); // { response, sessionId, conversationId }
  } catch (error) {
    console.error('Chat error:', error.message);
    throw error;
  }
}
```

## React Integration

```javascript
import { useState, useCallback, useRef } from 'react';
import { fetchAuthSession } from 'aws-amplify/auth';

export function useAgentCore(apiEndpoint) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const sessionId = useRef(undefined); // set by the first response

  const chat = useCallback(
    async message => {
      setLoading(true);
      setError(null);

      try {
        const { tokens } = await fetchAuthSession();
        const body = { message };
        if (sessionId.current) body.sessionId = sessionId.current;

        // apiEndpoint ends in /v1/
        const response = await fetch(`${apiEndpoint}api/chat/invoke`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${tokens.idToken.toString()}`,
            'X-AgentCore-Token': tokens.accessToken.toString(),
          },
          body: JSON.stringify(body),
        });

        if (!response.ok) {
          throw new Error(`API error: ${response.status}`);
        }

        const data = await response.json();
        sessionId.current = data.sessionId;
        return data.response;
      } catch (err) {
        setError(err.message);
        throw err;
      } finally {
        setLoading(false);
      }
    },
    [apiEndpoint]
  );

  const newConversation = useCallback(() => {
    sessionId.current = undefined;
  }, []);

  return { chat, newConversation, loading, error };
}
```
