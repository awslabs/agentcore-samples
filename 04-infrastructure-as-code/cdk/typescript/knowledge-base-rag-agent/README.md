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
  Every long-term namespace includes the user's ID, and the agent searches only
  the caller's.
- **Managed knowledge base**: an Amazon Bedrock managed knowledge base. Bedrock
  runs the embedding model and the vector store, encrypted with the sample's KMS
  key. Documents come from an S3 data source.
- **REST API**: API Gateway with a Cognito authorizer, and a Lambda function
  that calls the runtime with the signed-in user's access token. A DynamoDB
  table records which user owns each chat session.
- **Web console**: a Next.js chat interface served from S3 through CloudFront.
- **Bedrock Guardrail**: prompt attack, content, profanity and sensitive
  information filters on the user's message and the model's reply.
- **Observability**: X-Ray tracing and AgentCore usage logs.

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
   [Deployment settings](docs/DEPLOYMENT.md#13-deployment-settings). A Region
   set there (`AWS_REGION`) applies to every script in these steps and to CDK.
   The `aws` commands you run by hand in this README pass
   `--region "$AWS_REGION"`, so set it in the shell too
   (`export AWS_REGION=<your Region>`).

   The default model is a `us.` inference profile, which Bedrock offers in US
   Regions (and a few others). Before deploying, `deploy.sh` asks Bedrock
   whether the profile or model in `AGENTCORE_MODEL_ID` exists in the deploy
   Region, and stops if it doesn't. It also stops on a model that Bedrock offers
   only through inference profiles, and names a profile to use. Outside the US,
   set a profile Bedrock offers there, such as a `global.` one (see
   [Model Configuration](docs/MODEL_CONFIGURATION.md)).

3. **Turn on CloudWatch Transaction Search** (once per account and Region).
   Agent tracing needs it, and the deploy stops if it is off:

   ```bash
   ./scripts/enable-transaction-search.sh --dry-run   # show what it changes
   ./scripts/enable-transaction-search.sh
   ```

   To deploy without tracing instead, set `ENABLE_TRACING=false` in
   `infrastructure/.env`, or run `ENABLE_TRACING=false ./scripts/deploy.sh`.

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
`AgentCore-Sessions` exists without `AgentCoreDatabaseStack`. Delete the old
stacks by name with the AWS CLI (you don't need the old checkout), delete its
retained tables, schedule deletion of its retained KMS key, then deploy this
version and upload your documents again. The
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

`--wait` waits while the sync job is starting or running, for up to 10 minutes.
It exits 0 when the job completes, and 1 if the job fails or stops (it prints
the reasons) or is still running after 10 minutes. Without `--wait`, the script
starts the sync and returns; a sync takes a few minutes.

To upload by hand (set `AWS_REGION` in the shell to your deploy Region first).
Keep `--no-follow-symlinks`: without it, a link in the folder uploads the file
it points to, and every signed-in user can then ask about it.

```bash
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)
aws s3 cp your-documents/ "s3://$BUCKET_NAME/" --recursive --no-follow-symlinks \
  --region "$AWS_REGION"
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
API_URL=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/ApiEndpoint \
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
the conversation. If the agent refuses the request or fails, the API returns 502
with `error` and `message`; a guardrail refusal is a normal 200 reply. Any other
internal error, such as DynamoDB being unavailable, returns 500. The session is
recorded only when the agent answers. See the
[API Usage Guide](docs/API_USAGE.md) for getting the tokens, the status codes,
and Python and JavaScript examples.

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
- **Runtime logs**: AgentCore usage logs (per-session resource use) go to
  `/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent`. The runtime
  doesn't deliver AgentCore application logs, which record each request's
  prompt; to debug with them, add an `APPLICATION_LOGS` entry to the runtime's
  `loggingConfigs` (`infrastructure/lib/stacks/agentcore-runtime-stack.ts`) in a
  non-production account. The agent's own output goes to
  `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`: truncated IDs and
  errors, no chat text.
- **API and Lambda logs**: `/aws/apigateway/AgentCoreApi` (access logs),
  `API-Gateway-Execution-Logs_<api-id>/v1` (execution logs) and
  `/aws/lambda/AgentCoreApi-Chat`. The chat Lambda logs message lengths and
  truncated IDs, not message text or the user's email.
- **Dashboard and alarms**: the `Knowledge-Base-RAG-Agent` CloudWatch dashboard,
  with alarms sent to an SNS topic. The topic emails `ALERT_EMAIL`, or
  `admin@example.com` if it isn't set. Alarm email arrives only after the
  recipient confirms the SNS subscription.

The log groups the stacks create are kept for one week and encrypted with the
sample's KMS key. Two kinds are not: the account-wide `aws/spans` group, where
traces go, and the log groups of the Lambda functions CDK adds to empty buckets
on delete (S3 auto-delete), which have no retention.

## Customization

| What                      | Where                                                                                |
| ------------------------- | ------------------------------------------------------------------------------------ |
| Agent instructions        | `infrastructure/agent/src/agent.py`                                                  |
| Agent tools               | `infrastructure/agent/src/tools/`                                                    |
| Agent Python dependencies | `infrastructure/agent/requirements.txt`, then `./scripts/lock-agent-requirements.sh` |
| Model                     | `AGENTCORE_MODEL_ID` (see [Model Configuration](docs/MODEL_CONFIGURATION.md))        |
| Memory strategies         | `infrastructure/lib/stacks/agentcore-memory-stack.ts`                                |
| Knowledge base content    | the S3 bucket, then `./scripts/upload-documents.sh --sync-only`                      |
| Web interface             | `web-console/`                                                                       |
| API routes                | `infrastructure/lib/stacks/api-stack.ts`                                             |

Deployment settings go in `infrastructure/.env`; `infrastructure/.env.example`
lists them. A value set in the shell wins over the file, even an empty one. A
shell assignment reaches the scripts only when exported, or when written before
the command (`ENABLE_TRACING=false ./scripts/deploy.sh`).

`requirements.txt` lists the agent's direct dependencies. The CDK bundler
installs only from `requirements.lock`, which pins every package with hashes for
Linux arm64. After you edit `requirements.txt`, run
`./scripts/lock-agent-requirements.sh` to regenerate the lock; every package
needs a Linux arm64 wheel. `tests/test_lock.py` fails when a requirement is
missing from the lock or its locked version doesn't satisfy it.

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

# Agent unit tests: pytest with uv and Python 3.13, against the locked versions
./scripts/test-agent.sh
```

The infrastructure suites synthesize every stack, so they need the web console
build; `npm test` does that first.

## Troubleshooting

**Deploy stops with "CloudWatch Transaction Search is not enabled"**: run
`./scripts/enable-transaction-search.sh`, or deploy without tracing
(`ENABLE_TRACING=false ./scripts/deploy.sh`, or set it in
`infrastructure/.env`).

**Deploy stops because `AgentCoreOpenSearchStack` or the `AgentCore-Sessions`
table already exists**: an earlier version of the sample is deployed. See
[Upgrading from an Earlier Version](#upgrading-from-an-earlier-version).

**Synth fails with "Bundling the AgentCore agent needs uv on PATH"**: install
[uv](https://docs.astral.sh/uv/getting-started/installation/). The agent package
is built with `uv pip install --python-platform aarch64-manylinux2014`.

**`lock-agent-requirements.sh` fails with a dependency that has no matching
distribution**: a package in `infrastructure/agent/requirements.txt` has no
prebuilt Linux arm64 wheel. Pick another version or another package.

**`deploy.sh` says Bedrock has no model or inference profile in the Region**:
the profile or model in `AGENTCORE_MODEL_ID` isn't offered in the deploy Region
(for example the default `us.` profile in `eu-west-1`), or the model is offered
only through inference profiles. Set one Bedrock offers there, such as a
`global.` profile. See [Model Configuration](docs/MODEL_CONFIGURATION.md).

**Every chat fails with "Sorry, something went wrong"**: if the agent's log says
the model "has reached the end of its life", the model in `AGENTCORE_MODEL_ID`
is retired. Read the agent's log with
`aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --since 1h --region "$AWS_REGION"`.
List active models with
`aws bedrock list-foundation-models --by-provider anthropic --region "$AWS_REGION"`,
set a current one and redeploy.

**The API returns 502 or 500**: 502 means the agent refused the request or
failed, including when the runtime call returned an HTTP error. 500 is any other
internal error, such as DynamoDB being unavailable. The reply body has `error`
and `message`; the agent's log group and the chat Lambda's log have the details
(see [Observability](#observability)).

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
  profanity and credentials. It masks email addresses and phone numbers. When
  the guardrail blocks or masks anything in a turn, the agent stores nothing
  from that turn in AgentCore Memory. Bedrock's prompt attack filter does not
  evaluate tool results, so knowledge base passages are not checked for prompt
  attacks: upload only documents you trust.
- **Edge**: API Gateway validates the chat request body and throttles every
  caller; CloudFront sends HSTS, a content security policy and anti-framing
  headers, and logs access when deployed to us-east-1 (CloudFront log deliveries
  can be created only there).
- **Supply chain**: the agent's Python packages install only from a hash-pinned
  lock (`infrastructure/agent/requirements.lock`); regenerate it with
  `./scripts/lock-agent-requirements.sh` after changing `requirements.txt`. The
  agent tests install the same lock, plus a hash-pinned lock for pytest
  (`requirements-test.lock`), with hashes required.
- **Encryption at rest**: one customer managed KMS key, with rotation, for the
  knowledge base and website buckets, the managed knowledge base's vector store,
  AgentCore Memory, the DynamoDB table, the log groups the stacks create, the
  initial-user secret and the alert SNS topic. The access logs bucket uses
  SSE-S3, because S3 server access log delivery to a bucket supports SSE-S3 only
  ([S3 User Guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ServerLogs.html)).
  The account-wide `aws/spans` group and the log groups of CDK's S3 auto-delete
  Lambda functions are not encrypted with the sample's key.
- **Encryption in transit**: every bucket denies non-TLS requests; CloudFront
  serves HTTPS only.
- **Least privilege**: each role grants only what its function uses (the
  configured model, this knowledge base, this memory, this key, this table). The
  exceptions are AWS managed policies (`AWSLambdaBasicExecutionRole` on each
  Lambda function, which allows writing to any log group, and API Gateway's
  logging role), the AgentCore Runtime construct's own grants, which the stack
  confines to this runtime with Deny statements, and X-Ray and CloudWatch
  metrics actions, which don't support resource scoping. A unit test fails on
  any other type-wide or account-wide grant and on any other managed policy. See
  the [Security Guide](docs/SECURITY.md).
- **Service role trust**: the runtime, memory and knowledge base roles trust
  their service only for this account, with `aws:SourceAccount` and
  `aws:SourceArn` conditions.
- **Logging**: S3 server access logs from every bucket, API Gateway access and
  execution logs, AgentCore usage logs, the agent's and the Lambda's own logs,
  X-Ray traces. API Gateway full request/response logging is off, the runtime
  doesn't deliver AgentCore application logs (which record prompts), and the
  agent and the chat Lambda log lengths and truncated IDs, so chat messages and
  tokens are not written to logs.
- **Public access**: every bucket blocks public access; the website bucket is
  reachable only through CloudFront Origin Access Control.

What it leaves to you before production use:

- Multi-factor authentication for Cognito users, and your own identity provider.
- AWS WAF on CloudFront and API Gateway.
- `RemovalPolicy.RETAIN` and versioning on data stores (this sample deletes the
  knowledge base bucket and its documents on `cdk destroy`).
- Vetting the documents you upload, since passages are not screened for prompt
  attacks.
- Allowed CORS origins, if another origin calls the API (`CORS_ORIGINS`). The
  chat Lambda's replies carry the matching origin, but API Gateway's own errors
  (401, 400 from the validator, throttling) carry no CORS header, so a
  cross-origin browser client sees a CORS error instead of the status.
- Your organization's logging retention, alerting and incident response
  requirements.

See the [Security Guide](docs/SECURITY.md) for validation commands.

## Cost Estimation

The sample's resources bill on usage, except a few that bill while deployed.
Expect token use to dominate an active demo:

| Billed while deployed           | Notes                                   |
| ------------------------------- | --------------------------------------- |
| KMS key                         | One customer managed key, plus requests |
| Secrets Manager secret          | The initial user's password             |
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

Use the same AWS account and Region as the deploy. Set `AWS_REGION` in the shell
to that Region first, since the `aws` commands below pass it. From the sample
folder:

```bash
# Note the KMS key before the stacks (and its SSM parameter) are deleted
KEY_ARN=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/EncryptionKeyArn \
  --query 'Parameter.Value' --output text)

cd infrastructure
npx cdk destroy --all

# The sessions table is retained; delete it
aws dynamodb delete-table --region "$AWS_REGION" --table-name AgentCore-Sessions
aws dynamodb wait table-not-exists --region "$AWS_REGION" --table-name AgentCore-Sessions

# The KMS key is retained; schedule its deletion (7 to 30 days)
aws kms schedule-key-deletion --region "$AWS_REGION" --key-id "$KEY_ARN" \
  --pending-window-in-days 7

# Log groups of CDK's S3 auto-delete Lambda functions (no retention): list,
# then delete each one
aws logs describe-log-groups --region "$AWS_REGION" \
  --log-group-name-prefix /aws/lambda/AgentCore \
  --query 'logGroups[?contains(logGroupName, `CustomS3`)].logGroupName' --output text
aws logs delete-log-group --region "$AWS_REGION" --log-group-name <log group name>
```

`cdk destroy` deletes the stacks' resources, including the knowledge base bucket
with its documents, the website and access logs buckets, the user pool, the
initial-user secret and the log groups the stacks created. These remain:

- The `AgentCore-Sessions` DynamoDB table (`RemovalPolicy.RETAIN`). It holds
  only session IDs, user IDs and timestamps.
- The KMS key. CDK retains KMS keys by default. Delete the table before the key:
  once the key is gone, data it encrypted can't be read.
- The log groups CDK's S3 auto-delete Lambda functions created, with no
  retention. They hold only bucket names.
- The account-wide `aws/spans` log group, where traces go, with no retention set
  by this sample. Other applications in the account may write to it. To limit
  how long spans are kept:
  `aws logs put-retention-policy --region "$AWS_REGION" --log-group-name aws/spans --retention-in-days 7`.
- The API Gateway account setting for the CloudWatch logging role
  (`AWS::ApiGateway::Account`). It applies to every API in the account and
  Region. The deploy sets it to this sample's role, replacing any role already
  there, and after `cdk destroy` it still names the deleted role. Check it with
  `aws apigateway get-account --region "$AWS_REGION"`. If other APIs in the
  account log to CloudWatch, point it at a role that exists:
  `aws apigateway update-account --region "$AWS_REGION" --patch-operations op=replace,path=/cloudwatchRoleArn,value=<role ARN>`.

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
