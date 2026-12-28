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

`check-prerequisites.sh` also reports the Region `deploy.sh` will use (including
one set in `infrastructure/.env`), and its next steps include turning on
Transaction Search.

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

| Variable             | Purpose                                                                                                            |
| -------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `AWS_REGION`         | Deploy Region. Commented out in `.env.example`; see the Region order below                                         |
| `AGENTCORE_MODEL_ID` | Model or inference profile (default `us.anthropic.claude-sonnet-5-5`)                                              |
| `ENABLE_TRACING`     | Set `false` to deploy without X-Ray tracing                                                                        |
| `ALERT_EMAIL`        | Email subscribed to the alert SNS topic (default `admin@example.com`); the recipient must confirm the subscription |
| `CORS_ORIGINS`       | Exact origins allowed to call the API cross-origin, comma separated (default none; a wildcard is refused)          |
| `CDK_NAG_ENABLED`    | Run cdk-nag checks at synth                                                                                        |

The scripts and CDK read `infrastructure/.env` the way dotenv reads it: an
unquoted value ends at `#`. The scripts read `AWS_REGION`, `AWS_DEFAULT_REGION`,
`ENABLE_TRACING` and `AGENTCORE_MODEL_ID` from the shell or the file. A value
set in the shell wins over the file, even an empty one. A plain shell assignment
without `export` doesn't reach `deploy.sh`: set the value in
`infrastructure/.env`, or write it before the command
(`ENABLE_TRACING=false ./scripts/deploy.sh`).

The Region is the first one set of: `AWS_REGION` in the shell, `AWS_REGION` in
`infrastructure/.env`, `AWS_DEFAULT_REGION` (shell, then `.env`), and your AWS
CLI profile's region. CDK, `deploy.sh`, `enable-transaction-search.sh` and
`upload-documents.sh` all use this order, so a Region set in `.env` applies to
every step in this guide. There is no fallback: each of them stops if none is
set. The account comes from your credentials.

The `aws` commands you run by hand in this guide pass `--region "$AWS_REGION"`.
Set it in the shell to your deploy Region first:

```bash
export AWS_REGION=<your Region>
```

`CORS_ORIGINS` only matters for a client served from another origin. The chat
Lambda answers with the matching origin, but API Gateway's own error responses
(401 from the authorizer, 400 from the request validator, throttling) carry no
CORS header, so such a browser client sees a CORS error instead of the status.

