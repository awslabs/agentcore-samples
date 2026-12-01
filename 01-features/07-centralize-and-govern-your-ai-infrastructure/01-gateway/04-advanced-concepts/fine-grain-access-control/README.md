# Fine-Grained Access Control with AgentCore gateway Interceptors

## Overview

This tutorial demonstrates how to enforce **fine-grained access control (FGAC)** on AgentCore gateway using **interceptors** and **JWT scopes**. The interceptors inspect the user's OAuth scopes and restrict which tools they can invoke, see in `tools/list`, or discover via semantic search.

![architecture](images/FGAC_data_store.png)

Three access control patterns are demonstrated:

1. **Invoke tool with FGAC** (REQUEST interceptor) — block `tools/call` if the user's token doesn't include the required tool scope

  ![invoke](./images/invoke-tool.png)

2. **Semantic search with FGAC** (RESPONSE interceptor) — filter search results so users only see tools they have access to

  ![search](./images/search-tool.png)

3. **List tools with FGAC** (RESPONSE interceptor) — filter `tools/list` responses based on scopes

![list](./images/list-tool.png)

### Tutorial Details

| Information          | Details                                               |
| :------------------- | :---------------------------------------------------- |
| Tutorial type        | Interactive                                           |
| AgentCore components | AgentCore gateway, gateway Interceptors, runtime      |
| gateway Target type  | MCP Server (FastMCP on AgentCore runtime)             |
| Interceptor types    | AWS Lambda (REQUEST + RESPONSE)                       |
| Inbound Auth         | Amazon Cognito (CUSTOM_JWT) with per-tool scopes      |
| gateway features     | Semantic search enabled, dual interceptors            |
| Example complexity   | Intermediate                                          |
| SDK used             | boto3                                                 |

### How it works

The Cognito resource server defines scopes like:
- `fgac/fgac-mcp-target` — full access to all tools
- `fgac/fgac-mcp-target:getOrder` — access to `getOrder` only
- `fgac/fgac-mcp-target:cancelOrder` — access to `cancelOrder` only

The **REQUEST interceptor** base64-decodes the JWT payload (gateway already verified the signature), extracts the `scope` claim, and checks if the requested tool is allowed. If not, it returns a 403 error response.

The **RESPONSE interceptor** decodes the JWT from list/search responses and filters out tools the user isn't authorized to see.

