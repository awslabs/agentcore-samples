# Real-World Example — User → Frontend → Agent on Runtime → Graph

A production-shaped deployment of Use Case 1. Everything runs where it would in real life: the frontend on your laptop or a container, the agent on AgentCore Runtime, and Microsoft Graph as the downstream target.

Uses the [new Node.js-based AgentCore CLI (`@aws/agentcore`)](https://github.com/aws/agentcore-cli) — the replacement for the deprecated `bedrock-agentcore-starter-toolkit`. The workflow here is patterned after [the AgentCore CLI workshop](https://catalog.us-east-1.prod.workshops.aws/workshops/c770f35f-90a9-4e02-8985-4ef912bddb77/en-US).

## How to use this tutorial

This real-world example has two files you'll read in sequence:

1. **This `README.md`** — the setup checklist. Follow the Prerequisites and Quick Start sections to get the stack deployed and the frontend running.
2. **[`LEARNING_GUIDE.md`](./LEARNING_GUIDE.md)** — a 6-chapter hands-on tour you walk through *after* the stack is running. Each chapter has an objective, an action (usually "click this / watch that log"), the expected result, and a teaching observation. This is where the actual OBO learning happens.

Think of it as: README gets it running, LEARNING_GUIDE teaches you what's running. The companion `local/` example has the same arc but condensed into a single interactive Python script — start there if you want to see the mechanics end-to-end without any AWS deploys.

## Architecture

```
┌────────────────┐     1. browser sign-in via Entra
│   Browser      │ <─────────────────────────┐
│   (HTML+JS)    │                            │
└────────┬───────┘                            │
         │ session cookie                    ┌┴────────────────┐
         ↓                                    │ Microsoft       │
┌────────────────┐    2. POST /ask            │ Entra ID        │
│  FastAPI BFF   │ ──────────────┐            └┬────────────────┘
│  (frontend)    │               │              ↑
└────────┬───────┘               │              │ 5. OBO exchange
         │ Bearer: user JWT      │              │ grant_type=jwt-bearer
         │ (aud=agent-app)       │              │ assertion=user-JWT
         ↓                       │              │
┌────────────────┐    3. invoke  │              │
│ AgentCore      │ ──────────────┘              │
│ Runtime        │    4. inbound JWT validated  │
│ (Strands agent)│       (customJWTAuthorizer)  │
└────────┬───────┘                              │
         │ 6. Bearer: Graph token (aud=graph)   │
         ↓                                       │
┌────────────────┐                               │
│ Microsoft      │                               │
│ Graph /me      │ ──────────────────────────────┘
└────────────────┘
```

Four moving parts:

| Component | What it is | Where it runs |
|---|---|---|
| **Frontend** | FastAPI BFF with a minimal HTML UI | Your laptop / any container |
| **Agent** | Strands agent with an HTTP handler | AgentCore Runtime |
| **Entra ID** | 2 app registrations (frontend + agent) | Microsoft cloud |
| **AgentCore Identity** | Workload + 1 OBO-enabled credential provider | AWS account |

## What you'll deploy

Two Entra app registrations (see [`IDP_SETUP.md`](./IDP_SETUP.md)):
1. **Frontend app** — user-facing OIDC client with redirect URI pointing to the FastAPI BFF.
2. **Agent app** — the resource that exposes `access_as_user`. Has Graph `User.Read` delegated permission.

One AgentCore workload with credential providers (see [`deploy/01_create_providers.py`](./deploy/01_create_providers.py)):
- Workload identity for the agent.
- One `MicrosoftOauth2` credential provider for the OBO exchange.

> **Note:** This variant creates **new** AgentCore resources (`obo-usecase1-entra-realworld`, `obo-uc1-entra-realworld-actor`) that are separate from the `local/` variant. Running the two variants in the same AWS account is safe — they don't share resources. If you'd rather reuse the same workload identity and credential provider across both, point `WORKLOAD_NAME` and `ACTOR_PROVIDER_NAME` in both `.env` files at the same values.

The Strands agent is deployed with AgentCore CLI v1 (`agentcore create`, `agentcore add runtime`, `agentcore deploy`). The workflow is spelled out in the Quick start below.

## Prerequisites

Before you run the quick-start, make sure you have all of this in place. Each item is a known gotcha we've hit during setup.

### Tooling

| Tool | Why | How to install |
|---|---|---|
| **Python 3.10+** | Frontend, helper scripts, agent | Your package manager |
| **Node.js 20.12+** | AgentCore CLI (`@aws/agentcore`) is a Node CLI | `brew install node` / nvm |
| **[uv](https://docs.astral.sh/uv/getting-started/installation/)** | The CLI runs `uv` to build the CodeZip runtime; without it `agentcore deploy` fails with `uv is required` | See the uv docs |
| **AWS CLI v2** | Credentials, account lookups | [docs](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |
| **AgentCore CLI 1.3.0 or later 1.x** | Creates the project + deploys the Runtime (through CDK, which it brings along) | `npm install -g @aws/agentcore@^1.3.0` (step 3) |

> Uninstall the deprecated starter toolkit first if it's on your system — it shadows the new CLI: `pip uninstall bedrock-agentcore-starter-toolkit` (or `pipx uninstall` / `uv tool uninstall` depending on how you installed it).

### AWS permissions required on YOUR caller (the one running `agentcore deploy`)

The identity you use to deploy this example must be able to do all of the following. For a personal dev account, the `AdministratorAccess` managed policy covers everything. For a shared account, the narrower list is:

- **CloudFormation** — `cloudformation:*` on stacks `CDKToolkit` and `AgentCore-<AGENT_RUNTIME_NAME>-default`.
- **IAM** — create roles (`iam:CreateRole`, `iam:PutRolePolicy`, `iam:AttachRolePolicy`, `iam:PassRole`, etc.) for the agent's execution role and the CDK bootstrap roles.
- **S3 + ECR** — CDK staging bucket and image repo.
- **Bedrock** — `bedrock:InvokeModel*` on the Claude model you're using (default: `us.anthropic.claude-sonnet-4-5-20250929-v1:0`). *Note: IAM permission alone is not enough — see "Bedrock model access" below.*
- **AgentCore control plane** — `bedrock-agentcore-control:*` on your workload + credential provider.
- **STS** — `sts:GetCallerIdentity`.

If you're on a restricted identity without these, the deploy will fail with `AccessDenied` in the CloudFormation logs, and you'll need to either escalate your permissions or ask someone with AdministratorAccess to run the deploy once.

### AWS account / region bootstrap state

- **CDK bootstrap.** CDK needs a one-time bootstrap stack (`CDKToolkit`) per account+region. `agentcore deploy` checks for it and creates it if it's missing; pass `--skip-bootstrap` only if someone else bootstraps the account for you.
- **Bedrock model access.** In the **Bedrock console** in your region → **Model access** → request access to the Claude model you're using (default: Claude Sonnet 4.5 via the `us.anthropic.claude-sonnet-4-5-...` inference profile). **This is a console-level toggle that is separate from IAM permissions** — your account needs it approved even if your IAM role has `bedrock:InvokeModel`. Without it, your agent deploys successfully but invocations fail with `AccessDeniedException` from Bedrock. Cross-region inference profiles (the `us.`/`eu.`/`global.` prefixes) require model access in every region they can route to.
- **Single credential source.** Don't have both `AWS_PROFILE` and `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` set at the same time — the JS SDK warns loudly and CDK sometimes picks the wrong one. Pick one:
  ```bash
  # If you use profiles:
  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
  export AWS_PROFILE=your-profile

  # Or if you use static keys:
  unset AWS_PROFILE
  export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_SESSION_TOKEN=...
  ```

### Entra ID access

- A Microsoft Entra ID tenant where you can register apps and grant admin consent.
- A test user in that tenant to sign in as when demoing the frontend.
- Details in [`IDP_SETUP.md`](./IDP_SETUP.md).

## Quick start

This example follows the workflow from the [AgentCore CLI workshop](https://catalog.us-east-1.prod.workshops.aws/workshops/c770f35f-90a9-4e02-8985-4ef912bddb77/en-US): scaffold with the CLI, patch the config for Entra auth, deploy, invoke.

### 1. Complete IdP setup
Follow [`IDP_SETUP.md`](./IDP_SETUP.md) to register two Entra apps (frontend + agent) and grant admin consent.

### 2. Configure `.env`
```bash
cp config.example.env .env
# Fill in every placeholder
```

### 3. Install tooling
```bash
# Python (for frontend + helper scripts)
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# AgentCore CLI v1
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

#### Uninstall the old starter-toolkit CLI (important)

Both CLIs use the same `agentcore` command name. If you have the deprecated Python starter toolkit installed, it can shadow the Node.js CLI, and the commands below fail in confusing ways.

Check which CLI is active:

```bash
which agentcore
# /usr/local/bin/agentcore     ← could be either
agentcore --version
# Node.js CLI: 1.3.0 or later. Old toolkit: a deprecation banner telling you to migrate.
```

If you have the old one, uninstall it with whichever tool you used:

```bash
pip uninstall bedrock-agentcore-starter-toolkit    # if installed via pip
pipx uninstall bedrock-agentcore-starter-toolkit   # if installed via pipx
uv tool uninstall bedrock-agentcore-starter-toolkit  # if installed via uv
```

Then reinstall the new one and verify:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
hash -r          # flush your shell's path cache
agentcore --version   # should print 1.3.0 or later
```

### 4. Create AgentCore Identity resources
```bash
python deploy/01_create_providers.py
```
This creates the workload identity and the `MicrosoftOauth2` credential provider that the agent uses for the OBO exchange.

### 5. Create the agent project (AgentCore CLI — no wizard)

Run this from inside `real-world/`. The one-liner below first sanity-checks your location, then sources your `.env` and creates an empty AgentCore CLI v1 project named `$AGENT_RUNTIME_NAME`, without any prompts.

```bash
# Confirm you're in the right folder — bail out if not
[ -f ./config.example.env ] && [ -d ./deploy ] && [ -d ./frontend ] && [ -d ./agent ] \
  || { echo "✗ Not in real-world/. cd into obo-training/3-examples/01-agent-to-downstream/entra/real-world/ first."; return 1 2>/dev/null || exit 1; }

set -a && source .env && set +a && \
agentcore create --name "$AGENT_RUNTIME_NAME" --skip-git
```

What the sanity check does:

- Confirms `config.example.env` exists (the hallmark of the `real-world/` folder).
- Confirms `deploy/`, `frontend/`, and `agent/` subfolders exist.
- If any of those are missing, prints a clear message and aborts (without running `agentcore create` in the wrong place).

What each flag does:

| Flag | Value | Purpose |
|---|---|---|
| `--name` | `$AGENT_RUNTIME_NAME` from `.env` | Project name; step 7 uses the same value for the runtime |
| `--skip-git` | — | Don't start a nested Git repository inside your clone |

`create` writes an empty project (no runtime yet, no code). Step 7 adds the runtime, with the Entra CUSTOM_JWT inbound auth, using `agentcore add runtime`.

> **About the name:** the CLI requires the project name to be **≤ 23 characters**, **start with a letter**, and **contain only alphanumeric characters** — no underscores, no hyphens. Use camelCase. The runtime is deployed as `<project>_default_<runtime>`, capped at 48 characters, and this sample uses `$AGENT_RUNTIME_NAME` for both, so keep it to **19 characters or fewer**. The `.env` ships with a conforming name (`oboUc1EntraAgent`, 16 chars).

### 6. Copy the agent code into the scaffolded project

The `agentcore create` command creates a subdirectory named `$AGENT_RUNTIME_NAME/` inside `real-world/`, and the CLI expects you to run further `agentcore ...` commands from inside it. The runtime's code lives in `app/$AGENT_RUNTIME_NAME/` of that project. Copy our OBO-aware agent and its dependency list there, then `cd` into the project:

```bash
# Still in real-world/
mkdir -p "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"
cp agent/agent.py "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"/main.py
cp agent/pyproject.toml "$AGENT_RUNTIME_NAME"/app/"$AGENT_RUNTIME_NAME"/
cd "$AGENT_RUNTIME_NAME"
```

`agent/agent.py` in this repo is the canonical OBO-aware Strands agent; it becomes the runtime's `main.py` entrypoint. [`agent/pyproject.toml`](./agent/pyproject.toml) declares the runtime's dependencies (`bedrock-agentcore`, `boto3`, `requests`, `strands-agents`, and `aws-opentelemetry-distro`, which AgentCore Runtime uses to instrument CodeZip Python agents). `agentcore add runtime` sets the runtime's `runtimeVersion` to `PYTHON_3_14` (the CLI default for CodeZip Python; it shows in `agentcore/agentcore.json`), and these dependencies install on Python 3.14.

> For the rest of the README, all `agentcore …` commands should be run from inside the `$AGENT_RUNTIME_NAME/` folder. Helper Python scripts (`python deploy/...`) still live one level up in `real-world/` — the path is handled in each script.

> `obo-training/.gitignore` ignores project folders named `oboUc*Agent/` (the default name qualifies), and the `agentcore/` and `app/` folders of any `*Agent/` project. If you set a different `AGENT_RUNTIME_NAME`, add `real-world/<your name>/` to that `.gitignore` before you commit anything: `agentcore/agentcore.json` holds your tenant and client IDs. The project's own `.gitignore`, written by `agentcore create`, re-includes `agentcore/.cli/deployed-state.json` (your account ID and resource ARNs); delete that line if you ever commit the project.

### 7. Add the runtime with Entra JWT inbound auth

Run this from inside the project folder (`real-world/$AGENT_RUNTIME_NAME/`). `02_patch_agentcore_json.py --print-authorizer` prints the Entra authorizer built from your `.env`, `agentcore add runtime` declares the runtime with it, and the second run of the script adds the environment variables the agent reads:

```bash
# From inside $AGENT_RUNTIME_NAME/
export RUNTIME_AUTHORIZER=$(python ../deploy/02_patch_agentcore_json.py --print-authorizer)
agentcore add runtime \
  --name "$AGENT_RUNTIME_NAME" \
  --language python \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER" \
  --request-header-allowlist Authorization

python ../deploy/02_patch_agentcore_json.py   # env vars + the same authorizer
```

Together these set on the runtime in `agentcore/agentcore.json`:
- `requestHeaderAllowlist`: `["Authorization"]` (so the JWT reaches the agent handler).
- `authorizerType`: `CUSTOM_JWT`.
- `authorizerConfiguration.customJwtAuthorizer`: Entra's OIDC discovery URL and your `AGENT_CLIENT_ID` (bare and as `api://<AGENT_CLIENT_ID>`) as `allowedAudience`.
- `envVars`: `WORKLOAD_NAME`, `ACTOR_PROVIDER_NAME`, `GRAPH_SCOPE`, `AWS_REGION` as an array of `{name, value}` objects (the `agentcore.json` schema expects this exact shape — an object map under `environmentVariables` looks right but is silently ignored at deploy time).

The patch script writes the same authorizer that `--print-authorizer` printed, so re-running it after you change `.env` keeps the two in sync.

<details>
<summary><b>Result</b> — the runtime in <code>agentcore/agentcore.json</code> after step 7 (click to expand)</summary>

```json
{
  "name": "oboUc1EntraAgent",
  "version": 2,
  "managedBy": "CDK",
  "runtimes": [
    {
      "name": "oboUc1EntraAgent",
      "build": "CodeZip",
      "entrypoint": "main.py",
      "codeLocation": "app/oboUc1EntraAgent",
      "runtimeVersion": "PYTHON_3_14",
      "protocol": "HTTP",
      "requestHeaderAllowlist": [
        "Authorization"
      ],
      "authorizerType": "CUSTOM_JWT",
      "authorizerConfiguration": {
        "customJwtAuthorizer": {
          "discoveryUrl": "https://login.microsoftonline.com/<TENANT_ID>/.well-known/openid-configuration",
          "allowedAudience": [
            "<AGENT_CLIENT_ID>",
            "api://<AGENT_CLIENT_ID>"
          ]
        }
      },
      "envVars": [
        {"name": "WORKLOAD_NAME", "value": "obo-usecase1-entra-realworld"},
        {"name": "ACTOR_PROVIDER_NAME", "value": "obo-uc1-entra-realworld-actor"},
        {"name": "GRAPH_SCOPE", "value": "https://graph.microsoft.com/User.Read"},
        {"name": "AWS_REGION", "value": "us-west-2"}
      ]
    }
  ],
  "memories": [],
  "knowledgeBases": [],
  "credentials": [],
  "evaluators": [],
  "onlineEvalConfigs": [],
  "agentCoreGateways": [],
  "policyEngines": [],
  "configBundles": [],
  "harnesses": []
}
```

The four auth- and config-related fields on the runtime:

| Field | Purpose |
|---|---|
| `requestHeaderAllowlist: ["Authorization"]` | Lets the user's Bearer JWT pass through to the agent handler. Without this, the handler can't read the token. |
| `authorizerType: "CUSTOM_JWT"` | Switches the Runtime from IAM SigV4 to JWT-based inbound auth. |
| `authorizerConfiguration.customJwtAuthorizer` | Points at Entra's OIDC discovery doc and restricts accepted tokens to those audienced at your agent app. |
| `envVars` | Config the agent handler reads at runtime to know which workload identity and credential provider to use for the OBO exchange. Array of `{name, value}` objects — not an object map. |

`<TENANT_ID>` and `<AGENT_CLIENT_ID>` are substituted from your `.env`. Without the authorizer and allowlist, the Runtime would default to IAM SigV4 authentication and the handler would have no way to read the user's JWT; without `envVars`, the agent would have no way to find your AgentCore Identity workload or credential provider.

</details>

**Optional — see what the patch adds on your machine.** Stash a copy before running the patch, then diff the two:

```bash
# from inside $AGENT_RUNTIME_NAME/
cp agentcore/agentcore.json /tmp/agentcore-before.json
python ../deploy/02_patch_agentcore_json.py
diff /tmp/agentcore-before.json agentcore/agentcore.json
```

### 8. Fill in your AWS deployment target

`agentcore create` writes an empty `agentcore/aws-targets.json` (`[]`). On the first deploy `agentcore deploy` adds a `default` target from your current AWS account and region; write it yourself instead so the region matches `AWS_REGION` in your `.env`. Still from inside `oboUc1EntraAgent/`:

```bash
# Get your account ID from STS. Honor AWS_PROFILE if set.
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REGION=${AWS_REGION:-us-west-2}

cat > agentcore/aws-targets.json <<EOF
[
  {
    "name": "default",
    "account": "$ACCOUNT_ID",
    "region": "$REGION"
  }
]
EOF
```

Verify:

```bash
cat agentcore/aws-targets.json
```

You should see a single target named `"default"` with your 12-digit AWS account and one of the AgentCore-supported regions.

> **AWS credentials warning**
>
> If you see `Multiple credential sources detected: Both AWS_PROFILE and the pair AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY static credentials are set`, the CLI is warning you it's falling back to `AWS_PROFILE`. This is non-fatal — but to silence it, unset whichever set you're not using:
> ```bash
> # to use AWS_PROFILE:
> unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
>
> # or to use static credentials:
> unset AWS_PROFILE
> ```

### 9. Deploy

Still from inside `oboUc1EntraAgent/`:

```bash
agentcore deploy
```

This builds the CodeZip package with `uv` and deploys the CloudFormation stack `AgentCore-oboUc1EntraAgent-default` through the AWS CDK. If the account and region have never been bootstrapped for CDK, `agentcore deploy` creates the `CDKToolkit` stack first (~2 minutes). There is no separate validate step: `deploy` (and `agentcore build`, which synthesizes without deploying) checks `agentcore.json` against the schema first.

### 10. Grant the agent's execution role OBO permissions

The AgentCore CLI auto-creates an IAM role for the agent but does NOT grant it the permissions required to call AgentCore Identity APIs or read the credential-provider secret. This script finds the auto-created role (`agentcore status --json` for the runtime ARN, then `agentcore runtime get --id <runtime-id> --json` for its `roleArn`) and attaches an inline policy with the required permissions:

```bash
# Still from inside oboUc1EntraAgent/
python ../deploy/03_grant_agent_iam_permissions.py
```

The script prints the role it found and the permissions it granted. IAM changes take effect within seconds — no need to redeploy.

> **Why is this needed?** The role the CLI creates has baseline Runtime permissions only — enough to run your container and write logs. Doing OBO from inside the handler requires three additional permissions, each gated by a separate IAM action. The CLI may add these automatically in a future release; for now, run this script once per deploy.
>
> #### The three actions and why they're needed
>
> | IAM action | When it's called | What it does | What fails without it |
> |---|---|---|---|
> | `bedrock-agentcore:GetWorkloadAccessTokenForJWT` | First, when the tool receives the user's JWT | Wraps the inbound user JWT into an AgentCore-internal "workload access token" that AgentCore Identity can later unwrap. This is the AWS-side of binding the IdP-issued JWT to your agent's workload identity. | `AccessDeniedException: is not authorized to perform: bedrock-agentcore:GetWorkloadAccessTokenForJWT`. The OBO flow halts before even reaching the IdP. |
> | `bedrock-agentcore:GetResourceOauth2Token` | Second, with `oauth2Flow=ON_BEHALF_OF_TOKEN_EXCHANGE` | Tells AgentCore Identity to perform the actual token exchange: unwrap the user JWT, look up the OAuth credential provider, POST the exchange request to Entra's token endpoint (`grant_type=jwt-bearer`), and return the downstream Graph-scoped token. | `AccessDeniedException: is not authorized to perform: bedrock-agentcore:GetResourceOauth2Token`. No token exchange happens. |
> | `secretsmanager:GetSecretValue` | During the exchange, transparently | When AgentCore Identity makes the POST to Entra, it needs your Entra client secret to authenticate. It stores that secret in AWS Secrets Manager under a managed ARN (`bedrock-agentcore-identity!default/oauth2/*`) and reads it via `GetSecretValue` at exchange time — **NOT your agent code**. The agent's role needs read access so AgentCore Identity, running with the role's identity, can fetch the secret. | `AccessDeniedException: is not authorized to perform: secretsmanager:GetSecretValue`. The exchange call gets to AgentCore Identity, which then fails before hitting the IdP. |
>
> The script scopes each action to the minimum resources needed. Open [`deploy/03_grant_agent_iam_permissions.py`](./deploy/03_grant_agent_iam_permissions.py) to read the actual policy — nothing is wildcarded to `*`.
>
> #### Resource scoping details (what the policy restricts each action to)
>
> - **`GetWorkloadAccessTokenForJWT`**, `GetWorkloadAccessToken`, `GetWorkloadAccessTokenForUserId` — scoped to:
>   - `workload-identity-directory/default` (the default directory)
>   - `workload-identity-directory/default/workload-identity/<WORKLOAD_NAME>` (your specific workload — nobody else's)
>
>   So even if your agent is compromised, it cannot mint workload tokens for other workloads in the same account.
>
> - **`GetResourceOauth2Token`** — scoped to your workload identity AND the token vault:
>   - `workload-identity-directory/default/workload-identity/<WORKLOAD_NAME>`
>   - `token-vault/default`
>   - `token-vault/default/oauth2credentialprovider/*` (any credential provider in your account's default token vault)
>
> - **`secretsmanager:GetSecretValue`** — scoped to AgentCore-managed OAuth secrets only:
>   - `secret:bedrock-agentcore-identity!default/oauth2/*`
>
>   That prefix is the naming convention AgentCore Identity uses. Your agent's role cannot read arbitrary secrets in your account — only the ones AgentCore Identity itself provisions for credential providers.
>
> #### How this ties back to the OBO flow
>
> ```
>   Agent handler receives user JWT
>   │
>   ├─► GetWorkloadAccessTokenForJWT          ← IAM action #1
>   │     wraps user JWT into workload token
>   │
>   ├─► GetResourceOauth2Token (OBO flow)     ← IAM action #2
>   │     │
>   │     ├─► reads Entra client secret from  ← IAM action #3
>   │     │   Secrets Manager
>   │     │
>   │     ├─► POSTs grant_type=jwt-bearer to
>   │     │   login.microsoftonline.com
>   │     │
>   │     └─► returns Graph-scoped access token
>   │
>   └─► calls Microsoft Graph /me with the new token
> ```
>
> Remove any one of the three and the chain breaks at a predictable step. That's what the permission boundary is supposed to do.

### 11. Get the invoke URL

CLI v1 reports the runtime ARN in `agentcore status --json`. Build the invoke URL from it (the ARN is percent-encoded in the path), then paste the printed line into `real-world/.env` (one level up) as `AGENT_RUNTIME_INVOKE_URL`:

```bash
# Still from inside oboUc1EntraAgent/
agentcore status --json | python3 -c "
import sys, json, urllib.parse
name = sys.argv[1]
data = json.load(sys.stdin)
# Pick the runtime named \$AGENT_RUNTIME_NAME, not just the first one in the project.
arns = [r['arn'] for r in data['resources'] if r['resourceType'] == 'runtime' and r.get('name') == name and r.get('arn')]
if not arns:
    sys.exit('ERROR: agentcore status shows no deployed runtime named ' + repr(name) + ' (source ../.env and deploy first).')
# Commercial AWS Regions only (amazonaws.com).
print('AGENT_RUNTIME_INVOKE_URL=https://bedrock-agentcore.' + data['region'] + '.amazonaws.com/runtimes/'
      + urllib.parse.quote(arns[0], safe='') + '/invocations?qualifier=DEFAULT')
" "$AGENT_RUNTIME_NAME"
```

Format:

```
https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<url-encoded-arn>/invocations?qualifier=DEFAULT
```

> **⚠ Do NOT forget the `?qualifier=DEFAULT` query parameter at the end.** Without it, the Runtime returns `400 Bad Request: missing qualifier` on every invocation and the frontend will render an opaque error. The Runtime uses the qualifier to pick which version of your agent to route traffic to; `DEFAULT` is the alias that points at whichever version was last deployed.

Worked example, end to end:

- `agentcore status --json` reports ARN `arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/oboUc1EntraAgent_default_oboUc1EntraAgent-abc123`.
- URL-encode it: `arn%3Aaws%3Abedrock-agentcore%3Aus-west-2%3A123456789012%3Aruntime%2FoboUc1EntraAgent_default_oboUc1EntraAgent-abc123`.
- Full invoke URL:
  ```
  https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/arn%3Aaws%3Abedrock-agentcore%3Aus-west-2%3A123456789012%3Aruntime%2FoboUc1EntraAgent_default_oboUc1EntraAgent-abc123/invocations?qualifier=DEFAULT
  ```
- Paste into `.env`:
  ```
  AGENT_RUNTIME_INVOKE_URL=https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/arn%3Aaws%3Abedrock-agentcore%3Aus-west-2%3A123456789012%3Aruntime%2FoboUc1EntraAgent_default_oboUc1EntraAgent-abc123/invocations?qualifier=DEFAULT
  ```

Quick URL-encoder, if you build the URL by hand:

```bash
python -c "import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=''))" \
  "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/oboUc1EntraAgent_default_oboUc1EntraAgent-abc123"
```

Sanity check: the URL should contain `%3A` (encoded `:`) and `%2F` (encoded `/`), and end with `/invocations?qualifier=DEFAULT`. If either is missing, re-check.

### 12. Run the frontend

Back in `real-world/`:

```bash
cd ..
python frontend/app.py
```

Open `http://localhost:8000`, click "Sign in with Microsoft", sign in as a user from your tenant, then click "Ask agent about me". You should see the user's real display name, email, or job title rendered cleanly (the frontend parses the agent's streaming SSE response into plain text).

### 13. Walk the learning guide

Now that everything is running, switch to **[`LEARNING_GUIDE.md`](./LEARNING_GUIDE.md)** and walk through the six chapters. Each chapter tells you what to observe in the logs / browser / CloudWatch to understand what's actually happening under the hood. That's where the OBO concepts land.

Keep the stack running while you walk through it.

---

### Teardown
```bash
# From inside oboUc1EntraAgent/
agentcore remove runtime --name "$AGENT_RUNTIME_NAME"   # remove the runtime from agentcore.json
agentcore deploy --yes                                   # deletes the CloudFormation stack

# From real-world/
cd ..
python deploy/teardown.py                                  # deletes AgentCore Identity resources

# Optional: delete the scaffolded CLI project (to start fresh)
rm -rf "$AGENT_RUNTIME_NAME"/

# Optional: clear the invoke URL so step 11 has something to fill next time
sed -i.bak 's|^AGENT_RUNTIME_INVOKE_URL=.*|AGENT_RUNTIME_INVOKE_URL=|' .env && rm .env.bak
```

With the runtime removed the project declares nothing, so `agentcore deploy --yes` deletes the stack `AgentCore-oboUc1EntraAgent-default`: the runtime, its execution role, and the inline `AgentCoreObo` policy from step 10. `--yes` confirms that deletion; leave it off and the CLI asks first.

Entra app registrations are not touched — they're just OAuth client configs that stay valid across tests. Only remove them if you're done for good.

## Folder structure

```
real-world/
├── README.md              ← this file (setup checklist)
├── LEARNING_GUIDE.md      ← 6-chapter hands-on tour (read after setup)
├── ARCHITECTURE.md        ← deeper dive on the design
├── IDP_SETUP.md           ← 2-app Entra registration steps
├── requirements.txt       ← Python deps (frontend + deploy helpers)
├── config.example.env     ← env var template
│
├── frontend/              ← FastAPI BFF + HTML UI
│   ├── app.py
│   ├── templates/
│   │   ├── home.html
│   │   └── result.html
│   └── README.md
│
├── agent/                 ← canonical OBO Strands agent
│   ├── agent.py           ← copied into app/<name>/main.py by you in step 6
│   ├── pyproject.toml     ← runtime dependencies, copied next to main.py in step 6
│   ├── requirements.txt   ← same dependencies, for running agent.py locally
│   └── README.md
│
├── deploy/                ← helper scripts that complement the AgentCore CLI
│   ├── 01_create_providers.py           ← creates AgentCore Identity workload + provider
│   ├── 02_patch_agentcore_json.py       ← prints the Entra JWT authorizer; adds env vars to agentcore.json
│   ├── 03_grant_agent_iam_permissions.py ← grants the auto-created role OBO permissions
│   └── teardown.py                      ← deletes the Identity resources
│
└── <AGENT_RUNTIME_NAME>/  ← (created in steps 5-7) the AgentCore CLI project
    ├── agentcore/
    │   ├── agentcore.json
    │   ├── aws-targets.json
    │   └── cdk/
    └── app/
        └── <AGENT_RUNTIME_NAME>/
            ├── main.py        ← a copy of agent/agent.py
            └── pyproject.toml ← a copy of agent/pyproject.toml
```

`<AGENT_RUNTIME_NAME>/` is created by the AgentCore CLI (`agentcore create`, `agentcore add runtime`) plus the two copies in step 6. You don't hand-write it — follow the Quick start steps.

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for why we chose BFF over SPA-with-token, why `customJWTAuthorizer` is used on Runtime, and how requests flow through each layer.

## How this differs from `local/`

| Aspect | `local/` | `real-world/` |
|---|---|---|
| Agent runs... | Inline in the script | On AgentCore Runtime |
| User sign-in... | `USER_FEDERATION` against a credential provider | Real Entra auth code flow via browser redirect |
| Frontend... | Doesn't exist — the script simulates it | FastAPI BFF with HTML templates |
| Token storage... | In-memory, one session | HTTP session cookies |
| Where OBO happens | Top-level script | Inside the agent handler |
| Entra app registrations | 1 (combined client + resource) | 2 (frontend + agent) |
| When to use | Learning, debugging, CI | Demo, reference, production-shape |
