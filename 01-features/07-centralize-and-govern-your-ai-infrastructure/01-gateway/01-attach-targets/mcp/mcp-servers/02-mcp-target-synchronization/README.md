# Synchronizing MCP server capabilities with AgentCore gateway

## Overview

Tool, prompt, and resource definitions on an MCP server change over time. AgentCore gateway has three mechanisms for keeping its catalog in sync with what each MCP server target actually exposes:

1. **Explicit synchronization** — call `SynchronizeGatewayTargets` on demand after the upstream MCP server changes. 2. **Implicit synchronization** — `CreateGatewayTarget` and `UpdateGatewayTarget` always re-read the upstream server's catalog as part of the operation. 3. **Dynamic listing** (`listingMode='DYNAMIC'`) — gateway forwards every list request (`tools/list`, `prompts/list`, `resources/list`, `resources/templates/list`) to the MCP server, so no synchronization is ever required.

> **How (1) and (2) relate to (3).** Explicit and implicit synchronization are both **control-plane operations on `listingMode='DEFAULT'` targets** — i.e. they populate the AgentCore gateway _cache_ that DEFAULT-mode list calls will be answered from. `CreateGatewayTarget` is the very first cache fill (implicit at create time); `UpdateGatewayTarget` refills it as a side effect of every update; `SynchronizeGatewayTargets` is the on-demand refill in between. DYNAMIC-mode targets are not cached during create or update operations.

## Workshop roadmap

| Step  | What you do |
| ----- | --- |
| **1** | Set up the notebook environment (env vars, utilities, logging). |
| **2** | Create the AgentCore gateway: Cognito inbound auth, IAM role, then the gateway itself. |
| **3** | Deploy the initial FastMCP server (just `getOrder` + `updateOrder` for now) to AgentCore runtime. |
| **4** | Wire that MCP Server in as a gateway target (outbound OAuth, target creation, inbound token, `GatewayMCPClient` helper). |
| **5** | Demonstrate **explicit synchronization** — add a tool, redeploy, observe the gateway catalog stays stale until `SynchronizeGatewayTargets` runs. |
| **6** | Demonstrate **implicit synchronization** — add another tool, redeploy, then call `UpdateGatewayTarget` and watch the catalog refresh as a side effect. |
| **7** | Demonstrate **dynamic listing** — create a second target with `listingMode='DYNAMIC'`, and compare cached vs live across list tools operations. |
| **8** | Clean up. |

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
> All commands in this tutorial run from the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory. Navigate there before proceeding.

### Step 1 (optional): Deploy Amazon Cognito

> [!NOTE]
> Amazon Cognito is **not required** for AgentCore gateway. This tutorial uses it to keep the focus on gateway patterns. For your enterprise workloads, you can configure any OAuth 2.0 compliant identity provider (e.g., Entra ID, Auth0, Okta). See the [Optional Setup guide](../../../../00-optional-setup/) for full details.

If you haven't deployed the Cognito stack yet, follow the instructions in [00-optional-setup](../../../../00-optional-setup/).

Once deployed, capture the outputs into environment variables:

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
```

### Step 2: Register MCP Server (AgentCore CLI)

The MCP server code is at [`gatewaylabproject/app/labsync/main.py`](../../../../gatewaylabproject/app/labsync/main.py). The sync demos in Steps 5 and 6 work by _adding_ tools to this file and watching when the gateway notices. Start small: just two tools.

CLI v1 names a runtime after its code folder under `app/`, so this runtime is `labsync`. `agentcore add runtime` keeps the existing code and only adds `README.md`/`AGENTS.md` notes where they are missing. The entrypoint stays `main.py`.

From the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory:

```bash
export RUNTIME_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"],"allowedScopes":["api/mcp"]}}' \
  "$DISCOVERY_URL" "$MCP_CLIENT_ID")

agentcore add runtime \
  --name labsync \
  --language python \
  --protocol MCP \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER"

# app/labsync/pyproject.toml does not include aws-opentelemetry-distro, so turn off the
# opentelemetry-instrument wrapper the CDK adds to the entrypoint by default.
# CLI 1.3.0 has no flag for this, so set instrumentation.enableOtel in agentcore.json.
python3 -c '
import json, sys
path = "agentcore/agentcore.json"
spec = json.load(open(path))
next(r for r in spec["runtimes"] if r["name"] == sys.argv[1])["instrumentation"] = {"enableOtel": False}
with open(path, "w") as f:
    json.dump(spec, f, indent=2)
