# Deployment Guide - Bedrock AgentCore Template

This guide provides step-by-step instructions for deploying the Bedrock
AgentCore Template. It is sample code for non-production use.

## Overview

The deployment process consists of four main phases:

1. **Environment Preparation** - Set up prerequisites and configure your
   environment
2. **Infrastructure Deployment** - Deploy AWS resources using CDK
3. **Knowledge Base Configuration** - Upload documents for RAG
4. **Application Testing** - Validate functionality

**Estimated Time**: 40-50 minutes, most of it the first deploy

Run every command in this guide from the sample folder
(`04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent`) unless the
step says otherwise.

## Phase 1: Environment Preparation

### 1.1 Prerequisites Verification

```bash
# Run all checks at once
./scripts/check-prerequisites.sh

# Or check each one:

# AWS CLI v2
aws --version
aws sts get-caller-identity

# Node.js 24.8+ and npm 10+
node --version
npm --version

# uv (packages the agent's Python dependencies for Linux arm64)
uv --version

# jq (used by the deployment scripts)
jq --version
```

Docker is not needed. The agent is deployed as direct code: CDK builds a zip of
the agent and its dependencies on your machine with
`uv pip install --python-platform aarch64-manylinux2014 --python-version 3.13 --only-binary=:all:`.

### 1.2 Repository Setup

```bash
# Clone the repository
git clone https://github.com/awslabs/agentcore-samples.git
cd agentcore-samples/04-infrastructure-as-code/cdk/typescript/knowledge-base-rag-agent
```

`./scripts/deploy.sh` installs dependencies and builds the web console, so you
don't need to run those steps yourself.

### 1.3 Deployment Settings

Deployment settings go in `infrastructure/.env`, copied from
`infrastructure/.env.example`:

```bash
cp infrastructure/.env.example infrastructure/.env
nano infrastructure/.env
```

| Variable             | Purpose                                                                                                   |
| -------------------- | --------------------------------------------------------------------------------------------------------- |
| `AWS_REGION`         | Deploy Region. Commented out in `.env.example`; see the Region order below                                |
| `AGENTCORE_MODEL_ID` | Model or inference profile (default `us.anthropic.claude-sonnet-5-5`)                                     |
| `ENABLE_TRACING`     | Set `false` to deploy without X-Ray tracing                                                               |
| `ALERT_EMAIL`        | Email subscribed to the alert SNS topic                                                                   |
| `CORS_ORIGINS`       | Exact origins allowed to call the API cross-origin, comma separated (default none; a wildcard is refused) |
| `CDK_NAG_ENABLED`    | Run cdk-nag checks at synth                                                                               |

`./scripts/deploy.sh` reads `AWS_REGION` and `ENABLE_TRACING` from
`infrastructure/.env` when they are not set in the shell. A value set in the
shell wins over the file.

The Region is the first one set of `AWS_REGION`, `AWS_DEFAULT_REGION` and your
AWS CLI profile's region. There is no fallback: the deploy stops if none is set.
The account comes from your credentials.

### 1.4 AWS Account Preparation

```bash
# Turn on CloudWatch Transaction Search (once per account and Region).
# Tracing needs it, and deploy.sh stops before deploying if it is off.
./scripts/enable-transaction-search.sh --dry-run   # show what it changes
./scripts/enable-transaction-search.sh             # idempotent; waits until ACTIVE

# Verify the model is available in your deploy Region
aws bedrock list-foundation-models --by-provider anthropic \
  --query 'modelSummaries[?contains(modelId, `claude-sonnet-5-5`)].modelId'
```

To deploy without tracing instead, set `ENABLE_TRACING=false`. `deploy.sh`
bootstraps CDK for you.

## Phase 2: Infrastructure Deployment

### 2.1 Pre-Deployment Validation (optional)

To check that the app synthesizes before deploying, from a clean checkout:

```bash
# Install dependencies and build the web console, whose files synth packages
npm ci
npm run build --workspace=web-console

# Synthesize CloudFormation templates (also bundles the agent zip with uv)
cd infrastructure
npx cdk synth
cd ..
```

### 2.2 Deploy Infrastructure

From the sample folder:

```bash
./scripts/deploy.sh
```

The script runs `npm ci`, builds the web console and the agent package, checks
Transaction Search (unless `ENABLE_TRACING=false`), bootstraps CDK and deploys
the stacks in order. Use it rather than `npx cdk deploy --all`, which skips the
web console build and the Transaction Search check.

**Deployment Order:**

