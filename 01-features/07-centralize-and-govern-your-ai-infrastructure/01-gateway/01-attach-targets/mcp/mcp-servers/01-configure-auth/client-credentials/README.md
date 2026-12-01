# MCP Server Target with Client Credentials Auth

Attach a pre-existing MCP server to AgentCore gateway using OAuth 2.0 client credentials (M2M) for both inbound and outbound authentication. The gateway aggregates the server's tools, prompts, and resources into a single unified MCP endpoint.

![architecture](../../images/arcitecture.png)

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
- Bedrock model access for `global.anthropic.claude-haiku-4-5-20251001-v1:0` (if using Strands demo)

## Deployment Steps

> [!IMPORTANT]
> All commands in this tutorial run from the [`gatewaylabproject/`](../../../../../gatewaylabproject/) directory. Navigate there before proceeding.

### Step 1 (optional): Deploy Amazon Cognito

> [!NOTE]
> Amazon Cognito is **not required** for AgentCore gateway. This tutorial uses it to keep the focus on gateway patterns. For your enterprise workloads, you can configure any OAuth 2.0 compliant identity provider (e.g., Entra ID, Auth0, Okta). See the [Optional Setup guide](../../../../../00-optional-setup/) for full details.

If you haven't deployed the Cognito stack yet, follow the instructions in [00-optional-setup](../../../../../00-optional-setup/).

Once the stack is deployed, capture the outputs into environment variables:

```bash
export COGNITO_STACK_NAME="agentcore-gateway-lab"

export DISCOVERY_URL=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`DiscoveryUrl`].OutputValue' --output text)

export MCP_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`MCPClientId`].OutputValue' --output text)

export GATEWAY_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`GatewayClientId`].OutputValue' --output text)

export TOKEN_ENDPOINT=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`TokenEndpoint`].OutputValue' --output text)

export USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name $COGNITO_STACK_NAME \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' --output text)

export MCP_CLIENT_SECRET=$(aws cognito-idp describe-user-pool-client \
  --user-pool-id $USER_POOL_ID \
  --client-id $MCP_CLIENT_ID \
  --query 'UserPoolClient.ClientSecret' --output text)

export GATEWAY_CLIENT_SECRET=$(aws cognito-idp describe-user-pool-client \
  --user-pool-id $USER_POOL_ID \
  --client-id $GATEWAY_CLIENT_ID \
  --query 'UserPoolClient.ClientSecret' --output text)

echo "Discovery URL:          $DISCOVERY_URL"
echo "MCP Client ID:          $MCP_CLIENT_ID"
[ -n "$MCP_CLIENT_SECRET" ] && echo "MCP Client Secret:      retrieved" || echo "ERROR: MCP_CLIENT_SECRET is empty"
echo "gateway Client ID:      $GATEWAY_CLIENT_ID"
[ -n "$GATEWAY_CLIENT_SECRET" ] && echo "gateway Client Secret:  retrieved" || echo "ERROR: GATEWAY_CLIENT_SECRET is empty"
echo "Token Endpoint:         $TOKEN_ENDPOINT"
```

### Step 2: Deploy MCP Server (AgentCore CLI)

The MCP server code is at [`gatewaylabproject/app/labmcp/main.py`](../../../../../gatewaylabproject/app/labmcp/main.py). It exposes tools (`getOrder`, `updateOrder`), prompts (`order_summary_prompt`, `cancellation_email_prompt`), and resources (static and templated).

All tutorials share a single AgentCore CLI project at [`gatewaylabproject/`](../../../../../gatewaylabproject/). Navigate to that directory and run all subsequent CLI commands from there.

CLI v1 names a runtime after its code folder under `app/`, so this runtime is `labmcp`. `agentcore add runtime` keeps the existing code and only adds `README.md`/`AGENTS.md` notes where they are missing. The entrypoint stays `main.py`.

```bash
export RUNTIME_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"],"allowedScopes":["api/mcp"]}}' \
  "$DISCOVERY_URL" "$MCP_CLIENT_ID")

agentcore add runtime \
  --name labmcp \
  --language python \
  --protocol MCP \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER"

# app/labmcp/pyproject.toml does not include aws-opentelemetry-distro, so turn off the
# opentelemetry-instrument wrapper the CDK adds to the entrypoint by default.
# CLI 1.3.0 has no flag for this, so set instrumentation.enableOtel in agentcore.json.
python3 -c '
import json, sys
path = "agentcore/agentcore.json"
spec = json.load(open(path))
next(r for r in spec["runtimes"] if r["name"] == sys.argv[1])["instrumentation"] = {"enableOtel": False}
with open(path, "w") as f:
    json.dump(spec, f, indent=2)
' labmcp
```

Register the OAuth credential provider the gateway uses for outbound auth to this MCP server. The client secret is read from stdin, so it never appears on the command line; the CLI keeps it in the gitignored `agentcore/.env.local` and stores it in AgentCore Identity on deploy.

```bash
printf '%s' "$MCP_CLIENT_SECRET" | agentcore add credentials oauth \
  --name labmcp-oauth \
  --discovery-url $DISCOVERY_URL \
  --client-id $MCP_CLIENT_ID \
  --client-secret -
```

### Step 3: Create AgentCore gateway (AgentCore CLI)