' labsync
```

Register the OAuth credential provider the gateway uses for outbound auth to this MCP server. The client secret is read from stdin, so it never appears on the command line; the CLI keeps it in the gitignored `agentcore/.env.local` and stores it in AgentCore Identity on deploy.

```bash
printf '%s' "$MCP_CLIENT_SECRET" | agentcore add credentials oauth \
  --name labsync-oauth \
  --discovery-url $DISCOVERY_URL \
  --client-id $MCP_CLIENT_ID \
  --client-secret -
```

### Step 3: Create AgentCore gateway (AgentCore CLI)

> [!IMPORTANT]
> This tutorial creates the gateway without semantic search (`agentcore add gateway` leaves it off unless you pass `--enable-semantic-search`) because `listingMode='DYNAMIC'` targets (Step 7) are not supported on gateways with semantic search enabled.

The gateway accepts tokens issued to the gateway client. The demo script fetches these tokens from Cognito itself, so the gateway client secret is not stored in the project.

```bash
export GATEWAY_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"]}}' \
  "$DISCOVERY_URL" "$GATEWAY_CLIENT_ID")

agentcore add gateway \
  --name sync-gateway \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$GATEWAY_AUTHORIZER" \
  --exception-level debug
```

### Step 4: Deploy MCP Server and gateway (AgentCore CLI)

```bash
agentcore deploy
```

Capture the MCP server URL, gateway ID, and gateway URL:

```bash
export MCP_SERVER_URL=$(agentcore status --json | python3 -c "
import sys, json, urllib.parse
data = json.load(sys.stdin)
arn = next(r['arn'] for r in data['resources'] if r['resourceType'] == 'runtime' and r['name'] == 'labsync')
# Commercial AWS Regions only (amazonaws.com); China Regions use amazonaws.com.cn.
print('https://bedrock-agentcore.' + data['region'] + '.amazonaws.com/runtimes/' + urllib.parse.quote(arn, safe='') + '/invocations')
")

export GATEWAY_ID=$(agentcore status --json | python3 -c "
import sys, json
data = json.load(sys.stdin)
print(next(r['arn'] for r in data['resources'] if r['resourceType'] == 'gateway' and r['name'] == 'sync-gateway').split('/')[-1])
")

export GATEWAY_URL=$(aws bedrock-agentcore-control get-gateway \
  --gateway-identifier $GATEWAY_ID \
  --query 'gatewayUrl' --output text)/mcp

echo "MCP Server URL: $MCP_SERVER_URL"
echo "gateway ID:     $GATEWAY_ID"
echo "gateway URL:    $GATEWAY_URL"
```

### Step 5: Create gateway Target (AgentCore CLI)

```bash
agentcore add gateway-target \
  --name sync-mcp-server-target \
  --gateway sync-gateway \
  --endpoint $MCP_SERVER_URL \
  --outbound-auth oauth \
  --credential-name labsync-oauth \
  --scope api/mcp
```

### Step 6: Deploy gateway Target (AgentCore CLI)

```bash
agentcore deploy
agentcore status
```

Capture the target ID (needed for the sync demos):

```bash
export TARGET_ID=$(aws bedrock-agentcore-control list-gateway-targets \
  --gateway-identifier $GATEWAY_ID \
  --query 'items[?name==`sync-mcp-server-target`].targetId' --output text)
echo "Target ID: $TARGET_ID"
```

## Demo

> [!TIP]
> Instead of running these scripts, you can use the [AgentCore gateway MCP Inspector](../../../../05-community/gateway-mcp-inspector/) to explore tools interactively.

## Step 5: Explicit synchronization with `SynchronizeGatewayTargets`

### Step 5.1: Background

`SynchronizeGatewayTargets` is a **control-plane operation that refills the catalog cache for `listingMode='DEFAULT'` targets** — gateway opens a session with the MCP server, retrieves and processes its catalog (tools, prompts, resources, resource templates), prefixes tool/prompt names with the target name to prevent collisions, and updates its persistent index.

Because this populates a _cache_, it only matters for DEFAULT-mode targets. DYNAMIC-mode targets never read from the cache, so calling `SynchronizeGatewayTargets` on them is unnecessary.

Below we switch the MCP server entrypoint to [`main1.py`](../../../../gatewaylabproject/app/labsync/main1.py) which adds a new tool (`cancelOrder`), redeploy, observe that the gateway's tool list still doesn't include it (the cache is stale), then call `SynchronizeGatewayTargets` and watch the new tool appear.

![Diagram](../images/mcp-server-target-explicit-sync.png)

### Step 5.2: Update the MCP server (add `cancelOrder`)

The updated server code is at [`gatewaylabproject/app/labsync/main1.py`](../../../../gatewaylabproject/app/labsync/main1.py). Switch the entrypoint and redeploy:

```bash
python3 -c "
import json
with open('agentcore/agentcore.json', 'r') as f:
    data = json.load(f)
for rt in data.get('runtimes', []):
    if rt.get('name') == 'labsync':
        rt['entrypoint'] = 'main1.py'
        break
with open('agentcore/agentcore.json', 'w') as f:
    json.dump(data, f, indent=2)
print('Updated entrypoint to main1.py')
"

agentcore deploy
```

### Step 5.3: Verify tools are stale, then sync

> [!TIP]
> Instead of running these scripts, you can use the [AgentCore gateway MCP Inspector](../../../../05-community/gateway-mcp-inspector/) to explore tools interactively.

![demo1](./images/demo1.gif)

From the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory, install Python dependencies (first time only):

```bash
uv sync
```

List tools — the new `cancelOrder` should NOT appear yet (cache is stale):

```bash
uv run python scripts/sync/demo.py list-tools
```

Run explicit sync — calls `SynchronizeGatewayTargets`, waits, then lists tools again:

```bash
uv run python scripts/sync/demo.py explicit-sync
```

![demo2](./images/demo2.gif)

## Step 6: Implicit synchronization with `UpdateGatewayTarget`

### Step 6.1: Background

`CreateGatewayTarget` and `UpdateGatewayTarget` are also **control-plane operations on `listingMode='DEFAULT'` targets**, and they perform the same catalog refill as `SynchronizeGatewayTargets` — just bundled into the same call as the create/update. `CreateGatewayTarget` is the very first cache fill for a new target; `UpdateGatewayTarget` refills it as an automatic side effect of every update. No separate sync call is needed afterwards.

Like explicit sync, this only matters for DEFAULT-mode targets. DYNAMIC targets don't have a cache to fill.

Below we switch the entrypoint to [`main2.py`](../../../../gatewaylabproject/app/labsync/main2.py) which adds `deleteOrder`, redeploy, then update the gateway target's description with `UpdateGatewayTarget`. The catalog refresh happens implicitly as a side effect of that update.

![Diagram](../images/mcp-server-target-implicit-sync.png)

### Step 6.2: Update the MCP server and target description

The updated server code is at [`gatewaylabproject/app/labsync/main2.py`](../../../../gatewaylabproject/app/labsync/main2.py). Switch the entrypoint to `main2.py` and deploy:

```bash
python3 -c "
import json
with open('agentcore/agentcore.json', 'r') as f:
    data = json.load(f)
for rt in data.get('runtimes', []):
    if rt.get('name') == 'labsync':
        rt['entrypoint'] = 'main2.py'
        break
with open('agentcore/agentcore.json', 'w') as f:
    json.dump(data, f, indent=2)
print('Updated entrypoint to main2.py')
"

agentcore deploy
```

The CLI project schema has no gateway target description, so the demo script calls `UpdateGatewayTarget` directly. It keeps the target's configuration and credential provider and only sets a new description; the update re-reads the MCP server catalog:

```bash
uv run python scripts/sync/demo.py implicit-sync
```

> [!NOTE]
> The new description exists only in AgentCore, not in `agentcore/agentcore.json`. A later `agentcore deploy` that changes this target replaces it with the project's configuration.

### Step 6.3: Verify the catalog refreshed

List tools — `deleteOrder` should now appear (the target update triggered an implicit sync):

```bash
uv run python scripts/sync/demo.py list-tools
```

![demo3](./images/demo3.gif)

## Step 7: Dynamic listing with `listingMode='DYNAMIC'`

### Step 7.1: Background — DEFAULT vs DYNAMIC

By default, AgentCore gateway _caches_ the capabilities (tools, prompts, resources, resource templates) it discovered when the target was created, updated, or last synchronized. With `listingMode='DEFAULT'`, the four MCP list operations are answered from gateway's catalog **without invoking the upstream MCP server**. Fast and resilient, but stale until the next sync.

With `listingMode='DYNAMIC'`, every list request is forwarded to the upstream MCP server, and no synchronization is ever required.

A few things to note:

- DYNAMIC mode is **not interoperable with semantic search** (`x_amz_bedrock_agentcore_search`) or with outbound three-legged OAuth (3LO).
- DYNAMIC mode applies uniformly across all four primitive types — tools, prompts, resources, and resource templates.

### Step 7.2: Extend the MCP server with prompts, resources, and a resource template

To demonstrate DEFAULT vs DYNAMIC for **all four** list operations, the upstream MCP server needs to expose all four primitive types. Switch the entrypoint to [`main3.py`](../../../../gatewaylabproject/app/labsync/main3.py) which adds prompts and resources alongside the existing tools, and adds a fresh tool `archiveOrder` so the cached/live contrast is visible on the tools axis too.

From the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory:

```bash
python3 -c "
import json
with open('agentcore/agentcore.json', 'r') as f:
    data = json.load(f)
for rt in data.get('runtimes', []):
    if rt.get('name') == 'labsync':
        rt['entrypoint'] = 'main3.py'
        break
with open('agentcore/agentcore.json', 'w') as f:
    json.dump(data, f, indent=2)
print('Updated entrypoint to main3.py')
"

agentcore deploy
```

### Step 7.3: Create a DYNAMIC gateway target (boto3)

Rather than mutate the existing target (which uses the default `listingMode='DEFAULT'`), create a _separate_ target so both modes coexist on the same gateway and can be compared side-by-side. Both targets point at the same upstream MCP server URL, but they will report different capabilities depending on whether they read from a cache or from the live server.

> [!NOTE]
> The AgentCore CLI does not yet support `listingMode`. This step uses a boto3 script that copies the DEFAULT target's MCP server endpoint and OAuth credential provider into a new `sync-mcp-server-target-dynamic` target with `listingMode='DYNAMIC'`. This target is not part of the CLI project, so the Cleanup section deletes it with the same script.

From the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory:

```bash
uv run python scripts/sync/demo.py create-dynamic-target
```

### Step 7.4: Side-by-side list tools

Both targets point at the same MCP server URL. The DEFAULT target's catalog is whatever was last synced. The DYNAMIC target fetches live on every list call.

> **Pagination is per-target.** When multiple targets are attached, `tools/list` returns **one target's tools per page**, with a `nextCursor` for the next target.

```bash
uv run python scripts/sync/demo.py list-all
```

![demo4](./images/demo4.gif)

### Step 7.6: DEFAULT vs DYNAMIC summary

| Aspect                                                                     | DEFAULT                   | DYNAMIC                      |
| -------------------------------------------------------------------------- | ------------------------- | ---------------------------- |
| `tools/list`, `prompts/list`, `resources/list`, `resources/templates/list` | served from gateway cache | forwarded to MCP server live |
| `tools/call`, `prompts/get`, `resources/read`                              | live to MCP server        | live to MCP server           |
| Requires `SynchronizeGatewayTargets` after capability changes              | yes                       | no                           |
| Compatible with semantic search (`x_amz_bedrock_agentcore_search`)         | yes                       | no                           |
| Compatible with outbound 3LO OAuth                                         | yes                       | no                           |

## Cleanup

> [!IMPORTANT]
> Clean up this tutorial before starting another. Leftover resources can cause conflicts with other tutorials.

From the [`gatewaylabproject/`](../../../../gatewaylabproject/) directory, remove resources in reverse order:

```bash
uv run python scripts/sync/demo.py delete-dynamic-target

agentcore remove gateway-target --name sync-mcp-server-target --gateway sync-gateway
agentcore remove gateway --name sync-gateway
agentcore remove runtime --name labsync
agentcore remove credential --name labsync-oauth
```

Deploy to apply all removals. The deploy also deletes the `labsync-oauth` credential provider from AgentCore Identity:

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
- [Synchronize gateway Targets](https://docs.aws.amazon.com/bedrock-agentcore-control/latest/APIReference/API_SynchronizeGatewayTargets.html)
