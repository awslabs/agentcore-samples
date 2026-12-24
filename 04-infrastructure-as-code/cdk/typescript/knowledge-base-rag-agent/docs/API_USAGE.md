# API Usage Examples

This document provides examples of how to interact with your Bedrock Agent API
programmatically.

## Endpoints

`ApiEndpoint` is a stack output and the SSM parameter
`/AgentCoreTemplate/ApiEndpoint`. It ends in `/v1/`, so append paths without a
leading slash:

| Method | Path                            | Auth                      |
| ------ | ------------------------------- | ------------------------- |
| POST   | `${ApiEndpoint}api/chat/invoke` | ID token and access token |
| GET    | `${ApiEndpoint}api/health`      | None                      |

```bash
API_ENDPOINT=$(aws ssm get-parameter --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)
```

Request body for chat:

```json
{ "message": "...", "sessionId": "optional" }
```

## Authentication

Every chat request needs two Cognito tokens:

| Header                          | Token        | Checked by                                             |
| ------------------------------- | ------------ | ------------------------------------------------------ |
| `Authorization: Bearer <token>` | ID token     | API Gateway Cognito authorizer                         |
| `X-AgentCore-Token: <token>`    | Access token | AgentCore Runtime, which the chat Lambda calls with it |

Header names are case-insensitive. A request with only one of the tokens is
rejected (403).

### Get the tokens

The user pool client allows SRP sign-in only (`ALLOW_USER_SRP_AUTH`), so the
password never leaves the client. The AWS CLI has no SRP flow; sign in from code
with Amplify, as the web console does:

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
const chatResponse = await fetch(`${apiEndpoint}api/chat/invoke`, {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${idToken}`,
    'X-AgentCore-Token': accessToken,
  },
  body: JSON.stringify({
    message: 'What is Amazon Bedrock?',
    sessionId: 'user-session-123',
  }),
});

const data = await chatResponse.json();
console.log(data.response);
```

### Python Example

```python
import requests

def chat_with_agent(message, session_id, id_token, access_token, api_endpoint):
    # api_endpoint ends in /v1/
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {id_token}',
        'X-AgentCore-Token': access_token,
    }

    payload = {
        'message': message,
        'sessionId': session_id
    }

    response = requests.post(f'{api_endpoint}api/chat/invoke',
                             headers=headers,
                             json=payload)

    if response.status_code == 200:
        return response.json()['response']
    else:
        raise Exception(f"API call failed: {response.status_code}")

# Usage
response = chat_with_agent(
    message="How do I configure my AI assistant?",
    session_id="python-session",
    id_token="your-id-token",
    access_token="your-access-token",
    api_endpoint="https://your-api-gateway-url/v1/"
)
print(response)
```

### cURL Example

```bash
curl -X POST "${API_ENDPOINT}api/chat/invoke" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -H "X-AgentCore-Token: $ACCESS_TOKEN" \
  -d '{
    "message": "Tell me about knowledge bases",
    "sessionId": "curl-session"
  }'
```

### Health Check

```bash
curl "${API_ENDPOINT}api/health"
```

## Session Management

Maintain conversation context by using consistent session IDs:

```javascript
class AgentCoreClient {
  constructor(apiEndpoint, idToken, accessToken) {
    this.apiEndpoint = apiEndpoint; // ends in /v1/
    this.idToken = idToken;
    this.accessToken = accessToken;
    this.sessionId = `session-${Date.now()}`;
  }

  async chat(message) {
    const response = await fetch(`${this.apiEndpoint}api/chat/invoke`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${this.idToken}`,
        'X-AgentCore-Token': this.accessToken,
      },
      body: JSON.stringify({
        message,
        sessionId: this.sessionId,
      }),
    });

    const data = await response.json();
    return data.response;
  }
}

// Usage - these messages will maintain context
const client = new AgentCoreClient(
  'https://your-api-url/v1/',
  idToken,
  accessToken
);
const response1 = await client.chat('What is machine learning?');
const response2 = await client.chat('Can you give me an example?');
```

## Error Handling

```javascript
async function chatWithErrorHandling(
  message,
  sessionId,
  idToken,
  accessToken,
  apiEndpoint
) {
  try {
    const response = await fetch(`${apiEndpoint}api/chat/invoke`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${idToken}`,
        'X-AgentCore-Token': accessToken,
      },
      body: JSON.stringify({ message, sessionId }),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error('Authentication failed - ID token missing or expired');
      } else if (response.status === 403) {
        throw new Error(
          'Forbidden - check that both the ID token and the access token are sent and current'
        );
      } else if (response.status === 429) {
        throw new Error('Rate limit exceeded - please wait before retrying');
      } else if (response.status >= 500) {
        throw new Error('Server error - please try again later');
      } else {
        throw new Error(`API error: ${response.status}`);
      }
    }

    const data = await response.json();
    return data.response;
  } catch (error) {
    console.error('Chat error:', error.message);
    throw error;
  }
}
```

## React Integration

```javascript
import { useState, useCallback } from 'react';
import { Auth } from 'aws-amplify';

export function useAgentCore(apiEndpoint) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const chat = useCallback(
    async (message, sessionId = 'default') => {
      setLoading(true);
      setError(null);

      try {
        const session = await Auth.currentSession();
        const idToken = session.getIdToken().getJwtToken();
        const accessToken = session.getAccessToken().getJwtToken();

        // apiEndpoint ends in /v1/
        const response = await fetch(`${apiEndpoint}api/chat/invoke`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${idToken}`,
            'X-AgentCore-Token': accessToken,
          },
          body: JSON.stringify({ message, sessionId }),
        });

        if (!response.ok) {
          throw new Error(`API error: ${response.status}`);
        }

        const data = await response.json();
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

  return { chat, loading, error };
}
```