1. **AgentCoreSharedResourcesStack** - Common Lambda layer
2. **AgentCoreStorageStack** - KMS key and S3 access logs bucket
3. **AgentCoreCognitoStack** - User pool and the initial user
4. **AgentCoreDatabaseStack** - DynamoDB table `AgentCore-Sessions`
5. **AgentCoreKnowledgeBaseStack** - Managed Bedrock knowledge base and its S3
   document bucket
6. **AgentCoreMemoryStack** - AgentCore Memory
7. **AgentCoreRuntimeStack** - AgentCore Runtime (direct code deployment) and
   the Bedrock Guardrail
8. **AgentCoreApiStack** - API Gateway and the chat Lambda
9. **AgentCoreMonitoringStack** - CloudWatch dashboard and alarms
10. **AgentCoreWebConsoleStack** - CloudFront and web UI

**Expected Duration:** 30-40 minutes for a first deploy; the managed knowledge
base takes about 20 of that.

### 2.3 Verify Deployment

The deploy prints the web console URL and the initial user's sign-in details at
the end. To read the outputs again:

```bash
# API endpoint
aws cloudformation describe-stacks --stack-name AgentCoreApiStack \
  --query 'Stacks[0].Outputs'

# User pool, app client and initial-user secret
aws cloudformation describe-stacks --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs'

# Web console URL
aws cloudformation describe-stacks --stack-name AgentCoreWebConsoleStack \
  --query 'Stacks[0].Outputs'
```

**Key Outputs:**

| Output                         | Stack                      | Notes                                                      |
| ------------------------------ | -------------------------- | ---------------------------------------------------------- |
| `ApiEndpoint`                  | `AgentCoreApiStack`        | Ends in `/v1/`; also SSM `/AgentCoreTemplate/ApiEndpoint`  |
| `UserPoolId`                   | `AgentCoreCognitoStack`    | Cognito user pool ID                                       |
| `UserPoolClientId`             | `AgentCoreCognitoStack`    | Cognito app client ID, used to get tokens for the API      |
| `InitialUserPasswordSecretArn` | `AgentCoreCognitoStack`    | Secrets Manager secret with the initial temporary password |
| `WebsiteUrl`                   | `AgentCoreWebConsoleStack` | CloudFront URL                                             |

## Phase 3: Knowledge Base Configuration

### 3.1 Upload Documents

```bash
# Upload the example documents and wait for the sync to finish
./scripts/upload-documents.sh --examples --wait

# Or upload your own documents
./scripts/upload-documents.sh your-documents/ --wait
```

To upload by hand, copy to the bucket and then start a sync:

```bash
# Get the knowledge base bucket name
BUCKET_NAME=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)

aws s3 cp docs/knowledge-base-examples/ "s3://$BUCKET_NAME/" --recursive \
  --exclude README.md
aws s3 ls "s3://$BUCKET_NAME/"

# Sync the knowledge base
./scripts/upload-documents.sh --sync-only --wait
```

The bucket is not versioned, and `cdk destroy` deletes it with its documents.

### 3.2 Supported Document Formats

- PDF files (`.pdf`)
- Text files (`.txt`)
- Markdown files (`.md`)
- Word documents (`.docx`)
- HTML files (`.html`)

## Phase 4: Application Testing

### 4.1 Access Web Interface

```bash
# Get CloudFront URL
WEB_URL=$(aws cloudformation describe-stacks \
  --stack-name AgentCoreWebConsoleStack \
  --query 'Stacks[0].Outputs[?OutputKey==`WebsiteUrl`].OutputValue' \
  --output text)

echo "Web Interface URL: $WEB_URL"
```

### 4.2 Sign In

