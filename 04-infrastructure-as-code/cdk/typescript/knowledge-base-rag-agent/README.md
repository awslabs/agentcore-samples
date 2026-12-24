# Knowledge Base RAG Agent

An AWS CDK (TypeScript) sample that deploys a conversational AI agent on Amazon
Bedrock AgentCore, with a managed Bedrock knowledge base, AgentCore Memory, a
Cognito-protected REST API and a web console.

> **This is sample code, for non-production usage.** You should work with your
> security and legal teams to meet your organizational security, regulatory and
> compliance requirements before deployment. See [Security](#security) for what
> this sample does and does not cover.

## Table of Contents

- [Architecture Overview](#architecture-overview)
- [Quick Start](#quick-start)
- [Managing the Knowledge Base](#managing-the-knowledge-base)
- [Testing Your Deployment](#testing-your-deployment)
- [Observability](#observability)
- [Customization](#customization)
- [Development Checks](#development-checks)
- [Troubleshooting](#troubleshooting)
- [Security](#security)
- [Cost Estimation](#cost-estimation)
- [Cleanup](#cleanup)
- [Additional Resources](#additional-resources)

## Architecture Overview

The sample deploys:

- **AgentCore Runtime**: a Strands agent deployed as direct code (a zip of the
  agent and its Linux arm64 dependencies, on the AgentCore-managed Python 3.13
  runtime), using Claude Sonnet 5.5 through a cross-Region inference profile.
- **AgentCore Memory**: the agent reads the session's recent turns back
  (short-term memory) and searches facts and preferences extracted from earlier
  conversations (long-term memory, available a minute or more after a turn).
  Every long-term namespace starts with the user's ID, and the agent searches
  only the caller's.
- **Managed knowledge base**: an Amazon Bedrock managed knowledge base. Bedrock
  runs the embedding model and the vector store, encrypted with the sample's KMS
  key. Documents come from an S3 data source.
- **REST API**: API Gateway with a Cognito authorizer, and a Lambda function
  that calls the runtime with the signed-in user's access token.
- **Web console**: a Next.js chat interface served from S3 through CloudFront.
- **Bedrock Guardrail**: prompt attack, content, profanity and sensitive
  information filters on every model call.
- **Observability**: X-Ray tracing and runtime application and usage logs.

```
┌──────────────────────────────────────────────────────────────┐
│                 Web Console (CloudFront + S3)                │
└──────────────────────────────────────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────┐
│       API Gateway (Cognito authorizer) → Chat Lambda         │
└──────────────────────────────────────────────────────────────┘
                               │  user's OAuth access token
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                     AgentCore Runtime                        │
│     Strands agent, direct code deploy, Python 3.13 (arm64)   │
│     Claude Sonnet 5.5 · X-Ray traces · runtime logs          │
└──────────────────────────────────────────────────────────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
   ┌──────────────────┐ ┌──────────────┐ ┌───────────────────┐
   │ AgentCore Memory │ │   Managed    │ │ S3 document bucket│
   │   (STM + LTM)    │ │ knowledge    │◀│  (data source)    │
   │                  │ │    base      │ │                   │
   └──────────────────┘ └──────────────┘ └───────────────────┘
```

See the [Architecture Guide](docs/ARCHITECTURE.md) for the stacks and data flow.

## Quick Start

### Prerequisites

- An AWS account with Amazon Bedrock access in your Region
- AWS CLI v2, configured with credentials for that account
- Node.js 24.8.0+ and npm 10+
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which packages
  the agent's Python dependencies for Linux arm64. Docker is not needed.
- `jq`, used by the deployment scripts

Run `./scripts/check-prerequisites.sh` to check them.

### Deployment

1. **Clone and check prerequisites**:

   ```bash
   git clone https://github.com/awslabs/agentcore-samples.git
   cd agentcore-samples/04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent
   ./scripts/check-prerequisites.sh
   ```

2. **Turn on CloudWatch Transaction Search** (once per account and Region).
   Agent tracing needs it, and the deploy stops if it is off:

   ```bash
   ./scripts/enable-transaction-search.sh --dry-run   # show what it changes
   ./scripts/enable-transaction-search.sh
   ```

   To deploy without tracing instead, set `ENABLE_TRACING=false`.

3. **Deploy**:

   ```bash
   ./scripts/deploy.sh
   ```

   The script installs dependencies, builds the web console, bootstraps CDK and
   deploys every stack. A first deploy takes about 30 to 40 minutes; the managed
   knowledge base alone takes about 20.

4. **Upload documents** (see
   [Managing the Knowledge Base](#managing-the-knowledge-base)):

   ```bash
   ./scripts/upload-documents.sh --examples --wait
   ```

5. **Sign in**: open the CloudFront URL from the deployment output. The deploy
   prints the initial user's email at the end, and the command that reads the
   password from Secrets Manager (`KnowledgeBaseRagAgent/InitialUserPassword`).
   The password is temporary: at first sign-in the web console asks you to
   choose a new one (within 7 days, Cognito's temporary password limit).

## Managing the Knowledge Base

The deploy creates an empty knowledge base. Upload documents to its S3 bucket,
then sync:

```bash
# Upload the example documents and wait for the sync to finish
./scripts/upload-documents.sh --examples --wait

# Or upload your own documents
./scripts/upload-documents.sh your-documents/ --wait

# Sync again without uploading
./scripts/upload-documents.sh --sync-only
```

To upload by hand:

```bash
BUCKET_NAME=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)
aws s3 cp your-documents/ "s3://$BUCKET_NAME/" --recursive
./scripts/upload-documents.sh --sync-only
```

See [Knowledge Base Examples](docs/knowledge-base-examples/README.md) for the
sample documents.

## Testing Your Deployment

### Web interface

1. Open the CloudFront URL from the deployment output and sign in.
2. Ask questions the example documents answer:
   - "What is Amazon Bedrock AgentCore and what does its runtime provide?"
   - "What memory strategies does AgentCore support?"

The agent searches the knowledge base and names the documents it used.

### API

The chat endpoint needs two tokens from Cognito: the **ID token** in
`Authorization`, checked by the API Gateway authorizer, and the **access token**
in `X-AgentCore-Token`, which the chat Lambda passes to AgentCore Runtime.

```bash
API_URL=$(aws ssm get-parameter --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)
API_URL=${API_URL%/}

# Health check (no auth)
curl "$API_URL/api/health"

# Chat
curl -X POST "$API_URL/api/chat/invoke" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -H "X-AgentCore-Token: $ACCESS_TOKEN" \
  -d '{"message": "What is Amazon Bedrock AgentCore?"}'
```

See the [API Usage Guide](docs/API_USAGE.md) for getting the tokens and for
Python and JavaScript examples.

## Observability

- **Traces**: the agent runs under `opentelemetry-instrument` (AWS Distro for
  OpenTelemetry) and the runtime sends X-Ray traces to CloudWatch. View them in
  CloudWatch → Application Signals → Transaction Search, or the CloudWatch GenAI
  Observability page.
- **Runtime logs**: application logs (one per invocation) and usage logs
  (per-session resource use) go to
  `/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent`. The agent's own
  output goes to `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`.
- **API and Lambda logs**: `/aws/apigateway/AgentCoreApi` and
  `/aws/lambda/AgentCoreApi-Chat`.
- **Dashboard and alarms**: the `Knowledge-Base-RAG-Agent` CloudWatch dashboard,
  with alarms sent to the SNS topic subscribed to `ALERT_EMAIL`.

All log groups are kept for one week (the network log group for one month) and
encrypted with the sample's KMS key.

## Customization

| What                      | Where                                                                         |
| ------------------------- | ----------------------------------------------------------------------------- |
| Agent instructions        | `infrastructure/agent/src/agent.py`                                           |
| Agent tools               | `infrastructure/agent/src/tools/`                                             |
| Agent Python dependencies | `infrastructure/agent/requirements.txt` (each needs a Linux arm64 wheel)      |
| Model                     | `AGENTCORE_MODEL_ID` (see [Model Configuration](docs/MODEL_CONFIGURATION.md)) |
| Memory strategies         | `infrastructure/lib/stacks/agentcore-memory-stack.ts`                         |
| Knowledge base content    | the S3 bucket, then `./scripts/upload-documents.sh --sync-only`               |
| Web interface             | `web-console/`                                                                |
| API routes                | `infrastructure/lib/stacks/api-stack.ts`                                      |

Deployment settings are environment variables; `infrastructure/.env.example`
lists them.

## Development Checks

From a clean checkout, these run every check the sample has. The repository's CI
runs the same commands on each pull request that changes the sample
(`.github/workflows/kb-rag-agent-checks.yml`).

```bash
npm ci
npm test               # builds the web console, then runs the infrastructure and web Jest suites
npm run type-check
npm run lint:check
npm run format:check

# Agent unit tests (Python 3.13, uv)
cd infrastructure/agent
uv run --no-project --python 3.13 --with-requirements requirements.txt --with pytest python -m pytest -q tests
```

The infrastructure suites synthesize every stack, so they need the web console
build; `npm test` does that first.

## Troubleshooting

**Deploy stops with "CloudWatch Transaction Search is not enabled"**: run
`./scripts/enable-transaction-search.sh`, or deploy with `ENABLE_TRACING=false`.

**Synth fails with "Bundling the AgentCore agent needs uv on PATH"**: install
[uv](https://docs.astral.sh/uv/getting-started/installation/). The agent package
is built with `uv pip install --python-platform aarch64-manylinux2014`.

**Synth fails with a dependency that has no matching distribution**: a package
in `infrastructure/agent/requirements.txt` has no prebuilt Linux arm64 wheel.
Pick another version or another package.

**The agent says the model "has reached the end of its life"**: the model in
`AGENTCORE_MODEL_ID` is retired. List active models with
`aws bedrock list-foundation-models --by-provider anthropic` and redeploy the
runtime stack.

**The agent answers but doesn't use the documents**: check the sync finished
(`./scripts/upload-documents.sh --sync-only --wait`) and that the bucket has
documents.

**CDK bootstrap required**: `npx cdk bootstrap aws://ACCOUNT-ID/REGION`.

See the [Troubleshooting Guide](docs/TROUBLESHOOTING.md) for more.

## Security

What the sample does:

- **Authentication**: Cognito user pool (12-character password policy, self
  sign-up off: only an administrator creates users) with an API Gateway Cognito
  authorizer. AgentCore Runtime validates the user's access token itself; the
  chat Lambda holds no Bedrock or AgentCore permissions.
- **Per-user isolation**: the agent verifies the access token's signature and
  takes the user from it, not from the request, and refuses a session that isn't
  the caller's. The chat Lambda refuses an access token that belongs to a
  different user than the ID token.
- **Guardrail**: a Bedrock Guardrail blocks prompt attacks (in the user's
  message and in retrieved passages), harmful content, profanity and
  credentials, and masks email addresses and phone numbers.
- **Edge**: API Gateway validates the chat request body and throttles every
  caller; CloudFront sends HSTS, a content security policy and anti-framing
  headers, and logs access (us-east-1).
- **Supply chain**: the agent's Python packages install from a hash-pinned lock
  (`infrastructure/agent/requirements.lock`); regenerate it with
  `scripts/lock-agent-requirements.sh` after changing `requirements.txt`.
- **Encryption at rest**: one customer managed KMS key, with rotation, for the
  S3 buckets that hold data, the managed knowledge base's vector store,
  AgentCore Memory, both DynamoDB tables, every log group, the initial-user
  secret and the alert SNS topic. The access logs bucket uses SSE-S3, which S3
  log delivery requires.
- **Encryption in transit**: every bucket denies non-TLS requests; CloudFront
  serves HTTPS only.
- **Least privilege**: each role is scoped to the resources the sample creates
  (the configured model, this knowledge base, this memory, this key, these
  tables). A unit test synthesizes every stack and fails on any wildcard grant
  outside a short allowlist of actions that don't support resource-level
  permissions.
- **Service role trust**: the runtime, memory and knowledge base roles trust
  their service only for this account, with `aws:SourceAccount` and
  `aws:SourceArn` conditions.
- **Logging**: S3 server access logs from every bucket, API Gateway access logs,
  runtime and Lambda logs, X-Ray traces. API Gateway full request/response
  logging is off, so chat messages and tokens are not written to logs.
- **Public access**: every bucket blocks public access; the website bucket is
  reachable only through CloudFront Origin Access Control.

What it leaves to you before production use:

- Multi-factor authentication for Cognito users, and your own identity provider.
- AWS WAF on CloudFront and API Gateway.
- `RemovalPolicy.RETAIN` on data stores (this sample deletes most of them on
  `cdk destroy`).
- Your organization's logging retention, alerting and incident response
  requirements.

See the [Security Guide](docs/SECURITY.md) for validation commands.

## Cost Estimation

The sample's resources bill on usage, except a few that bill by the hour while
deployed. Expect the hourly ones to dominate a demo that is mostly idle:

| Billed while deployed           | Notes                                   |
| ------------------------------- | --------------------------------------- |
| NAT gateway                     | One gateway, plus data processed        |
| KMS key                         | One customer managed key, plus requests |
| CloudWatch dashboard and alarms |                                         |

| Billed by use                                 | Notes                                                                          |
| --------------------------------------------- | ------------------------------------------------------------------------------ |
| Amazon Bedrock model tokens                   | Claude Sonnet 5.5 input and output tokens, the largest cost for an active demo |
| Managed knowledge base                        | Ingestion, storage and retrieval                                               |
| AgentCore Runtime and Memory                  | Per session and per memory event                                               |
| Lambda, API Gateway, DynamoDB, S3, CloudFront | Small at demo volumes                                                          |
| X-Ray spans and CloudWatch Logs               | Ingestion and storage; spans are indexed by Transaction Search                 |

Price your expected usage with the
[AWS Pricing Calculator](https://calculator.aws), and run `cdk destroy` when you
finish.

## Cleanup

```bash
cd infrastructure
npx cdk destroy --all
```

The data bucket and the DynamoDB tables use `RemovalPolicy.RETAIN` and remain
after `cdk destroy`; delete them from the console or CLI if you don't need them.
Transaction Search stays enabled for the account and Region.

## Additional Resources

- [API Usage Guide](docs/API_USAGE.md): getting tokens and calling the API
- [Model Configuration Guide](docs/MODEL_CONFIGURATION.md): models and inference
  profiles
- [Knowledge Base Examples](docs/knowledge-base-examples/): sample documents
- [Architecture Guide](docs/ARCHITECTURE.md): stacks and data flow
- [Deployment Guide](docs/DEPLOYMENT.md): step-by-step deployment
- [Troubleshooting Guide](docs/TROUBLESHOOTING.md): common problems
- [Security Guide](docs/SECURITY.md): security controls and how to check them

## License

This project is licensed under the Apache License 2.0; see the
[LICENSE](LICENSE) file.
