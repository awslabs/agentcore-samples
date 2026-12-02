# Authenticate and Authorize

Amazon Bedrock AgentCore identity is a comprehensive identity and credential management service
designed specifically for AI agents and automated workloads. It provides secure authentication,
authorization, and credential management capabilities that enable users to invoke agents, and agents
to access external resources and services on behalf of users while maintaining strict security
controls and audit trails.

AgentCore identity addresses a fundamental challenge in AI agent deployment: enabling agents to
securely access user-specific data across multiple services without compromising security or user
experience. The service operates on the principle of **delegation rather than impersonation**, where
agents authenticate as themselves while carrying verifiable user context.

## Key Features

- **Inbound Authentication**: Validate access for users and applications calling agents or tools
- **Outbound Authentication**: Secure access from agents to external services on behalf of users
- **OAuth Integration**: Support for 2-legged and 3-legged OAuth flows
- **AWS IAM Integration**: Native integration with AWS identity and access management
- **Zero Trust Security**: Every request is validated regardless of source or previous trust relationships
- **Cross-Platform Support**: Works across AWS, other cloud providers, and on-premise environments

## Authentication Types

AgentCore identity supports two primary authentication patterns:

![Authentication Basics — Inbound and Outbound](images/auth_basics1.png)

![Authentication Basics — OAuth Flows](images/auth_basics2.png)

### Inbound Auth

Validates access for users and applications calling agents or tools in AgentCore runtime or gateway
targets. Supports:

- **AWS IAM**: Direct IAM-based access control
- **OAuth**: Token-based authentication without requiring IAM permissions for end users

### Outbound Auth

Enables agents to access AWS services and external resources on behalf of users:

- **AWS Resources**: Uses IAM execution roles for AWS service access
- **External Services**: OAuth 2-legged (client credentials) and 3-legged (authorization code) flows

![Authentication Basics — Summary](images/auth_basics3.png)

## How It Works

AgentCore identity implements a comprehensive workflow that orchestrates authentication and
authorization across multiple trust domains:

1. **User Authentication**: Users authenticate through existing identity providers (Cognito, Auth0, etc.)
2. **Agent Authorization**: Applications request agent access with user tokens
3. **Token Exchange**: AgentCore identity validates user tokens and issues workload access tokens
4. **Resource Access**: Agents use workload tokens to access AWS and third-party resources
5. **Delegation & Audit**: All actions maintain user context and audit trails

![How It Works](images/how_it_works.png)

## Key Benefits

- **Enhanced Security**: Zero trust authentication with fine-grained access controls
- **User Experience**: Seamless access without repeated authentication prompts
- **Audit & Compliance**: Complete audit trails for all agent actions
- **Framework Agnostic**: Works with any agent framework (Strands, LangGraph, CrewAI, etc.)
- **Scalable**: Enterprise-ready with support for multiple identity providers
- **Standards-Based**: Built on OAuth 2.0, OIDC, and industry security standards

## Architecture Integration

AgentCore identity integrates seamlessly with other AgentCore components:

- **AgentCore runtime**: Provides authentication for hosted agents
- **AgentCore gateway**: Secures access to tools and external APIs
- **AgentCore memory**: Maintains secure access to user-specific memory stores
- **Third-Party Services**: Enables secure integration with external APIs and services

## Top-level layout

