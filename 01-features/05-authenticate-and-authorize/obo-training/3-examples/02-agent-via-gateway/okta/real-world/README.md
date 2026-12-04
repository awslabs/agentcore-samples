# Real-World Example — User → Frontend → Agent on Runtime → Gateway → Mock API (Okta)

A production-shaped deployment of Use Case 2 (Okta flavor): **two OBO exchanges in one chain**, both using Okta's RFC 8693 Token Exchange grant, with user identity preserved end-to-end.

```
👤 User
  ↓ sign-in (Auth Code + PKCE via authlib)
🖥️  FastAPI BFF
  ↓ Bearer T_user
🤖 Strands agent on AgentCore Runtime
  ↓ OBO #1 (Token Exchange) → T_gateway
🛡  AgentCore Gateway  (OpenAPI target → mock downstream)
  ↓ OBO #2 (Token Exchange) → T_downstream  (transparent — no agent code involved)
🎯 httpbin.org/anything (mock downstream API, echoes the request back)
```

## How to use this tutorial

1. **`README.md`** (this file) — the setup checklist. Follow Prerequisites and Quick Start to get the stack deployed and the frontend running.
2. **[`ARCHITECTURE.md`](./ARCHITECTURE.md)** — design rationale, the three Okta apps, the two credential providers, the request lifecycle, the three tokens decoded.
3. **[`LEARNING_GUIDE.md`](./LEARNING_GUIDE.md)** — six chapters you walk through *after* the stack is running, focused on observing the two-OBO mechanics in the logs and tokens.

## Prerequisites

### Tooling