The interceptor Lambda source is inline in the CloudFormation template: [`cloudformation/fine-grain-access-control/fgac-interceptors-stack.yaml`](../../gatewaylabproject/cloudformation/fine-grain-access-control/fgac-interceptors-stack.yaml)

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) installed
- Node.js 20.12+
- [AgentCore CLI](https://www.npmjs.com/package/@aws/agentcore) 1.3.0 or later 1.x, installed globally:

  ```bash
  npm install -g @aws/agentcore@^1.3.0
  node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
    || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
  agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
    || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
  ```

- [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) configured with credentials (`aws configure`)
- AWS credentials allowed to deploy the project's CloudFormation stack (AgentCore, IAM, and CloudFormation permissions)

## Deployment Steps

> [!IMPORTANT]
> All commands in this tutorial run from the [`gatewaylabproject/`](../../gatewaylabproject/) directory. Navigate there before proceeding.

### Step 1 (optional): Deploy Amazon Cognito

If you haven't deployed the shared Cognito stack yet, follow the instructions in [00-optional-setup](../../00-optional-setup/).

Once deployed, capture the outputs:

```bash
export COGNITO_STACK_NAME="agentcore-gateway-lab"

export USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' --output text)

export DISCOVERY_URL=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`DiscoveryUrl`].OutputValue' --output text)

export MCP_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`MCPClientId`].OutputValue' --output text)

export MCP_CLIENT_SECRET=$(aws cognito-idp describe-user-pool-client \
  --user-pool-id $USER_POOL_ID \
  --client-id $MCP_CLIENT_ID \
  --query 'UserPoolClient.ClientSecret' --output text)
```

### Step 2: Deploy FGAC Cognito Scopes (CloudFormation)

Add per-tool scopes to the shared Cognito pool:

```bash
export FGAC_COGNITO_STACK_NAME="agentcore-fgac-cognito"

aws cloudformation deploy \
  --template-file cloudformation/fine-grain-access-control/fgac-cognito-stack.yaml \
  --stack-name $FGAC_COGNITO_STACK_NAME \
  --parameter-overrides UserPoolId=$USER_POOL_ID \
  --no-fail-on-empty-changeset
```

Capture the FGAC client ID:

```bash
export FGAC_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name $FGAC_COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`FGACClientId`].OutputValue' --output text)

export FGAC_CLIENT_SECRET=$(aws cognito-idp describe-user-pool-client \
  --user-pool-id $USER_POOL_ID \
  --client-id $FGAC_CLIENT_ID \
  --query 'UserPoolClient.ClientSecret' --output text)

echo "FGAC Client ID: $FGAC_CLIENT_ID"
```

### Step 3: Deploy Interceptor Lambdas (CloudFormation)

```bash
export FGAC_LAMBDA_STACK_NAME="agentcore-fgac-interceptors"

aws cloudformation deploy \
  --template-file cloudformation/fine-grain-access-control/fgac-interceptors-stack.yaml \
  --stack-name $FGAC_LAMBDA_STACK_NAME \
  --capabilities CAPABILITY_NAMED_IAM \
  --no-fail-on-empty-changeset
```

Capture the interceptor ARNs:

```bash
export REQUEST_INTERCEPTOR_ARN=$(aws cloudformation describe-stacks \
  --stack-name $FGAC_LAMBDA_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`RequestInterceptorArn`].OutputValue' --output text)

export RESPONSE_INTERCEPTOR_ARN=$(aws cloudformation describe-stacks \
  --stack-name $FGAC_LAMBDA_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`ResponseInterceptorArn`].OutputValue' --output text)

echo "Request Interceptor:  $REQUEST_INTERCEPTOR_ARN"
echo "Response Interceptor: $RESPONSE_INTERCEPTOR_ARN"
```

### Step 4: Register MCP Server (AgentCore CLI)

The MCP server exposes four tools: `getOrder`, `updateOrder`, `cancelOrder`, `deleteOrder`.

CLI v1 names a runtime after its code folder under `app/`, so this runtime is `fgac_mcp_server`. `agentcore add runtime` keeps the existing code and only adds `README.md`/`AGENTS.md` notes where they are missing. The entrypoint stays `main.py`.

```bash
export RUNTIME_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"],"allowedScopes":["api/mcp"]}}' \
  "$DISCOVERY_URL" "$MCP_CLIENT_ID")

agentcore add runtime \
  --name fgac_mcp_server \
  --language python \
  --protocol MCP \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER"

agentcore deploy
```

Capture the MCP server URL:

```bash
export MCP_SERVER_URL=$(agentcore status --json | python3 -c "
import sys, json, urllib.parse
data = json.load(sys.stdin)
arn = next(r['arn'] for r in data['resources'] if r['resourceType'] == 'runtime' and r['name'] == 'fgac_mcp_server')
# Commercial AWS Regions only (amazonaws.com); China Regions use amazonaws.com.cn.
print('https://bedrock-agentcore.' + data['region'] + '.amazonaws.com/runtimes/' + urllib.parse.quote(arn, safe='') + '/invocations')
")
echo "MCP Server URL: $MCP_SERVER_URL"
```

### Step 5: Create gateway with Interceptors (boto3)


```bash
uv run python scripts/fine-grain-access-control/deploy.py
```

Export the gateway URL:

```bash
source scripts/fine-grain-access-control/.env
export GATEWAY_ID GATEWAY_URL

echo "gateway ID:  $GATEWAY_ID"
echo "gateway URL: $GATEWAY_URL"
```

## Demo

> [!TIP]
> Instead of running these scripts, you can use the [AgentCore gateway MCP Inspector](../../05-community/gateway-mcp-inspector/) to test FGAC by requesting tokens with different scopes.

![demo](./images/demo.gif)

From the [`gatewaylabproject/`](../../gatewaylabproject/) directory:

```bash
uv sync
uv run python scripts/fine-grain-access-control/invoke.py
```

### Test Cases

![fgac](./images/fgac.png)

| Test | Scope requested | Tool called | Expected |
| :--- | :--- | :--- | :--- |
| 1 | `fgac/fgac-mcp-target:getOrder` | `getOrder` | ALLOW |
| 2 | `fgac/fgac-mcp-target:getOrder` | `updateOrder` | DENY (403) |
| 3 | `fgac/fgac-mcp-target:deleteOrder` | `deleteOrder` | ALLOW |
| 4 | `fgac/fgac-mcp-target:deleteOrder` | `getOrder` | DENY (403) |
| 5 | `fgac/fgac-mcp-target` (full) | all tools | ALLOW all |
| 6 | `fgac/fgac-mcp-target:getOrder` | `tools/list` | Only `getOrder` visible |
| 7 | `fgac/fgac-mcp-target` (full) | `tools/list` | All 4 tools visible |
| 8 | `fgac/fgac-mcp-target:getOrder` | semantic search | Only `getOrder` in results |
| 9 | `fgac/fgac-mcp-target` (full) | semantic search | All relevant tools in results |

## Cleanup

> [!IMPORTANT]
> Clean up this tutorial before starting another. Leftover resources can cause conflicts with other tutorials.

From the [`gatewaylabproject/`](../../gatewaylabproject/) directory:

```bash
uv run python scripts/fine-grain-access-control/cleanup.py
```

Delete the gateway and IAM role:

```bash
uv run python scripts/cleanup_gateway.py \
  --name fgac-gateway \
  --env-file scripts/fine-grain-access-control/.env
```

Remove the runtime:

```bash
agentcore remove runtime --name fgac_mcp_server
agentcore deploy --yes
```

> [!NOTE]
> All tutorials share one CDK stack for `gatewaylabproject`. When cleanup removes the last resource from `agentcore/agentcore.json`, `agentcore deploy --yes` deletes that whole stack; `--yes` confirms the deletion.

Delete the CloudFormation stacks:

```bash
aws cloudformation delete-stack --stack-name $FGAC_LAMBDA_STACK_NAME
aws cloudformation delete-stack --stack-name $FGAC_COGNITO_STACK_NAME
```

## Documentation

- [AgentCore gateway Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html)
- [gateway Interceptors](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors.html)
