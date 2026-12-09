# OAuth + JWT Auth (Inbound + Outbound)

| Information         | Details                                                                  |
|:--------------------|:-------------------------------------------------------------------------|
| Tutorial type       | Advanced Example                                                         |
| Agent type          | Order management assistant                                               |
| Agentic Framework   | None (direct boto3 + requests)                                           |
| LLM model           | Anthropic Claude Haiku 4.5                                               |
| Tutorial components | AgentCore harness — CUSTOM_JWT inbound auth, OAuth2 outbound auth        |
| Example complexity  | Advanced                                                                 |

## Overview

Production agents need both inbound authentication (who can call your agent) and outbound
authentication (how the agent calls tools). This tutorial provisions two Cognito pools,
an AgentCore gateway, and a Lambda function, then demonstrates the full auth chain:
caller presents JWT → harness validates it → agent calls gateway with M2M token.

## Architecture

![Architecture](images/architecture.jpg)

```
User
  │
  │ Bearer token (User Auth Pool JWT)
  ▼
Harness  ──── CUSTOM_JWT inbound auth ────► Cognito User Pool
  │                                         validates JWT
  │
  │ agent decides to call a tool
  ▼
Harness  ──── outboundAuth.oauth ──────────► Cognito M2M Pool
  │                                          client_credentials grant
  │ M2M token
  ▼
Gateway  ──── CUSTOM_JWT + allowed scopes ─► validates M2M token
  │
  ▼
Lambda function (order management tools)
  │
  ▼
Response flows back to user
```

Three auth mechanisms, zero secrets in the invoke call. The harness handles all token
exchange automatically from the `outboundAuth.oauth` configuration.

## Required IAM Permissions

Unlike the other samples in this folder, this one provisions Cognito, Lambda and IAM
resources as well as AgentCore ones, so the identity you run it as needs a broader set of
permissions. Running under a restricted role (an EC2 instance profile, a CI role) commonly
fails at Step 1a with `AccessDeniedException` on `cognito-idp:ListUserPools` — the first
call the script makes, used to detect an already-existing pool so re-runs are idempotent.

| Service | Actions |
|:--------|:--------|
| `cognito-idp` | `ListUserPools`, `CreateUserPool`, `DeleteUserPool`, `DescribeUserPool`, `ListUserPoolClients`, `CreateUserPoolClient`, `DescribeUserPoolClient`, `CreateResourceServer`, `CreateUserPoolDomain`, `DeleteUserPoolDomain`, `AdminCreateUser`, `AdminSetUserPassword`, `InitiateAuth` |
| `lambda` | `CreateFunction`, `GetFunction`, `DeleteFunction` |
| `iam` | `CreateRole`, `GetRole`, `DeleteRole`, `CreatePolicy`, `DeletePolicy`, `AttachRolePolicy`, `DetachRolePolicy`, `ListAttachedRolePolicies`, `ListPolicyVersions`, `CreatePolicyVersion`, `DeletePolicyVersion` |
| `bedrock-agentcore-control` | `CreateHarness`, `GetHarness`, `ListHarnesses`, `DeleteHarness`, `CreateGateway`, `GetGateway`, `ListGateways`, `DeleteGateway`, `CreateGatewayTarget`, `GetGatewayTarget`, `ListGatewayTargets`, `DeleteGatewayTarget`, `CreateOauth2CredentialProvider`, `GetOauth2CredentialProvider`, `DeleteOauth2CredentialProvider` |
| `sts` | `GetCallerIdentity` |

## Infrastructure Setup

The script provisions resources via helper functions in `utils/setup_helpers.py`. All helpers
are idempotent — safe to re-run:

| Helper | What it creates |
|:-------|:----------------|
| `create_user_auth_pool` | Cognito User Auth Pool — user pool, app client (`USER_PASSWORD_AUTH`), test user |
| `create_m2m_pool` | Cognito M2M Pool — user pool, resource server + scope, domain, app client (`client_credentials`) |
| `create_credential_provider` | OAuth2 credential provider in AgentCore identity pointing to M2M Pool |
| `deploy_lambda` | IAM role + Lambda function from `utils/lambda_function_code.py` |
| `create_gateway_with_lambda_target` | gateway (`CUSTOM_JWT` → M2M Pool) + Lambda target (`GATEWAY_IAM_ROLE`) |
| `create_harness_execution_role` | IAM role with Bedrock, gateway, Token Vault, CloudWatch, X-Ray permissions |

## Sample Prompts

**Prompt**: "Look up order ORD-001 and tell me its status."
**Expected Behavior**: Agent calls `get_order` tool via gateway with M2M token, returns order details.

**Prompt**: "Update order ORD-002 status to 'shipped'."
**Expected Behavior**: Agent calls `update_order_status` tool, confirms the update.

**Prompt**: "Check all three orders (ORD-001, ORD-002, ORD-003) and summarize their statuses."
**Expected Behavior**: Agent makes three tool calls, provides a summary table.

**Prompt**: "What orders are currently processing?"
**Expected Behavior**: Agent calls `get_order` for all known orders, filters and reports processing ones.

## Key Concepts

**CUSTOM_JWT inbound auth**: The harness validates every caller's bearer token against the configured OIDC discovery URL. Unauthorized callers receive a 401 before reaching the agent.