| Tool | Minimum version | Install |
|---|---|---|
| **Python** | 3.10+ | Your package manager |
| **Node.js** | 20.12+ | `brew install node` / nvm / mise |
| **AWS CLI v2** | 2.x | [docs](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |
| **AgentCore CLI** (`@aws/agentcore`) | 1.3.0+ (1.x) | `npm install -g @aws/agentcore@^1.3.0` |
| **uv** | any | [docs](https://docs.astral.sh/uv/getting-started/installation/) — the CLI runs `uv` to package the CodeZip runtime; `agentcore deploy` fails with `uv is required` without it |

> If you have the deprecated `bedrock-agentcore-starter-toolkit` Python CLI installed, uninstall it first — it shadows the Node CLI, and `agentcore --version` will not print a 1.x version.

> This example targets AgentCore CLI **v1** (1.3.0 or later). The v0 flags it used to document (`agentcore create --framework … --defaults`, `agentcore validate`, `-y`) no longer exist. The CLI deploys through CDK itself, so no separate `aws-cdk` install is needed.

#### Pre-flight version check

```bash
python3 --version                       # 3.10+
node --version                          # v20.12+
aws --version                           # 2.x
uv --version                            # any
agentcore --version                     # 1.3.0+ (1.x)
```

### AWS permissions on YOUR caller

- **CloudFormation** — `cloudformation:*` on `CDKToolkit` and `AgentCore-<AGENT_RUNTIME_NAME>-default`.
- **IAM** — `iam:CreateRole`, `iam:GetRole`, `iam:PutRolePolicy` (deploy/02_create_gateway.py auto-creates the Gateway service role), plus the standard role management the AgentCore CLI needs for the agent's execution role.
- **S3 + ECR** — CDK staging.
- **Bedrock** — `bedrock:InvokeModel*` on Claude Sonnet 4.5 (default model).
- **AgentCore control plane** — `bedrock-agentcore-control:*` on workloads, credential providers, gateways, gateway targets.
- **STS** — `sts:GetCallerIdentity`.

For a personal dev account, `AdministratorAccess` covers everything.

### Bedrock model access

In the **Bedrock console** in your region → **Model access** → request access to Claude Sonnet 4.5 (`us.anthropic.claude-sonnet-4-5-...`). Console toggle separate from IAM.

### CDK bootstrap

`agentcore deploy` checks for the CDK bootstrap stack (`CDKToolkit`) and creates it if it is missing, so there is no separate bootstrap step.

### AWS credentials — one source, verified

`agentcore deploy` deploys through CDK and fails cryptically if both `AWS_PROFILE` and `AWS_ACCESS_KEY_ID` are set. Pick exactly one source, then verify:

```bash
# Option A: profile
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
export AWS_PROFILE=your-profile

# Option B: static/temporary keys
unset AWS_PROFILE
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_SESSION_TOKEN=...

aws sts get-caller-identity   # must succeed in the same shell you'll run agentcore from
```

If you're on SSO and temp creds have expired: `aws sso login --profile "$AWS_PROFILE"`.

### Gateway service role

The Gateway needs an IAM role it can assume to call AgentCore Identity for OBO #2 and to read the credential provider's secret from Secrets Manager. **`deploy/02_create_gateway.py` creates this role for you** if one doesn't already exist under the conventional name `AmazonBedrockAgentCoreGatewayRole-<GATEWAY_NAME>`. Override via `GATEWAY_SERVICE_ROLE_ARN` in `.env` if you bring your own.

### Okta access

- An Okta tenant where you can register apps and edit authorization server access policies.
- A test user in your tenant.
- For the automated setup path: an **Okta API token** (Super Admin or Org Admin), created at Okta admin → Security → API → Tokens → Create Token. This is only needed by `00_create_okta_apps.py`; not at runtime.

Details in [`IDP_SETUP.md`](./IDP_SETUP.md).

## Quick start

### 1. Complete IdP setup

Follow [`IDP_SETUP.md`](./IDP_SETUP.md). Two paths, you pick:

- **Automated** (~30 seconds): set `OKTA_DOMAIN` and `OKTA_ADMIN_TOKEN` in `.env`, then run `python deploy/00_create_okta_apps.py`. Creates 3 app registrations (Frontend Web App, Agent API Services, Gateway API Services) + 3 custom scopes on the default auth server + 3 access policies + client secrets. Writes `.env`.
- **Manual** (~15 minutes): click through the Okta admin console. See `IDP_SETUP.md` → "Manual path".

Either way, by the end you have a populated `.env` with three client IDs, three secrets, and three scope values.

### 2. Configure `.env`

If you used the automated path, `.env` is already populated — skip ahead.

If you took the manual path:

```bash
cd 01-features/05-authenticate-and-authorize/obo-training/3-examples/02-agent-via-gateway/okta/real-world
cp config.example.env .env
# Fill in every placeholder
```

### 3. Install Python tooling and pre-flight the environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# AgentCore CLI v1 (1.3.0 or later 1.x)
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Pre-flight — every line should pass before you move on:

```bash
python -c "import boto3; assert tuple(int(x) for x in boto3.__version__.split('.')[:3]) >= (1,43,2), boto3.__version__; print('boto3', boto3.__version__)"
uv --version          # any
agentcore --version   # 1.3.0+ (1.x)
env | grep '^AWS_'    # confirm only ONE of AWS_PROFILE or AWS_ACCESS_KEY set
aws sts get-caller-identity
```

### 4. Create AgentCore Identity resources (workload + 2 credential providers)

```bash
python deploy/01_create_providers.py
```

Preflights the Okta discovery URL, creates the agent's workload identity, and creates two CustomOauth2 credential providers configured for RFC 8693 Token Exchange (with `actorTokenContent: NONE` — no separate actor JWT, client credentials identify the actor).

### 5. Create the Gateway and its OpenAPI target

```bash
python deploy/02_create_gateway.py
```

Does three things:

1. **Auto-creates the Gateway service role** (`AmazonBedrockAgentCoreGatewayRole-<GATEWAY_NAME>`). Skipped if `GATEWAY_SERVICE_ROLE_ARN` is set or a role by that name already exists.
2. Creates the Gateway with inbound `customJWTAuthorizer` against Okta (allowedAudience = OKTA_AUDIENCE).
3. Creates one OpenAPI target backed by `gateway/downstream_openapi.json` with outbound OBO using the gateway-actor credential provider.

Writes `GATEWAY_MCP_URL` and `GATEWAY_SERVICE_ROLE_ARN` back into `.env`.

The Gateway is created with boto3 rather than `agentcore add gateway`: a CLI v1 Gateway target's outbound auth can only name a credential declared in the CLI project, and has no field for the `grantType: TOKEN_EXCHANGE` and `customParameters` that OBO #2 needs on the gateway-actor provider from step 4. Keeping the script keeps the Gateway's inbound authorizer and outbound OBO configuration exactly as before.

### 6. Scaffold the agent project (AgentCore CLI — non-interactive)

Run from inside `real-world/`:

```bash
[ -f ./config.example.env ] && [ -d ./deploy ] && [ -d ./frontend ] && [ -d ./agent ] && [ -d ./gateway ] \
  || { echo "✗ Not in real-world/. cd into obo-training/3-examples/02-agent-via-gateway/okta/real-world/ first."; return 1 2>/dev/null || exit 1; }

set -a && source .env && set +a && \
agentcore create --name "$AGENT_RUNTIME_NAME" --skip-git
```

This creates an empty CLI v1 project in `$AGENT_RUNTIME_NAME/` (next to `gateway/`). The runtime itself is added in step 8. `--skip-git` keeps the CLI from starting a nested Git repository inside your clone; the folder is ignored by this example's `.gitignore`. The project's own `.gitignore`, written by `agentcore create`, re-includes `agentcore/.cli/deployed-state.json` (your account ID and resource ARNs); delete that line if you ever move the project into a repository of its own.

### 7. Copy the OBO-aware agent code into the scaffolded project

```bash
# Still in real-world/
mkdir -p "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"
cp agent/agent.py "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"/main.py
cp agent/pyproject.toml "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"/
cd "$AGENT_RUNTIME_NAME"
```

`agent/pyproject.toml` declares the agent's dependencies (Strands, the MCP client, `bedrock-agentcore`, boto3, and `aws-opentelemetry-distro`); the CodeZip build installs from it.

### 8. Add the runtime with inbound JWT, then patch in the env vars

```bash
# From inside $AGENT_RUNTIME_NAME/
agentcore add runtime \
  --name "$AGENT_RUNTIME_NAME" \
  --language python \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$(python ../deploy/03_patch_agentcore_json.py --print-authorizer)" \
  --request-header-allowlist Authorization
python ../deploy/03_patch_agentcore_json.py
```

`agentcore add runtime` registers the code you copied in step 7 (it keeps your `main.py` and `pyproject.toml`) with the inbound authorizer that `--print-authorizer` builds from `.env`. The patch script then writes the runtime's environment variables and re-asserts the same authorizer and header allowlist. Together they set:

- `requestHeaderAllowlist: ["Authorization"]` — the JWT reaches the agent handler.
- `authorizerType: "CUSTOM_JWT"` with Okta's OIDC discovery URL and `allowedAudience = [OKTA_AUDIENCE]`.
- `envVars` array — `AGENT_WORKLOAD_NAME`, `AGENT_OBO_PROVIDER_NAME`, `GATEWAY_SCOPE`, `GATEWAY_MCP_URL`, `OKTA_AUDIENCE`, `AWS_REGION`.

### 9. Fill in your AWS deployment target

```bash
# From inside $AGENT_RUNTIME_NAME/
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REGION=${AWS_REGION:-us-west-2}

cat > agentcore/aws-targets.json <<EOF
[{ "name": "default", "account": "$ACCOUNT_ID", "region": "$REGION" }]
EOF
```

### 10. Deploy the agent

```bash
agentcore deploy
```

The first deploy in a new account/region also creates the CDK bootstrap stack. `agentcore build` runs the same synth and packaging offline if you want to check the project before deploying.

### 11. Grant the agent's execution role IAM permissions for OBO #1

```bash
# Still from inside $AGENT_RUNTIME_NAME/
python ../deploy/04_grant_agent_iam_permissions.py
```

Attaches the inline OBO policy (`GetWorkloadAccessTokenForJWT`, `GetResourceOauth2Token`, `secretsmanager:GetSecretValue`) to the auto-created execution role.

### 11b. Set log retention and confirm observability config

```bash
# From real-world/ (one level up)
cd ..
python deploy/05_enable_observability.py            # 30-day retention
```

Prints a quick-reference for `agentcore logs runtime` and `agentcore traces runtime`, and links to the one-time CloudWatch console toggle for **Application Signals** (needed for `agentcore traces runtime`). Log queries (`--query`) need no extra setup. `--level warn` there is a warning-only filter (CLI 1.3 matches the literal text `WARN`, so `ERROR` records are dropped); the script prints `--query '?ERROR ?WARN'` to show both levels.

### 12. Set the invoke URL

This step runs from inside `$AGENT_RUNTIME_NAME/`. If you're already inside it from step 11, skip the `cd`. Otherwise:

```bash
cd "$AGENT_RUNTIME_NAME"   # from real-world/
```

The snippet below reads the runtime ARN from `agentcore status --json`, URL-encodes it, appends `?qualifier=DEFAULT`, and writes `AGENT_RUNTIME_INVOKE_URL` into `../.env`.

```bash
python3 <<'EOF'
import json, pathlib, subprocess, sys, urllib.parse

# The project folder and the runtime share the name $AGENT_RUNTIME_NAME.
name = pathlib.Path.cwd().name
data = json.loads(subprocess.check_output(["agentcore", "status", "--json"], text=True))
arn = next(
    (r.get("arn") for r in data["resources"] if r["resourceType"] == "runtime" and r["name"] == name),
    None,
)
if not arn:
    print(f"ERROR: no deployed runtime '{name}' in `agentcore status --json`.", file=sys.stderr)
    print(json.dumps(data, indent=2), file=sys.stderr)
    sys.exit(1)

# Commercial AWS Regions only (amazonaws.com).
url = (
    f"https://bedrock-agentcore.{data['region']}.amazonaws.com/runtimes/"
    f"{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT"
)
p = pathlib.Path("../.env")
lines = p.read_text().splitlines()
for i, line in enumerate(lines):
    if line.startswith("AGENT_RUNTIME_INVOKE_URL="):
        lines[i] = f"AGENT_RUNTIME_INVOKE_URL={url}"
        break
else:
    lines.append(f"AGENT_RUNTIME_INVOKE_URL={url}")
p.write_text("\n".join(lines) + "\n")
print("✓ Wrote AGENT_RUNTIME_INVOKE_URL to ../.env")
print(f"  {url}")
EOF
```

Sanity check:

```bash
# Pull just the invoke URL out of .env — avoids `source .env` picking up
# space-containing values like UPSTREAM_SCOPE.
AGENT_RUNTIME_INVOKE_URL=$(grep '^AGENT_RUNTIME_INVOKE_URL=' ../.env | cut -d= -f2-)

curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  -H "Authorization: Bearer not-a-real-token" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"hi"}' \
  "$AGENT_RUNTIME_INVOKE_URL"
# Expect: 401 or 403 — both mean the URL is correct and auth was rejected
#                     (401 = malformed/expired JWT; 403 = auth header the
#                      customJwtAuthorizer couldn't parse at all).
#         404       = URL is wrong; forgot ?qualifier=DEFAULT.
```

### 13. Run the frontend

```bash
cd ..   # back to real-world/
python frontend/app.py
```

Open `http://localhost:8000`, click **Sign in with Okta**, sign in, then click **Ask agent**. You should see a short answer confirming the mock downstream API responded.

### 14. Walk the LEARNING_GUIDE

Switch to **[`LEARNING_GUIDE.md`](./LEARNING_GUIDE.md)**. Six chapters that walk you through observing each part of the chain in the logs / claims / network calls. Keep the stack running.

---

## Teardown

Order matters — the agent runtime must go first (CDK stack references the credential providers), then the AWS AgentCore resources, then optionally the local scaffolding and Okta apps.

```bash
# 1. Remove the agent runtime (from inside $AGENT_RUNTIME_NAME/)
cd "$AGENT_RUNTIME_NAME"
agentcore remove runtime --name "$AGENT_RUNTIME_NAME"
agentcore deploy --yes   # deletes the AgentCore-$AGENT_RUNTIME_NAME-default stack

# 2. Remove AWS AgentCore resources + verify + clear deploy-populated .env values
cd ..
python deploy/teardown.py --clean-env
```

> **Destructive.** `agentcore deploy --yes` after `remove runtime` deletes this project's CloudFormation stack, which holds the deployed runtime and its execution role (including the OBO policy step 11 attached). It touches nothing outside that stack. `teardown.py` deletes the Gateway, its targets, both credential providers, the workload identity and the Gateway service role named in `.env`; run `python deploy/teardown.py --verify-only` first to see what it will find.

`python deploy/teardown.py` deletes (in reverse-dependency order):

- **Every** gateway target on the gateway (not just this example's — orphans get cleaned up too), then waits for async deletion to complete.
- The Gateway.
- Both credential providers (agent-actor + gateway-actor).
- The workload identity.
- The Gateway service IAM role (only if named `AmazonBedrockAgentCoreGatewayRole-<GATEWAY_NAME>` or referenced by `GATEWAY_SERVICE_ROLE_ARN`).

Then **verifies** every resource is actually gone and prints any survivors.

### Verify only (no deletes)

```bash
python deploy/teardown.py --verify-only
```

### Optional next steps

```bash
# Delete the scaffolded CLI project folder
rm -rf "$AGENT_RUNTIME_NAME"/

# Delete the Okta app registrations + scopes + policies
python deploy/00_delete_okta_apps.py --yes
```

The Okta app registrations are not touched by `teardown.py`. Use `00_delete_okta_apps.py` when you want to burn them down.

## Observability & debugging

AgentCore emits logs and traces to CloudWatch automatically. See the section in UC2 Entra's `README.md` for the full catalog; the log group naming conventions are the same.

The most useful commands for UC2 Okta:

```bash
# See the OBO chain per-invocation with client-id annotations from .env
python deploy/show_obo_trace.py --since 10m

# Decode + diff the three tokens side by side
python deploy/compare_obo_claims.py --user-token "$T_USER"

# Set log retention + print CloudWatch quick-reference
python deploy/05_enable_observability.py
```

## Folder structure

```
real-world/
├── README.md                          ← this file
├── ARCHITECTURE.md                    ← design + request lifecycle + 3 tokens
├── LEARNING_GUIDE.md                  ← 6-chapter hands-on tour
├── IDP_SETUP.md                       ← Okta setup (automated + manual paths)
├── requirements.txt
├── config.example.env
│
├── frontend/                          ← FastAPI BFF + HTML UI (authlib)
│   ├── app.py
│   ├── templates/{home.html, result.html}
│   └── README.md
│
├── agent/                             ← canonical OBO-aware Strands agent
│   ├── agent.py                       ← copied into app/<name>/main.py in step 7
│   ├── pyproject.toml                 ← copied into app/<name>/ in step 7 (runtime deps)
│   ├── requirements.txt               ← same deps, for reference
│   └── README.md
│
├── gateway/                           ← Gateway target spec
│   ├── downstream_openapi.json
│   └── README.md
│
└── deploy/                            ← helper scripts that complement the AgentCore CLI
    ├── 00_create_okta_apps.py         ← automates 3-app Okta setup via Admin API
    ├── 00_delete_okta_apps.py         ← removes Okta apps + scopes + policies
    ├── 01_create_providers.py         ← workload + 2 OBO credential providers
    ├── 02_create_gateway.py           ← Gateway + OpenAPI target + service role
    ├── 03_patch_agentcore_json.py     ← inbound JWT + env vars for the agent
    ├── 04_grant_agent_iam_permissions.py  ← attaches OBO policy to agent role
    ├── 05_enable_observability.py     ← log retention + CloudWatch quick-refs
    ├── compare_obo_claims.py          ← decode + diff T_user, T_gateway, T_downstream
    ├── show_obo_trace.py              ← OBOTRACE log helper for LEARNING_GUIDE
    └── teardown.py                    ← removes AWS resources
```

## How this differs from UC2 Entra

Same shape, different IdP protocol. Same file layout. The OBO exchanges are the concept in both — the wire format under them differs.

| Aspect | UC2 Entra | UC2 Okta |
|---|---|---|
| OBO protocol | RFC 7523 JWT Bearer | RFC 8693 Token Exchange |
| Credential provider grantType | `JWT_AUTHORIZATION_GRANT` | `TOKEN_EXCHANGE` |
| customParameters on OBO call | `{"requested_token_use": "on_behalf_of"}` | `{"subject_token_type": "urn:ietf:params:oauth:token-type:access_token"}` |
| Additional exchange arg | none | `audiences=[OKTA_AUDIENCE]` |
| Number of IdP apps | 3 (Frontend + Agent + Gateway) | 3 (Frontend Web App + 2× API Services) |
| App-level combined consent | `knownClientApplications` chain | Access Policies on the auth server |
| DPoP consideration | N/A | Must be OFF on API Services apps |
| Audience across OBO hops | Rotates (AgentApp -> GatewayApp -> Graph) | Stays constant (`OKTA_AUDIENCE`) |
| Actor identity claim | `azp` / `appid` | `cid` |
| User identity claim | `oid` | `sub` (or `uid`) |
| Downstream API | Microsoft Graph `/me` | httpbin.org/anything (mock echo) |
| Frontend OAuth lib | MSAL | authlib |

The headline: **`sub` stays constant across `T_user`, `T_gateway`, and `T_downstream` while `cid` walks down the chain**. That's the proof of identity propagation in Okta's flavor of OBO. The LEARNING_GUIDE walks through it.
