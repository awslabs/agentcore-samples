# AgentCore identity: M2M and Auth Code Flows with runtime (Cognito)

| Information         | Details                                                              |
|:--------------------|:---------------------------------------------------------------------|
| Tutorial type       | CLI walkthrough                                                      |
| Agent type          | Single                                                               |
| Agentic Framework   | Strands Agents                                                       |
| LLM model           | Anthropic Claude Haiku 4.5                                           |
| Tutorial components | AgentCore runtime, AgentCore identity, Amazon Cognito                |
| Inbound Auth        | Amazon Cognito (CUSTOM_JWT)                                          |
| Outbound Auth (M2M) | OAuth2 client credentials — `@requires_access_token(auth_flow="M2M")` |
| Outbound Auth (3LO) | OAuth2 auth code — `@requires_access_token(auth_flow="USER_FEDERATION")` |
| Example complexity  | Medium                                                               |
| CLI tool            | `agentcore` (npm: `@aws/agentcore`)                                  |

## Overview

This sample demonstrates two outbound OAuth2 flows in a single **AgentCore runtime** agent:

| Flow | Grant Type | Use Case |
|:-----|:-----------|:---------|
| **M2M** (machine-to-machine) | `client_credentials` | Agent calls internal/downstream APIs as itself — no user interaction |
| **Auth Code** (3LO) | `authorization_code` | Agent accesses user-owned resources (Google Calendar) — requires one-time user consent |

**Inbound Auth**: The runtime endpoint is protected by a Cognito JWT. Both flows require the
caller to present a valid bearer token.

## Architecture

```
Caller
  │  Authorization: Bearer <Cognito JWT>
  ▼
AgentCore runtime  ──validates JWT──▶  Cognito User Pool
  │
  ├─── M2M Tool ──@requires_access_token(auth_flow="M2M")──▶
  │              AgentCore identity (client credentials)    ──▶  Internal API
  │
  └─── 3LO Tool ──@requires_access_token(auth_flow="USER_FEDERATION")──▶
                 AgentCore identity (auth code)             ──▶  Google Calendar API
                         │
                         │ (first call only: returns consent URL)
                         ▼
                     User's browser ──consents──▶ Google ──callback──▶ localhost:9090
```

## Files

| File | Description |
|:-----|:------------|
| `app/MyAgent/main.py` | Agent code with M2M and 3LO tools |
| `setup_cognito.py` | Creates Cognito User Pool + machine client for M2M |
| `setup_oauth_providers.py` | Creates GitHub + Google credential providers in AgentCore identity |
| `configure_inbound_auth.py` | Post-deploy: attaches IAM permissions, KMS, registers callback URLs |
| `agentcore_project.py` | Finds runtime `MyAgent` in project `M2MAuthDemo` (used by the three scripts that call the runtime) |
| `invoke.py` | Test script: invoke agent for M2M or 3LO flow |
| `oauth2_callback_server.py` | Local FastAPI server for OAuth2 session binding (port 9090) |
| `streamlit_app.py` | Interactive Streamlit UI for browser-based testing |
| `.env.example` | Template for environment variables |
| `tests/` | Offline tests for runtime selection and provider cleanup (`python -m unittest discover -s tests`) |
| `images/` | Tutorial screenshots |

## Prerequisites