**outboundAuth.oauth**: The harness fetches an M2M token from the credential provider on every tool call. Your code never handles M2M credentials directly.

**Credential providers**: Registered once with `create_oauth2_credential_provider`. The harness references the provider ARN — no secrets in the harness config or invoke call.

**Event stream parsing**: This script calls the HTTPS endpoint directly (boto3 doesn't support bearer-token invocation for harness). The response is a binary event-stream that requires JSON extraction.

## Troubleshooting

### Issue: `HARNESS_USER_NAME` or `HARNESS_USER_PASS` not set
**Solution**: Export both environment variables before running:
```bash
export HARNESS_USER_NAME="testuser"
export HARNESS_USER_PASS="TestPassword123!"
```

### Issue: Cognito `USER_PASSWORD_AUTH` returns `NotAuthorizedException`
**Solution**: Verify the user was created successfully (`admin_create_user`) and password was set permanently (`admin_set_user_password`). Re-run `create_user_auth_pool` — it's idempotent.

### Issue: HTTP 403 when invoking harness
**Solution**: The bearer token may be expired. Re-authenticate with `cognito.initiate_auth` to get a fresh token.

### Issue: `AccessDeniedException` on `cognito-idp:ListUserPools` at Step 1a
**Solution**: The identity running the script cannot list Cognito pools. This is the very
first API call, so the script fails before creating anything. Add the permissions in
[Required IAM Permissions](#required-iam-permissions) — a restricted EC2 instance role or CI
role usually will not have them by default.

### Issue: `AccessDeniedException` on `bedrock-agentcore:ListEvents` during invoke
**Solution**: Creating a harness auto-provisions a managed memory (`harness_<name>_*`), and
the first invoke reads it. The execution role therefore needs the memory and event actions —
see the `Memory` and `MemoryAccountScoped` statements in `create_harness_execution_role`.
Note that `CreateMemory` and `ListMemories` are account-scoped and must be granted on `"*"`;
granting them on `memory/*` evaluates to an implicit deny.

### Issue: The run prints the "What just happened?" summary but no order details
**Solution**: You are on a version of this sample from before the stream errors were
surfaced. `InvokeHarness` returns HTTP 200 and then reports agent-side failures as error
frames *inside* the event stream, so a run that failed could still print the success summary.
The script now raises on those frames instead.

## AgentCore CLI

The CLI supports both inbound JWT auth and outbound OAuth2 credential providers via the CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
agentcore create --name myauthagent
cd myauthagent
# Inbound: accept JWTs from your identity provider (replace the discovery URL and client ID)
agentcore add harness --name myauthagent \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration '{"customJwtAuthorizer":{"discoveryUrl":"https://cognito-idp.<region>.amazonaws.com/<user-pool-id>/.well-known/openid-configuration","allowedClients":["<client-id>"]}}'
# Outbound: an OAuth2 credential provider. `--client-secret -` reads the secret from stdin
# (`file://path` reads it from a file); inline values are rejected, so it stays out of shell history.
# `read -rs` prompts without echoing the secret.
printf 'OAuth client secret (hidden): '; read -rs SECRET; printf '\n'
printf '%s' "$SECRET" | agentcore add credentials oauth --name myoauthprovider \
  --client-id "<client-id>" \
  --discovery-url "https://cognito-idp.<region>.amazonaws.com/<user-pool-id>/.well-known/openid-configuration" \
  --client-secret -
unset SECRET
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

After the first deploy, the provider's ARN is recorded in `agentcore/.cli/deployed-state.json`. Reference it from a tool in `app/myauthagent/harness.yaml` (for example a gateway tool's `outboundAuth.oauth.providerArn`) and deploy again. To deploy:

```bash
agentcore deploy
```

To invoke a JWT-protected harness, pass the bearer token on stdin or from a file so it does not appear in your shell history:

```bash
printf '%s' "$JWT" | agentcore invoke --harness myauthagent \
  --bearer-token - --prompt "Hello"
```

For programmatic control (as in this tutorial), use the boto3 SDK directly with a pre-fetched bearer token.

## Clean Up

Clean up with the same path you used to create the resources.

### CLI project (`myauthagent`)

Run these from the `myauthagent` project directory that created the resources. They remove only this project's harness and OAuth credential:

```bash
cd myauthagent
agentcore remove harness --name myauthagent
agentcore remove credential --name myoauthprovider
agentcore deploy --yes
```

> **Warning:** once nothing is left in the project, `agentcore deploy --yes` deletes the project's CloudFormation stack and the credential providers it deployed. Run it only in the project you want to tear down.

### Python/boto3 helper (`harness-oauth-demo`)

If you ran `oauth_gateway.py` (see below) with `--skip-cleanup`, remove what it created:

```python
from utils.setup_helpers import cleanup_all
cleanup_all(REGION, "harness-oauth-demo")
```

The `cleanup_all` function deletes all resources in reverse order: harness, gateway, Lambda, IAM roles, both Cognito pools.

## Running the Python Scripts

```bash
pip install -r ../../requirements.txt
```

`requests` is already listed in that file — this sample calls the harness invoke endpoint
over HTTPS directly, because boto3 does not support bearer-token invocation.

```bash
export HARNESS_USER_NAME="testuser"
export HARNESS_USER_PASS="TestPassword123!"
python oauth_gateway.py

# Keep resources for exploration
python oauth_gateway.py --skip-cleanup
```