| Folder | What's inside |
|:-------|:--------------|
| `01-inbound-auth/` | Protect runtime and gateway endpoints with JWTs from Cognito, Entra ID, Okta, or PingFederate |
| `02-outbound-auth/` | Give agents secure access to external APIs: OpenAI (API key), Google Calendar (3LO), GitHub (3LO), self-hosted OAuth2 |
| `03-m2m-3lo/` | Combined M2M + Auth Code flows in one runtime agent using the AgentCore CLI; Cognito inbound, GitHub + Google outbound |
| `04-entra-obo-mcp-runtime/` | Advanced: Entra ID On-Behalf-Of token exchange across two runtimes (Agent + MCP Server); user identity preserved end-to-end |
| `05-certificate-based-auth/` | Outbound `PRIVATE_KEY_JWT` client authentication (RFC 7523) with KMS-hosted signing keys for Okta and Entra ID; M2M, 3LO, and OBO flows |
| `06-okta-xaa/` | Okta Cross-App Access: an agent reaches a resource app through Okta's identity-assertion grant |
| `07-consent-portal-auth-code-flow-targets/` | Managed consent dashboard end-to-end: FastAPI BFF → agent on Runtime → Gateway → GitHub MCP server over the authorization code flow (3LO). Users connect GitHub themselves on the AWS-hosted consent portal (Entra ID or Okta) |
| `08-okta-xaa-delegation-chain/` | Okta **Cross App Access** (ID-JAG) performed by a **gateway interceptor** rather than the agent: user → BFF → Runtime → Gateway → API, with an OBO exchange on the way in and a two-leg ID-JAG on the way out. The API receives a token whose `sub` is the human and whose `act` is the agent |
| `09-agent-workload-identity/` | IAM **agent and workload identity** (preview): give a Runtime agent its own identity, so an S3 bucket policy admits one agent instead of every agent on the execution role, and CloudTrail shows which agent the role acted for |
| `obo-training/` | On-Behalf-Of training curriculum: concept guides plus worked Entra and Okta examples for agent-to-downstream and agent-via-gateway |
| [Historical Okta three-tier demo](okta-auth-three-tier-end-to-end-demo/) | Choosing between inbound authentication, workload authorization and delegated user access; replacement paths and ownership notes |
| `auth0-multi-agent-obo/` | Multi-agent RFC 8693 On-Behalf-Of token exchange via Auth0: coordinator mints attenuated tokens per sub-agent rather than forwarding the user JWT |

## How this section is organized

The section is split on two axes:

**Direction** — inbound (who can call the agent) vs outbound (what the agent can call).

**Complexity** — simple single-flow examples in `01-inbound-auth/` and `02-outbound-auth/`,
followed by combined multi-flow examples in `03-m2m-3lo/` and `04-entra-obo-mcp-runtime/`.

## Auth Pattern Quick Reference

| Pattern | Section | Use Case |
|:--------|:--------|:---------|
| Custom JWT (Cognito) | 01-inbound-auth/01 | Protect runtime with Cognito User Pool JWT |
| Custom JWT (Entra ID) | 01-inbound-auth/02 | Protect runtime/gateway with Microsoft Entra ID JWT |
| Custom JWT (Okta) | 01-inbound-auth/03 | Protect runtime/gateway with Okta JWT + scope enforcement |
| Custom JWT (PingFederate) | 01-inbound-auth/04 | Protect gateway with self-hosted PingFederate (CDK deploy) |
| API Key outbound | 02-outbound-auth/01 | Agent calls OpenAI with stored API key |
| 3LO outbound (Google) | 02-outbound-auth/02 | Confirm a read-only Calendar user grant (no calendar query) |
| 3LO outbound (GitHub) | 02-outbound-auth/03 | Confirm a GitHub user grant (no repository query) |
| M2M outbound | 02-outbound-auth/04 | Agent calls self-hosted resource server with client credentials |
| M2M + 3LO combined | 03-m2m-3lo/ | Single agent with both M2M and Auth Code outbound flows |
| Entra OBO | 04-entra-obo-mcp-runtime/ | Agent calls MCP server carrying user-delegated Graph token |
| PRIVATE_KEY_JWT (Okta + Entra) | 05-certificate-based-auth/ | KMS-signed client assertions for outbound M2M, 3LO, and OBO flows; no client secret |
| Okta Cross-App Access | 06-okta-xaa/ | Agent reaches a resource app via Okta's identity-assertion grant |
| Consent portal + authorization-code-flow MCP target | 07-consent-portal-auth-code-flow-targets/ | Hosted consent dashboard where end users grant the agent GitHub access out of band |
| Cross App Access (ID-JAG) at the gateway | 08-okta-xaa-delegation-chain/ | Gateway interceptor runs the ID-JAG legs; the agent never holds the resource credential |
| Agent and workload identity (IAM) | 09-agent-workload-identity/ | Resource policies and CloudTrail that tell apart agents sharing one execution role (`aws:OriginIdentity/Subject`) |
| Auth0 OBO (multi-agent) | auth0-multi-agent-obo/ | Coordinator mints scoped tokens per sub-agent using RFC 8693 via Auth0 |

## Finding Things

**By identity provider:**
- Cognito → `01-inbound-auth/01-inbound-auth-cognito/`, `03-m2m-3lo/`
- Microsoft Entra ID → `01-inbound-auth/02-inbound-auth-EntraID/`, `04-entra-obo-mcp-runtime/`, `05-certificate-based-auth/entra/`, `07-consent-portal-auth-code-flow-targets/`, `obo-training/`
- Okta → `01-inbound-auth/03-inbound-auth-okta/`, `05-certificate-based-auth/okta/`, `06-okta-xaa/`, `07-consent-portal-auth-code-flow-targets/`, `08-okta-xaa-delegation-chain/`, `obo-training/`
- PingFederate → `01-inbound-auth/04-inbound-auth-pingfederate/`
- Auth0 → `auth0-multi-agent-obo/`

