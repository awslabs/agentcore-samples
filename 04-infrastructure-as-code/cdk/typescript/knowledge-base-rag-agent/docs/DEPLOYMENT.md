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

### 1.3 Environment Configuration

Deployment settings are environment variables. `infrastructure/.env.example`
lists them:

```bash
# Copy environment template
cp infrastructure/.env.example infrastructure/.env

# Edit the environment file
nano infrastructure/.env
```

**Environment Variables:**

| Variable              | Purpose                                                                                                   |
| --------------------- | --------------------------------------------------------------------------------------------------------- |
| `AWS_REGION`          | Deploy Region (then `AWS_DEFAULT_REGION`, then your AWS CLI profile; deploy stops if none is set)         |
| `CDK_DEFAULT_ACCOUNT` | Deploy account                                                                                            |
| `AGENTCORE_MODEL_ID`  | Model or inference profile (default `us.anthropic.claude-sonnet-5-5`)                                     |
| `ENABLE_TRACING`      | Set `false` to deploy without X-Ray tracing                                                               |
| `VPC_CIDR`            | VPC CIDR range                                                                                            |
| `VPC_MAX_AZS`         | Number of Availability Zones                                                                              |
| `ALERT_EMAIL`         | Email subscribed to the alert SNS topic                                                                   |
| `CORS_ORIGINS`        | Exact origins allowed to call the API cross-origin, comma separated (default none; a wildcard is refused) |
| `CDK_NAG_ENABLED`     | Run cdk-nag checks at synth                                                                               |

### 1.4 AWS Account Preparation

```bash
# Turn on CloudWatch Transaction Search (once per account and Region).
# Tracing needs it, and deploy.sh stops before deploying if it is off.
./scripts/enable-transaction-search.sh --dry-run   # show what it changes
./scripts/enable-transaction-search.sh             # idempotent; waits until ACTIVE

# Verify the model is available
aws bedrock list-foundation-models --region us-east-1 --by-provider anthropic \
  --query 'modelSummaries[?contains(modelId, `claude-sonnet-5-5`)].modelId'
```

To deploy without tracing instead, set `ENABLE_TRACING=false`. `deploy.sh`
bootstraps CDK for you.

## Phase 2: Infrastructure Deployment

### 2.1 Pre-Deployment Validation

```bash
cd infrastructure

# Run type checking
npm run build

# Synthesize CloudFormation templates (also bundles the agent zip with uv)
npm run synth
```

### 2.2 Deploy Infrastructure

```bash
# Deploy all stacks
./scripts/deploy.sh
```

The script installs dependencies, builds the web console, bootstraps CDK, checks
Transaction Search and deploys every stack. `npx cdk deploy --all` from
`infrastructure/` also works.

**Deployment Order:**

1. **SharedResourcesStack** - Common resources and Lambda layers
2. **NetworkStack** - VPC and networking (if enabled)
3. **StorageStack** - S3 buckets and KMS key
4. **CognitoStack** - User authentication
5. **DatabaseStack** - DynamoDB tables
6. **KnowledgeBaseStack** (`AgentCoreKnowledgeBaseStack`) - Managed Bedrock
   knowledge base and its S3 data source
7. **MemoryStack** - AgentCore Memory
8. **RuntimeStack** - AgentCore Runtime (direct code deployment)
9. **ApiStack** - API Gateway and Lambda
10. **MonitoringStack** - CloudWatch dashboards
11. **WebConsoleStack** - CloudFront and web UI

**Expected Duration:** 30-40 minutes for a first deploy; the managed knowledge
base takes about 20 of that.

### 2.3 Verify Deployment

```bash
# Check stack outputs
aws cloudformation describe-stacks \
  --stack-name AgentCoreApiStack \
  --query 'Stacks[0].Outputs'
```

**Key Outputs:**

- `ApiEndpoint` - API Gateway URL, ending in `/v1/` (also in SSM
  `/AgentCoreTemplate/ApiEndpoint`)
- `WebsiteUrl` - CloudFront URL (from WebConsoleStack)
- `UserPoolId` - Cognito User Pool ID
- `UserPoolClientId` - Cognito app client ID, used to get tokens for the API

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

aws s3 cp docs/knowledge-base-examples/ "s3://$BUCKET_NAME/" --recursive
aws s3 ls "s3://$BUCKET_NAME/"

# Sync the knowledge base
./scripts/upload-documents.sh --sync-only --wait
```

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
WEB_URL=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/WebsiteUrl \
  --query 'Parameter.Value' --output text 2>/dev/null || \
  aws cloudformation describe-stacks \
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
aws cognito-idp admin-create-user --user-pool-id <UserPoolId> --username user@example.com --user-attributes Name=email,Value=user@example.com Name=email_verified,Value=true
```

Cognito emails the new user a temporary password.

### 4.3 Test Agent Functionality

**Test Scenarios:**

1. "Hello, how can you help me?"
2. "What is Amazon Bedrock AgentCore and what does its runtime provide?"
3. "What memory strategies does AgentCore support?"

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

To remove all deployed resources:

```bash
cd infrastructure
npx cdk destroy --all
```

**Note:** This deletes most data, including the knowledge base, AgentCore Memory
and user accounts. The data bucket and the DynamoDB table `AgentCore-Sessions`
use `RemovalPolicy.RETAIN` and remain; delete them yourself if you don't need
them. Transaction Search stays enabled for the account and Region.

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
