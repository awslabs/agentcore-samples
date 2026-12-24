# Knowledge Base RAG Agent

## Overview

An AWS CDK (TypeScript) sample that deploys a conversational AI agent on Amazon
Bedrock AgentCore, with a managed Bedrock knowledge base, AgentCore Memory, a
Cognito-protected REST API and a web console.

> **This is sample code, for non-production usage.** You should work with your
> security and legal teams to meet your organizational security, regulatory and
> compliance requirements before deployment. See [Security](#security) for what
> this sample does and does not cover.

## Table of Contents

- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Quick Start](#quick-start)
- [Upgrading from an Earlier Version](#upgrading-from-an-earlier-version)
- [Managing the Knowledge Base](#managing-the-knowledge-base)
- [Testing Your Deployment](#testing-your-deployment)
- [Sample Prompts](#sample-prompts)
- [Observability](#observability)
- [Customization](#customization)
- [Development Checks](#development-checks)
- [Troubleshooting](#troubleshooting)
- [Security](#security)
- [Cost Estimation](#cost-estimation)
- [Cleanup](#cleanup)
- [Additional Resources](#additional-resources)

## Architecture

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
  that calls the runtime with the signed-in user's access token. A DynamoDB
  table records which user owns each chat session.
- **Web console**: a Next.js chat interface served from S3 through CloudFront.
- **Bedrock Guardrail**: prompt attack, content, profanity and sensitive
  information filters on the user's message and the model's reply.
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

## Prerequisites

- An AWS account with Amazon Bedrock access in your Region
- AWS CLI v2, configured with credentials for that account
- Node.js 24.8.0+ and npm 10+
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which packages
  the agent's Python dependencies for Linux arm64. Docker is not needed.
- `jq`, used by the deployment scripts

Run `./scripts/check-prerequisites.sh` to check them.

## Quick Start

Run every command from the sample folder
(`04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent`).

1. **Clone and check prerequisites**:

   ```bash
   git clone https://github.com/awslabs/agentcore-samples.git
   cd agentcore-samples/04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent
   ./scripts/check-prerequisites.sh
   ```

2. **Choose settings (optional)**: copy `infrastructure/.env.example` to
   `infrastructure/.env` and edit it. See
   [Deployment settings](docs/DEPLOYMENT.md#13-deployment-settings).

3. **Turn on CloudWatch Transaction Search** (once per account and Region).
   Agent tracing needs it, and the deploy stops if it is off:

   ```bash
   ./scripts/enable-transaction-search.sh --dry-run   # show what it changes
   ./scripts/enable-transaction-search.sh
   ```

   To deploy without tracing instead, set `ENABLE_TRACING=false` in the shell or
   in `infrastructure/.env`.

4. **Deploy**:

   ```bash
   ./scripts/deploy.sh
   ```

   The script installs dependencies with `npm ci`, builds the web console and
   the agent package, bootstraps CDK and deploys the stacks in order. A first
   deploy takes about 30 to 40 minutes; the managed knowledge base alone takes
   about 20.

5. **Upload documents** (see
   [Managing the Knowledge Base](#managing-the-knowledge-base)):

   ```bash
   ./scripts/upload-documents.sh --examples --wait
   ```

6. **Sign in**: open the CloudFront URL from the deployment output. The deploy
   prints the initial user's email at the end, and the command that reads the
   password from Secrets Manager (`KnowledgeBaseRagAgent/InitialUserPassword`).
   The password is temporary: at first sign-in the web console asks you to
   choose a new one (within 7 days, Cognito's temporary password limit).

## Upgrading from an Earlier Version

The previous version of this sample used OpenSearch Serverless
(`AgentCoreOpenSearchStack`). This version can't be deployed over it:
`deploy.sh` stops if `AgentCoreOpenSearchStack` exists, or if the table
`AgentCore-Sessions` exists without `AgentCoreDatabaseStack`. Destroy the old
deployment, delete its retained tables, then deploy this version and upload your
documents again. The
[Deployment Guide](docs/DEPLOYMENT.md#upgrading-from-an-earlier-version) has the
steps.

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

The bucket is not versioned, and `cdk destroy` deletes it with its documents.
Keep your own copy of anything you upload.

See [Knowledge Base Examples](docs/knowledge-base-examples/README.md) for the
sample documents.

## Testing Your Deployment

### Web interface

1. Open the CloudFront URL from the deployment output and sign in.
2. Ask one of the [Sample Prompts](#sample-prompts).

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

# Chat: omit sessionId on the first message
curl -X POST "$API_URL/api/chat/invoke" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $ID_TOKEN" \
  -H "X-AgentCore-Token: $ACCESS_TOKEN" \
  -d '{"message": "What is Amazon Bedrock AgentCore?"}'
```

The response holds a `sessionId`. Send it with follow-up messages to continue
the conversation. See the [API Usage Guide](docs/API_USAGE.md) for getting the
tokens and for Python and JavaScript examples.

## Sample Prompts

After uploading the example documents
(`./scripts/upload-documents.sh --examples --wait`), try these in the web
console:

1. "What is the project ID of Phoenix Rising, and who is its lead engineer?"
   (from `test-kb-document.md`)
2. "How does AgentCore differ from classic Bedrock Agents?" (from
   `bedrock-agentcore-guide.md`)
3. "What memory strategies does AgentCore support?", then, in the same chat,
   "Which of those would remember how I like my answers formatted?" The second
   question works only because the agent reads the earlier turn back.
4. "What are good practices for asking the assistant questions?" (from
   `getting-started.md`)
5. Long-term memory: say "I prefer answers as short bullet lists." Wait a minute
   or two, choose **Clear** to start a new conversation, then ask "How do I get
   started with AgentCore?" The answer should follow your preference, which the
   agent found in long-term memory rather than in this conversation.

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
  `/aws/lambda/AgentCoreApi-Chat`. The chat Lambda logs message lengths and
  truncated IDs, not message text.
- **Dashboard and alarms**: the `Knowledge-Base-RAG-Agent` CloudWatch dashboard,
  with alarms sent to the SNS topic subscribed to `ALERT_EMAIL`.

All log groups are kept for one week and encrypted with the sample's KMS key.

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

Deployment settings go in `infrastructure/.env`; `infrastructure/.env.example`
lists them. A value set in the shell wins over the file.

## Development Checks

These are the checks CI runs. The repository's CI runs them on each pull request
that changes the sample (`.github/workflows/kb-rag-agent-checks.yml`). From the
sample folder:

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

**Deploy stops because `AgentCoreOpenSearchStack` or the `AgentCore-Sessions`
table already exists**: an earlier version of the sample is deployed. See
[Upgrading from an Earlier Version](#upgrading-from-an-earlier-version).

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
  different user than the ID token, and a session ID it didn't create for the
  caller.
- **Guardrail**: a Bedrock Guardrail checks the user's latest message for prompt
  attacks, and checks that message and the model's reply for harmful content,
  profanity and credentials. It masks email addresses and phone numbers.
  Bedrock's prompt attack filter does not evaluate tool results, so knowledge
  base passages are not checked for prompt attacks: upload only documents you
  trust.
- **Edge**: API Gateway validates the chat request body and throttles every
  caller; CloudFront sends HSTS, a content security policy and anti-framing
  headers, and logs access (us-east-1).
- **Supply chain**: the agent's Python packages install from a hash-pinned lock
  (`infrastructure/agent/requirements.lock`); regenerate it with
  `scripts/lock-agent-requirements.sh` after changing `requirements.txt`.
- **Encryption at rest**: one customer managed KMS key, with rotation, for the
  knowledge base and website buckets, the managed knowledge base's vector store,
  AgentCore Memory, the DynamoDB table, every log group, the initial-user secret
  and the alert SNS topic. The access logs bucket uses SSE-S3, which S3 log
  delivery requires.
- **Encryption in transit**: every bucket denies non-TLS requests; CloudFront
  serves HTTPS only.
- **Least privilege**: each role is scoped to the resources the sample creates
  (the configured model, this knowledge base, this memory, this key, this
  table). A unit test synthesizes every stack and fails on any wildcard grant
  outside a short allowlist of actions that don't support resource-level
  permissions.
- **Service role trust**: the runtime, memory and knowledge base roles trust
  their service only for this account, with `aws:SourceAccount` and
  `aws:SourceArn` conditions.
- **Logging**: S3 server access logs from every bucket, API Gateway access logs,
  runtime and Lambda logs, X-Ray traces. API Gateway full request/response
  logging is off, and the chat Lambda logs lengths and truncated IDs, so chat
  messages and tokens are not written to logs.
- **Public access**: every bucket blocks public access; the website bucket is
  reachable only through CloudFront Origin Access Control.

What it leaves to you before production use:

- Multi-factor authentication for Cognito users, and your own identity provider.
- AWS WAF on CloudFront and API Gateway.
- `RemovalPolicy.RETAIN` and versioning on data stores (this sample deletes the
  knowledge base bucket and its documents on `cdk destroy`).
- Vetting the documents you upload, since passages are not screened for prompt
  attacks.
- Allowed CORS origins, if another origin calls the API (`CORS_ORIGINS`).
- Your organization's logging retention, alerting and incident response
  requirements.

See the [Security Guide](docs/SECURITY.md) for validation commands.

## Cost Estimation

The sample's resources bill on usage, except a few that bill while deployed.
Expect token use to dominate an active demo:

| Billed while deployed           | Notes                                   |
| ------------------------------- | --------------------------------------- |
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
[AWS Pricing Calculator](https://calculator.aws), and clean up when you finish.

## Cleanup

Use the same AWS account and Region as the deploy. From the sample folder:

```bash
# Note the KMS key before the stacks (and its SSM parameter) are deleted
KEY_ARN=$(aws ssm get-parameter --name /AgentCoreTemplate/EncryptionKeyArn \
  --query 'Parameter.Value' --output text)

cd infrastructure
npx cdk destroy --all

# The sessions table is retained; delete it
aws dynamodb delete-table --table-name AgentCore-Sessions

# The KMS key is retained; schedule its deletion (7 to 30 days)
aws kms schedule-key-deletion --key-id "$KEY_ARN" --pending-window-in-days 7
```

`cdk destroy` deletes the stacks' resources, including the knowledge base bucket
with its documents, the website and access logs buckets, the user pool and the
initial-user secret. Two resources remain:

- The `AgentCore-Sessions` DynamoDB table (`RemovalPolicy.RETAIN`). It holds
  only session IDs, user IDs and timestamps.
- The KMS key. CDK retains KMS keys by default. Delete the table before the key:
  once the key is gone, data it encrypted can't be read.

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