**By external API:**
- OpenAI → `02-outbound-auth/01-outbound-auth-openai/`
- Google Calendar → `02-outbound-auth/02-outbound-auth-3lo/`, `03-m2m-3lo/`
- GitHub → `02-outbound-auth/03-outbound-auth-github/` (consent check), `03-m2m-3lo/`, `07-consent-portal-auth-code-flow-targets/` (MCP server via Gateway)
- Microsoft Graph → `04-entra-obo-mcp-runtime/`, `obo-training/`

**By deployment method:**
- AgentCore CLI v1 (`agentcore create/deploy`) → `03-m2m-3lo/`, `06-okta-xaa/`, `07-consent-portal-auth-code-flow-targets/`, `08-okta-xaa-delegation-chain/`
- AgentCore CLI v0 (`@aws/agentcore@0.30.0`, not yet moved to v1) → `obo-training/3-examples/`
- Python SDK (`boto3` `bedrock-agentcore-control`) → all other folders
- AWS CDK → `01-inbound-auth/04-inbound-auth-pingfederate/`

**By end-user experience:**
- Hosted consent dashboard (AWS-managed, no consent UI to build) → `07-consent-portal-auth-code-flow-targets/`
- Single-user loopback consent check → [Google Calendar or GitHub](02-outbound-auth/DELEGATED_CONSENT.md)
- No user interaction (M2M / OBO) → `03-m2m-3lo/`, `04-entra-obo-mcp-runtime/`, `obo-training/`

## Prerequisites

- Python 3.10+
- AWS CLI configured with credentials
- Node.js 20.12+ and the `@aws/agentcore` npm package, CLI 1.3.0 or later 1.x (for `03-m2m-3lo/`, `06-okta-xaa/`, `07-consent-portal-auth-code-flow-targets/`, and `08-okta-xaa-delegation-chain/`)
- `obo-training/3-examples/` still uses AgentCore CLI v0 (`@aws/agentcore@0.30.0`); follow the install and version check in its own READMEs
- AWS CDK (`npm install -g aws-cdk`) for `04-inbound-auth-pingfederate/`, and for any folder deployed with the AgentCore CLI
- boto3/botocore **≥ 1.44.17** and `bedrock-agentcore` **≥ 1.30.0** for `09-agent-workload-identity/` — earlier releases have no IAM workload identity APIs, and earlier SDKs don't attach the agent's identity to its credentials
- boto3/botocore **≥ 1.43.88** for `07-consent-portal-auth-code-flow-targets/` — earlier releases have no consent-portal operations in the `bedrock-agentcore-control` model
- Bedrock model access: enable `claude-haiku-4-5` and/or `claude-sonnet-4-5` in the Bedrock console
- identity provider accounts as needed (see individual sub-folder READMEs)

## Running the Python Scripts

Each sub-folder is self-contained. Install dependencies and run:

```bash
# Inbound auth — Cognito
cd 01-inbound-auth/01-inbound-auth-cognito/
pip install -r requirements.txt
python inbound_auth_runtime.py

# Inbound auth — Entra ID
cd 01-inbound-auth/02-inbound-auth-EntraID/
python -m pip install -r requirements.txt
python check_inbound.py --help  # checks a supplied Runtime; no deployment


# Inbound auth — Okta
cd 01-inbound-auth/03-inbound-auth-okta/
pip install -r requirements.txt
python okta_inbound_auth.py           # Tutorial 1: runtime
python okta_gateway_auth.py           # Tutorial 2: gateway

# Outbound auth — OpenAI (API key)
cd 02-outbound-auth/01-outbound-auth-openai/
pip install -r requirements.txt
python outbound_auth_runtime.py

# Outbound auth — Google 3LO
cd 02-outbound-auth/
# See DELEGATED_CONSENT.md for owner-managed provider prerequisites
python delegated_consent.py --help

# Self-hosted OAuth example (from the auth tutorial root)
cd 02-outbound-auth/04-outbound-auth-self-hosted/
pip install -r requirements.txt
bash create_cognito.sh
python self_hosted_agent_oauth.py

# M2M + 3LO combined (AgentCore CLI)
cd 03-m2m-3lo/
pip install -r requirements.txt
python setup_cognito.py
# ... see 03-m2m-3lo/README.md for full steps

# Entra OBO + MCP runtime
cd 04-entra-obo-mcp-runtime/
# See README.md: build the two ARM64 images and create a fresh runtimes.yaml stack.

# Consent portal + GitHub MCP server (multi-step; see its README)
cd 07-consent-portal-auth-code-flow-targets/
cp config.example.env .env
pip install -r requirements.txt
python deploy/00_create_entra_apps.py     # or 00_create_okta_apps.py
python deploy/01_create_gateway.py --entra
python deploy/02_create_portal.py --entra
# ... see 07-consent-portal-auth-code-flow-targets/README.md for the remaining steps

# PRIVATE_KEY_JWT — Okta (M2M + OBO)
cd 05-certificate-based-auth/okta/
pip install -r requirements.txt
# One-time setup: python setup/00_provision_signing_key.py ... (see okta/README.md)
python outbound_private_key_jwt_m2m.py
python outbound_private_key_jwt_obo.py

# PRIVATE_KEY_JWT — Entra ID (M2M + OBO)
cd 05-certificate-based-auth/entra/
pip install -r requirements.txt
# One-time setup: python setup/00_provision_signing_key.py ... (see entra/README.md)
python outbound_private_key_jwt_m2m.py
python outbound_private_key_jwt_obo.py
```