1. Open the CloudFront URL in your browser
2. Sign in as the initial user. The deploy prints its email at the end, and the
   command that reads the password from Secrets Manager
   (`KnowledgeBaseRagAgent/InitialUserPassword`). The password is temporary: at
   first sign-in the web console asks you to choose a new one (within 7 days,
   Cognito's temporary password limit).

Self sign-up is off, so only an administrator creates users. To add one:

```bash
USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' \
  --output text)

aws cognito-idp admin-create-user --user-pool-id "$USER_POOL_ID" \
  --username user@example.com \
  --user-attributes Name=email,Value=user@example.com Name=email_verified,Value=true
```

Cognito emails the new user a temporary password.

### 4.3 Test Agent Functionality

Try the [Sample Prompts](../README.md#sample-prompts) in the README. They cover
retrieval from the example documents, a follow-up in the same conversation and
long-term memory across conversations.

### 4.4 API Testing

```bash
# Get API URL (ends in /v1/)
API_URL=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)
API_URL=${API_URL%/}

# Test health endpoint (no auth required)
curl -X GET "$API_URL/api/health"
```

For chat requests, which need an ID token and an access token, see
[API_USAGE.md](API_USAGE.md).

## Upgrading from an Earlier Version

The previous version of this sample used OpenSearch Serverless and deployed
`AgentCoreOpenSearchStack`. This version is not an in-place upgrade. Its
knowledge base stack reuses resource names the old stack still holds, so
`deploy.sh` stops if `AgentCoreOpenSearchStack` exists, or if the table
`AgentCore-Sessions` exists without `AgentCoreDatabaseStack`.

To move to this version:

1. From the previous version's checkout, destroy the old deployment:

   ```bash
   cd infrastructure
   npx cdk destroy --all
   ```

2. Delete the tables the old version retained:

   ```bash
   aws dynamodb delete-table --table-name AgentCore-Sessions
   aws dynamodb delete-table --table-name AgentCore-ChatHistory
   ```

   The old version also retained a data bucket (`DataBucketName` output of
   `AgentCoreStorageStack`). Delete it if you don't need its contents.

3. Deploy this version with `./scripts/deploy.sh`, then upload your documents
   again (`./scripts/upload-documents.sh`).

If an `AgentCoreNetworkStack` is still deployed, `deploy.sh` warns and
continues. This version doesn't use it, and its NAT gateway bills by the hour.
Delete it:

```bash
aws cloudformation delete-stack --stack-name AgentCoreNetworkStack
```

## Troubleshooting

### Common Issues

**CDK Bootstrap Required:**

```bash
npx cdk bootstrap aws://ACCOUNT-ID/REGION
```

**Deploy stops with "CloudWatch Transaction Search is not enabled":**

```bash
./scripts/enable-transaction-search.sh
# or deploy without tracing
ENABLE_TRACING=false ./scripts/deploy.sh
```

**Deploy stops because `AgentCoreOpenSearchStack` or the `AgentCore-Sessions`
table exists:** see
[Upgrading from an Earlier Version](#upgrading-from-an-earlier-version).

**Synth fails with "Bundling the AgentCore agent needs uv on PATH":** Install
[uv](https://docs.astral.sh/uv/getting-started/installation/).

**Bedrock Model Access Denied:**

1. Go to Amazon Bedrock console
2. Navigate to "Model access"
3. Request access to Claude Sonnet 5.5

**AgentCore Runtime Not Starting:**

```bash
# The agent's own output
aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --follow

# Runtime application and usage logs
aws logs tail /aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent --follow
```

### Getting Help

1. Check CloudWatch Logs for detailed error information
2. Review CloudFormation Events for deployment issues
3. Verify all prerequisites are properly configured
4. Check AWS service quotas

## Cleanup

Use the same account and Region as the deploy. From the sample folder:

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

**Note:** `cdk destroy` deletes the knowledge base bucket with its documents,
and the user accounts. Two resources remain: the `AgentCore-Sessions` table
(`RemovalPolicy.RETAIN`), which holds only session IDs, user IDs and timestamps,
and the KMS key, which CDK retains by default. Delete the table before the key.
Transaction Search stays enabled for the account and Region.

## Next Steps

After successful deployment:

1. **Customize Agent** - Modify `infrastructure/agent/src/agent.py`
2. **Add Tools** - Create new tools in `infrastructure/agent/src/tools/`
3. **Add Dependencies** - Edit `infrastructure/agent/requirements.txt`; each
   package needs a Linux arm64 wheel, and the zipped package must stay under 250
   MB
4. **Upload Content** - Add your documents to the knowledge base
5. **Configure Memory** - Adjust memory strategies in
   `agentcore-memory-stack.ts`
6. **Brand Web UI** - Customize the web interface in `web-console/`

## Security Validation

After deployment, validate security controls:

```bash
# Verify S3 encryption (expect aws:kms with the sample's key)
BUCKET_NAME=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)
aws s3api get-bucket-encryption --bucket "$BUCKET_NAME"

# Check IAM roles
aws iam list-roles --query 'Roles[?contains(RoleName, `AgentCore`)].RoleName'

# Test unauthenticated access (should return 401)
curl -X POST "$API_URL/api/chat/invoke" \
  -H "Content-Type: application/json" \
  -d '{"message":"test"}'
```

For detailed security information, see [SECURITY.md](SECURITY.md).

---

_This guide covers the steps for deploying the Bedrock AgentCore Template. For
architecture details, see [ARCHITECTURE.md](ARCHITECTURE.md)._