- **Node.js** 20.12 or later
- **Python** 3.10+
- **uv** ([install](https://docs.astral.sh/uv/getting-started/installation/))
- **AWS credentials** configured
- **AgentCore CLI** 1.3.0 or later 1.x, installed globally:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

- **Amazon Bedrock model access**: Enable `claude-haiku-4-5` in the Bedrock console
- **For M2M**: An OAuth2 authorization server that supports `client_credentials` grant
- **For 3LO**: A Google Cloud project with Calendar API enabled (see Step 4)

## Step 1: Install Dependencies

```bash
cd 03-m2m-3lo/
pip install -r requirements.txt
```

## Step 2: Set Up Cognito (Inbound Auth)

```bash
python setup_cognito.py
```

Creates a Cognito User Pool and test user. Saves `cognito_config.json`.

Note the values printed for the runtime's inbound authorizer (Step 5 reads them from `cognito_config.json`):
```
discoveryUrl    https://cognito-idp.<region>.amazonaws.com/<pool_id>/.well-known/openid-configuration
allowedClients  <client_id>
```

## Step 3: Create the AgentCore Project

```bash
agentcore create --name M2MAuthDemo --skip-git
cd M2MAuthDemo
```

This creates an empty CLI v1 project (`agentcore/agentcore.json` schema version 2). `--skip-git` keeps the CLI from starting a nested Git repository inside your clone of the samples; the `M2MAuthDemo/` folder is already ignored by this sample's `.gitignore`.

> [!NOTE]
> The project's own `.gitignore`, written by `agentcore create`, re-includes `agentcore/.cli/deployed-state.json`, which records your account ID and resource ARNs. If you copy the project into a repository of its own, delete the `!agentcore/.cli/deployed-state.json` line first.

Set your deployment target:

```bash
cat > agentcore/aws-targets.json << 'EOF'
[{"name":"default","description":"Default deployment target","account":"YOUR_AWS_ACCOUNT_ID","region":"us-east-1"}]
EOF
```

> Replace `YOUR_AWS_ACCOUNT_ID` with your 12-digit account ID:
> `aws sts get-caller-identity --query Account --output text`

## Step 4: Set Up OAuth Credential Providers

### 4a. Create a GitHub OAuth App

1. Go to GitHub > **Settings** > **Developer settings** > **OAuth Apps**
2. Click **New OAuth App** and fill in:
   - Application Name: any name
   - Homepage URL: your repo URL
   - Authorization callback URL: `https://bedrock-agentcore.us-east-1.amazonaws.com/identities/oauth2/callback/placeholder`
3. Copy the **Client ID** and generate a **Client Secret**
   <br><img src="images/github_details.png" width="60%">

### 4b. Create a Google OAuth App

1. Go to [Google Cloud Console](https://console.developers.google.com/) — create/select a project
2. Enable **Google Calendar API** (APIs & Services > Library)
3. Create OAuth consent screen (External audience, add your Gmail as test user)
4. Create Credentials > OAuth client ID > Web application
5. Copy **Client ID** and **Client Secret**
6. Add scope: `https://www.googleapis.com/auth/calendar.readonly`

### 4c. Create `.env` and run setup

```bash
# In the 03-m2m-3lo/ directory (not M2MAuthDemo/)
cp .env.example .env
# Edit .env with your values:
#   M2M_CLIENT_ID      = Cognito machine_client_id from cognito_config.json
#   M2M_CLIENT_SECRET  = Cognito machine_client_secret
#   M2M_DISCOVERY_URL  = Cognito discovery URL
#   GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET
#   GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET

python setup_oauth_providers.py
```

If a provider with the same name already exists in your account, the script reuses it and records it as reused, so cleanup leaves it alone.

The script keeps a journal in `oauth_config.json`: the AWS account ID and Region it ran in, the providers it created (with the ARN each create call returned), the ones it reused, and the callback URLs. It holds no secrets, but it is gitignored: do not commit it. A rerun resumes only with the same account and Region. If a run stops while a create call is in flight (Ctrl-C, timeout, lost connection), the provider stays `pending_provider`: the rerun stops, and you decide with `--reconcile` (see [Clean Up](#clean-up)).

### 4d. Register callback URLs

**GitHub**: OAuth App Settings > Authorization callback URL → paste the GitHub callback URL printed by the script.

**Google**: Cloud Console > Credentials > your OAuth client > Authorised redirect URIs → add the Google callback URL printed by the script.

## Step 5: Add the Agent

CLI v1 registers a runtime from `app/<name>/` inside the project, so copy the agent code in first. The inbound authorizer is the same as before: the Cognito discovery URL and the user client ID from `cognito_config.json`.

```bash
cd M2MAuthDemo
cp -r ../app/MyAgent app/MyAgent

export RUNTIME_AUTHORIZER=$(python3 -c "
import json
c = json.load(open('../cognito_config.json'))
print(json.dumps({'customJwtAuthorizer': {'discoveryUrl': c['discovery_url'], 'allowedClients': [c['client_id']]}}))
")

agentcore add runtime \
  --name MyAgent \
  --language python \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER"
```

`agentcore add runtime` keeps the copied code (entrypoint `main.py`) and only adds `README.md`/`AGENTS.md` notes where they are missing.

## Step 6: Deploy

```bash
agentcore deploy
```

The first deploy records the account and Region of your AWS credentials as the `default` target if `agentcore/aws-targets.json` is empty.

## Step 7: Post-Deploy Configuration

```bash
cd ..
python configure_inbound_auth.py
```

The script, `invoke.py` and `streamlit_app.py` act only on the logical runtime `MyAgent` in the project `M2MAuthDemo` from Steps 3 and 5, not on whichever runtime `agentcore status` lists first. If you used other names, pass `--project`/`--runtime` (or set `AGENTCORE_PROJECT`/`AGENTCORE_RUNTIME`). If there is not exactly one deployed runtime with that name, the script stops before it changes any IAM policy.

Wait ~30 seconds for changes to propagate.

## Step 8: Test M2M Flow

```bash
python invoke.py --flow m2m
```

Expected output:
```
=== M2M Flow Test ===

Agent response:
The weather in Seattle is 47F, partly cloudy...
```

## Step 9: Test Auth Code (3LO) Flow

```bash
python invoke.py --flow authcode
```

First invocation — consent URL returned:
```
=== Auth Code (3LO) Flow Test ===
Starting OAuth2 callback server...

Agent response:
User authorization required. Please visit this URL and grant access:
https://accounts.google.com/o/oauth2/auth?...

Waiting for you to complete the Google consent flow...
After authorizing in your browser, press Enter to re-invoke the agent.
```

1. Click the URL → log in with Google → grant Calendar access
2. The callback server at `localhost:9090` handles the redirect
3. Press **Enter** to re-invoke

Second invocation — calendar events retrieved:
```
Agent response:
Calendar events for 2025-03-20:
  - 09:00: Standup
  - 14:00: Design Review
  - 16:30: 1:1 with Manager
```

## Streamlit UI (Optional)

```bash
pip install streamlit
streamlit run streamlit_app.py
```

Log in, select a flow (M2M / GitHub 3LO / Google 3LO), and use the chat interface.

## Key Concepts

| Concept | Details |
|:--------|:--------|
| **M2M (client credentials)** | `auth_flow="M2M"` — AgentCore identity calls the token endpoint with client ID + secret. No user interaction. Token cached per agent instance. |
| **Auth Code / 3LO** | `auth_flow="USER_FEDERATION"` — First call returns a consent URL. After consent, AgentCore identity stores and refreshes tokens automatically. |
| **Session binding** | This legacy helper stores one current user identifier for the process. It does **not** establish per-browser session binding or CSRF protection. Do not expose it to other users. For a single-user consent check with state/session correlation, see [delegated consent](../02-outbound-auth/DELEGATED_CONSENT.md); for a hosted multi-user flow, see [managed consent](../07-consent-portal-auth-code-flow-targets/). |
| **Token storage** | All tokens stored in AgentCore identity (backed by Secrets Manager). Agent code only receives tokens in-memory via decorators. |

## Clean Up

`configure_inbound_auth.py` added two inline policies to the runtime's execution role. Remove them first so the stack can delete the role:

```bash
cd M2MAuthDemo
export RUNTIME_ARN=$(agentcore status --json | python3 -c "
import sys, json
data = json.load(sys.stdin)
print(next(r['arn'] for r in data['resources'] if r['resourceType'] == 'runtime' and r['name'] == 'MyAgent'))
")
export ROLE_NAME=$(agentcore runtime get --id "${RUNTIME_ARN##*/}" --json | python3 -c "
import sys, json
print(json.load(sys.stdin)['roleArn'].split('/')[-1])
")
aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name AgentCoreIdentityOutbound
aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name AgentCoreKMSAccess  # only if it was created

agentcore remove runtime --name MyAgent
agentcore deploy --yes
cd ..
```

With the runtime removed the project declares nothing, so `agentcore deploy --yes` deletes the project's CloudFormation stack; `--yes` confirms that.

`setup_oauth_providers.py` created the credential providers with boto3, outside the CLI project. Its journal, `oauth_config.json`, records the providers whose create call succeeded (`created_providers`), the ones that already existed (`reused_providers`), and the account and Region it ran in. Delete only the ones it created:

```bash
python setup_oauth_providers.py --cleanup
```

Cleanup deletes only confirmed creates, and only when your current credentials and Region match the journal; otherwise it deletes nothing and says which account and Region to switch to. Reused providers are left in place. If `oauth_config.json` or its record is missing, it deletes nothing.

If cleanup reports a pending provider (a create that was interrupted), it may or may not have been made by this sample, so it is not deleted. Check it, then choose:

```bash
python setup_oauth_providers.py --reconcile                    # does it exist, and when was it created?
python setup_oauth_providers.py --reconcile --adopt-pending    # it is this sample's: cleanup may delete it
python setup_oauth_providers.py --reconcile --discard-pending  # leave it alone and drop the marker
```

Adopting is refused for a provider created before setup started creating it. A journal written by an earlier version of this script has no account ID: run `python setup_oauth_providers.py --bind-current-account` with the credentials that ran setup before cleaning up.

Delete Cognito resources:
```python
import boto3, json

with open("cognito_config.json") as f:
    config = json.load(f)

boto3.client("cognito-idp", region_name=config["region"]).delete_user_pool(
    UserPoolId=config["pool_id"]
)
print("Cognito User Pool deleted.")
```