## AgentCore CLI

The AgentCore CLI supports both inbound and outbound auth configuration. `03-m2m-3lo/`, `06-okta-xaa/`, `07-consent-portal-auth-code-flow-targets/`, `08-okta-xaa-delegation-chain/` and the examples below use CLI v1, version 1.3.0 or later (`obo-training/3-examples/` has not moved yet and still uses CLI v0, `@aws/agentcore@0.30.0`, with commands that v1 does not have). Install it:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

### Inbound auth — protect a runtime with a JWT authorizer

Pass `--authorizer-type CUSTOM_JWT` with an `--authorizer-configuration` when adding a runtime to require bearer token authentication
on every inbound request. The runtime's code lives in `app/<name>/` of the project:

```bash
agentcore create --name MyProject --skip-git
cd MyProject
mkdir -p app/MyAgent   # put main.py and pyproject.toml here

export RUNTIME_AUTHORIZER=$(printf '{"customJwtAuthorizer":{"discoveryUrl":"%s","allowedClients":["%s"]}}' \
  "$COGNITO_DISCOVERY_URL" "$COGNITO_CLIENT_ID")

agentcore add runtime \
  --name MyAgent \
  --language python \
  --authorizer-type CUSTOM_JWT \
  --authorizer-configuration "$RUNTIME_AUTHORIZER"

agentcore deploy
```

> [!NOTE]
> The `.gitignore` that `agentcore create` writes re-includes `agentcore/.cli/deployed-state.json`, which records your account ID and resource ARNs. Delete that `!agentcore/.cli/deployed-state.json` line before you commit a project.

### Outbound auth — store credentials for agents to call external APIs

Secrets are read from stdin (`-`) or a file (`file://path`); the CLI rejects them as plain arguments, keeps them in the gitignored `agentcore/.env.local`, and stores them in AgentCore Identity on deploy.

Store an API key (e.g. OpenAI):

```bash
printf '%s' "$OPENAI_API_KEY" | agentcore add credentials api-key \
  --name OpenAIKey \
  --api-key -
```

Store OAuth2 client credentials for M2M (machine-to-machine) access:

```bash
printf '%s' "$GITHUB_CLIENT_SECRET" | agentcore add credentials oauth \
  --name GitHubM2M \
  --discovery-url $GITHUB_DISCOVERY_URL \
  --client-id $GITHUB_CLIENT_ID \
  --scopes repo read:user \
  --client-secret -
```

Then deploy to provision all configured resources:

```bash
agentcore deploy
```

See [`03-m2m-3lo/README.md`](03-m2m-3lo/README.md) for a complete end-to-end walkthrough
using the CLI with both M2M and Auth Code (3LO) flows in one runtime agent.
Most other tutorials in this section use boto3 directly — OBO token exchange, PingFederate
CDK deployment, and 3LO consent flows require SDK-level control not available via the CLI.

## Resources

- [AgentCore identity overview](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html)
- [Inbound auth configuration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/inbound-auth.html)
- [Outbound auth configuration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/outbound-auth.html)
- [On-Behalf-Of token exchange](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/on-behalf-of-token-exchange.html)
- [PRIVATE_KEY_JWT client authentication](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/private-key-jwt.html)