Create the gateway with inbound JWT auth that accepts tokens issued to the gateway client. The demo scripts fetch these tokens from Cognito themselves, so the gateway client secret is not stored in the project.

The deployed gateway name is `<project>-<target>-<name>` and must fit in 48 characters, so the gateway name is kept short.

```bash
export GATEWAY_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"]}}' \
  "$DISCOVERY_URL" "$GATEWAY_CLIENT_ID")

agentcore add gateway \
  --name client-creds-gateway \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$GATEWAY_AUTHORIZER" \
  --exception-level debug
```

### Step 4: Deploy MCP Server and gateway (AgentCore CLI)

Deploy the MCP server and gateway:

```bash
agentcore deploy
```

Capture the MCP server URL, gateway ID, and gateway URL:

```bash
export MCP_SERVER_URL=$(agentcore status --json | python3 -c "
import sys, json, urllib.parse
data = json.load(sys.stdin)
arn = next(r['arn'] for r in data['resources'] if r['resourceType'] == 'runtime' and r['name'] == 'labmcp')
# Commercial AWS Regions only (amazonaws.com); China Regions use amazonaws.com.cn.
print('https://bedrock-agentcore.' + data['region'] + '.amazonaws.com/runtimes/' + urllib.parse.quote(arn, safe='') + '/invocations')
")

export GATEWAY_ID=$(agentcore status --json | python3 -c "
import sys, json
data = json.load(sys.stdin)
print(next(r['arn'] for r in data['resources'] if r['resourceType'] == 'gateway' and r['name'] == 'client-creds-gateway').split('/')[-1])
")

export GATEWAY_URL=$(aws bedrock-agentcore-control get-gateway \
  --gateway-identifier $GATEWAY_ID \
  --query 'gatewayUrl' --output text)/mcp

echo "MCP Server URL: $MCP_SERVER_URL"
echo "gateway ID:     $GATEWAY_ID"
echo "gateway URL:    $GATEWAY_URL"
```

### Step 5: Create gateway Target (AgentCore CLI)

Create the gateway target pointing to the deployed MCP server. The `--credential-name` references the OAuth credential provider registered in Step 2 (`labmcp-oauth`), and `--scope` requests the `api/mcp` scope the runtime requires:

```bash
agentcore add gateway-target \
  --name client-credentials-mcp-server-target \
  --gateway client-creds-gateway \
  --endpoint $MCP_SERVER_URL \
  --outbound-auth oauth \
  --credential-name labmcp-oauth \
  --scope api/mcp
```

### Step 6: Deploy gateway Target (AgentCore CLI)

```bash
agentcore deploy
```

Verify everything is running:

```bash
agentcore status
```

## Demo

> [!TIP]
> Instead of running these scripts, you can use the [AgentCore gateway MCP Inspector](../../../../../05-community/gateway-mcp-inspector/) to explore tools, prompts, and resources interactively.

### Option 1: AgentCore gateway MCP Inspector

Connect the [AgentCore gateway MCP Inspector](../../../../../05-community/gateway-mcp-inspector/) to your gateway:

1. Start the inspector by following [instructions](../../../../../05-community/gateway-mcp-inspector/).
2. Select your gateway from the gateway list, or paste the gateway URL
3. Under Authentication, select **Manual Token** and enter the Cognito JWT
4. Click **Connect** and explore tools, prompts, and resources

![demo](./images/demo.gif)

### Option 2: AgentCore gateway MCP Client

From the [`gatewaylabproject/`](../../../../../gatewaylabproject/) directory, install Python dependencies (first time only) and run the demo script:

```bash
uv sync
uv run python scripts/client-credentials/invoke.py
```

This calls `tools/list`, `tools/call`, `prompts/list`, `prompts/get`, `resources/list`, `resources/read`, and `resources/templates/list`.

### Option 3: Strands Agents (optional)

```bash
uv run python scripts/client-credentials/strands_demo.py
```

### Option 4: MCP SDK (optional)

```bash
uv run python scripts/client-credentials/mcp_invoke.py
```

## Cleanup

> [!IMPORTANT]
> Clean up this tutorial before starting another. Leftover resources can cause conflicts with other tutorials.

From the [`gatewaylabproject/`](../../../../../gatewaylabproject/) directory, remove resources in reverse order:

```bash
agentcore remove gateway-target --name client-credentials-mcp-server-target --gateway client-creds-gateway
agentcore remove gateway --name client-creds-gateway
agentcore remove runtime --name labmcp
agentcore remove credential --name labmcp-oauth
```

Deploy to apply all removals. The deploy also deletes the `labmcp-oauth` credential provider from AgentCore Identity:

```bash
agentcore deploy --yes
```

> [!NOTE]
> All tutorials share one CDK stack for `gatewaylabproject`. When cleanup removes the last resource from `agentcore/agentcore.json`, `agentcore deploy --yes` deletes that whole stack; `--yes` confirms the deletion.

Delete the Cognito stack (if no longer needed by other tutorials):

```bash
aws cloudformation delete-stack --stack-name $COGNITO_STACK_NAME
```

## Documentation

- [AgentCore gateway Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html)
- [AgentCore identity](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity-authentication.html)
- [identity Provider Setup](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity-idps.html)