The default `AGENTCORE_MODEL_ID` is a `us.` inference profile. `deploy.sh`
treats an ID with one of the prefixes `us.`, `eu.`, `apac.`, `global.`,
`us-gov.`, `jp.`, `au.` or `ca.` as an inference profile and checks that it
exists in the deploy Region. Any other ID is a model, which must exist there and
support on-demand invocation; for a model offered only through inference
profiles, `deploy.sh` stops and names a profile to use. See
[MODEL_CONFIGURATION.md](MODEL_CONFIGURATION.md#model-and-deploy-region).

### 1.4 AWS Account Preparation

```bash
# Turn on CloudWatch Transaction Search (once per account and Region).
# Tracing needs it, and deploy.sh stops before deploying if it is off.
./scripts/enable-transaction-search.sh --dry-run   # show what it changes
./scripts/enable-transaction-search.sh             # idempotent; waits until ACTIVE

# Verify the model is available in your deploy Region
aws bedrock list-foundation-models --region "$AWS_REGION" --by-provider anthropic \
  --query 'modelSummaries[?contains(modelId, `claude-sonnet-5-5`)].modelId'
```

To deploy without tracing instead, set `ENABLE_TRACING=false` in
`infrastructure/.env`, or run `ENABLE_TRACING=false ./scripts/deploy.sh`.
`deploy.sh` bootstraps CDK for you.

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
the model, checks for an earlier version of the sample, checks Transaction
Search (unless `ENABLE_TRACING=false`), bootstraps CDK and deploys the stacks in
order. Use it rather than `npx cdk deploy --all`, which skips the web console
build and the model, earlier-version and Transaction Search checks.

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
aws cloudformation describe-stacks --region "$AWS_REGION" --stack-name AgentCoreApiStack \
  --query 'Stacks[0].Outputs'

# User pool, app client and initial-user secret
aws cloudformation describe-stacks --region "$AWS_REGION" --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs'

# Web console URL
aws cloudformation describe-stacks --region "$AWS_REGION" --stack-name AgentCoreWebConsoleStack \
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

`--wait` waits while the sync job is starting or running, for up to 10 minutes.
It exits 0 when the job completes, and 1 if the job fails or stops (it prints
the reasons) or is still running after 10 minutes. A sync takes a few minutes.

To upload by hand, copy to the bucket and then start a sync:

```bash
# Get the knowledge base bucket name
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)

aws s3 cp docs/knowledge-base-examples/ "s3://$BUCKET_NAME/" --recursive --no-follow-symlinks \
  --exclude README.md --region "$AWS_REGION"
aws s3 ls "s3://$BUCKET_NAME/" --region "$AWS_REGION"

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
WEB_URL=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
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
USER_POOL_ID=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' \
  --output text)

aws cognito-idp admin-create-user --region "$AWS_REGION" --user-pool-id "$USER_POOL_ID" \
  --username user@example.com \
  --user-attributes Name=email,Value=user@example.com Name=email_verified,Value=true \
  --desired-delivery-mediums EMAIL
```

Cognito emails the new user a temporary password
(`--desired-delivery-mediums EMAIL`; without it Cognito tries SMS).

### 4.3 Test Agent Functionality

Try the [Sample Prompts](../README.md#sample-prompts) in the README. They cover
retrieval from the example documents, a follow-up in the same conversation and
long-term memory across conversations.

### 4.4 API Testing

```bash
# Get API URL (ends in /v1/)
API_URL=$(aws ssm get-parameter --region "$AWS_REGION" \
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

1. Note the old version's KMS key before you delete `AgentCoreStorageStack`. CDK
   retains the key, but deletes its alias (`alias/knowledge-base-rag-agent-s3`)
   with the stack, and this version creates the same alias for its own key:

   ```bash
   OLD_KEY_ID=$(aws kms describe-key --region "$AWS_REGION" \
     --key-id alias/knowledge-base-rag-agent-s3 \
     --query 'KeyMetadata.KeyId' --output text)
   ```

2. Delete the old stacks by name, newest first, waiting for each. You don't need
   the previous version's checkout:

   ```bash
   for STACK in AgentCoreWebConsoleStack AgentCoreMonitoringStack \
     AgentCoreApiStack AgentCoreRuntimeStack AgentCoreMemoryStack \
     AgentCoreOpenSearchStack AgentCoreDatabaseStack AgentCoreCognitoStack \
     AgentCoreNetworkStack AgentCoreStorageStack AgentCoreSharedResourcesStack; do
     aws cloudformation delete-stack --region "$AWS_REGION" --stack-name "$STACK"
     aws cloudformation wait stack-delete-complete --region "$AWS_REGION" \
       --stack-name "$STACK"
   done
   ```

3. Delete the tables the old version retained:

   ```bash
   aws dynamodb delete-table --region "$AWS_REGION" --table-name AgentCore-Sessions
   aws dynamodb delete-table --region "$AWS_REGION" --table-name AgentCore-ChatHistory
   ```

   The old version also retained a data bucket (`DataBucketName` output of
   `AgentCoreStorageStack`). Delete it if you don't need its contents.

4. Once the tables and the bucket are gone, schedule deletion of the old key,
   before you deploy this version. Data it encrypted can't be read after it is
   deleted.

   ```bash
   aws kms schedule-key-deletion --region "$AWS_REGION" --key-id "$OLD_KEY_ID" \
     --pending-window-in-days 7
   ```

5. Deploy this version with `./scripts/deploy.sh`, then upload your documents
   again (`./scripts/upload-documents.sh`).

These steps are written from the earlier version's stack names. They weren't run
end to end, because that version didn't deploy as published.

If an `AgentCoreNetworkStack` is still deployed, `deploy.sh` warns and
continues. This version doesn't use it, and its NAT gateway bills by the hour.
Delete it:

```bash
aws cloudformation delete-stack --region "$AWS_REGION" --stack-name AgentCoreNetworkStack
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

**`deploy.sh` says Bedrock has no model or inference profile in the Region, or
that the model is offered only through inference profiles:** set
`AGENTCORE_MODEL_ID` to a profile or on-demand model Bedrock offers in the
deploy Region. See
[MODEL_CONFIGURATION.md](MODEL_CONFIGURATION.md#model-and-deploy-region).

**Bedrock Model Access Denied:**

1. Go to Amazon Bedrock console
2. Navigate to "Model access"
3. Request access to Claude Sonnet 5.5

**AgentCore Runtime Not Starting:**

```bash
# The agent's own output: truncated IDs and errors
aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --follow --region "$AWS_REGION"

# AgentCore usage logs
aws logs tail /aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent --follow --region "$AWS_REGION"
```

### Getting Help

1. Check CloudWatch Logs for detailed error information
2. Review CloudFormation Events for deployment issues
3. Verify all prerequisites are properly configured
4. Check AWS service quotas

## Cleanup

Use the same account and Region as the deploy, with `AWS_REGION` set in the
shell to that Region. From the sample folder:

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

**Note:** `cdk destroy` deletes the knowledge base bucket with its documents,
the user accounts and the log groups the stacks created. These remain:

- The `AgentCore-Sessions` table (`RemovalPolicy.RETAIN`), which holds only
  session IDs, user IDs and timestamps.
- The KMS key, which CDK retains by default. Delete the table before the key.
- The log groups of CDK's S3 auto-delete Lambda functions, with no retention.
- The account-wide `aws/spans` log group, with no retention set by this sample.
  To limit how long spans are kept:
  `aws logs put-retention-policy --region "$AWS_REGION" --log-group-name aws/spans --retention-in-days 7`.
- The API Gateway account setting for the CloudWatch logging role
  (`AWS::ApiGateway::Account`), which applies to every API in the account and
  Region. The deploy sets it to this sample's role, replacing any role already
  there; after `cdk destroy` it still names the deleted role. Check it with
  `aws apigateway get-account --region "$AWS_REGION"`, and if other APIs need
  it, set a role that exists:
  `aws apigateway update-account --region "$AWS_REGION" --patch-operations op=replace,path=/cloudwatchRoleArn,value=<role ARN>`.

Transaction Search stays enabled for the account and Region.

## Next Steps

After successful deployment:

1. **Customize Agent** - Modify `infrastructure/agent/src/agent.py`
2. **Add Tools** - Create new tools in `infrastructure/agent/src/tools/`
3. **Add Dependencies** - Edit `infrastructure/agent/requirements.txt`, then run
   `./scripts/lock-agent-requirements.sh`: the bundler installs only from
   `requirements.lock`. Each package needs a Linux arm64 wheel, and the zipped
   package must stay under 250 MB. Run the agent tests with
   `./scripts/test-agent.sh`
4. **Upload Content** - Add your documents to the knowledge base
5. **Configure Memory** - Adjust memory strategies in
   `agentcore-memory-stack.ts`
6. **Brand Web UI** - Customize the web interface in `web-console/`

## Security Validation

After deployment, validate security controls:

```bash
# Verify S3 encryption (expect aws:kms with the sample's key)
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)
aws s3api get-bucket-encryption --region "$AWS_REGION" --bucket "$BUCKET_NAME"

# Check IAM roles
aws iam list-roles --query 'Roles[?contains(RoleName, `AgentCore`)].RoleName'

# Test unauthenticated access (should return 401); API_URL from 4.4
curl -X POST "$API_URL/api/chat/invoke" \
  -H "Content-Type: application/json" \
  -d '{"message":"test"}'
```

For detailed security information, see [SECURITY.md](SECURITY.md).

---

_This guide covers the steps for deploying the Bedrock AgentCore Template. For
architecture details, see [ARCHITECTURE.md](ARCHITECTURE.md)._
