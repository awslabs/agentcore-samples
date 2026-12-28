# Troubleshooting Guide - Bedrock AgentCore Template

This guide provides solutions to common issues encountered during deployment and
operation of the Bedrock AgentCore Template. Issues are organized by deployment
phase and include specific error messages, root causes, and step-by-step
solutions.

## Quick Diagnostic Commands

Before diving into specific issues, run these commands to gather diagnostic
information. The `aws` commands in this guide pass `--region "$AWS_REGION"`; set
it in the shell to your deploy Region first (`export AWS_REGION=<your Region>`).

```bash
# Check AWS credentials and region
aws sts get-caller-identity
echo "$AWS_REGION"
aws configure get region

# Check prerequisites (Node.js, npm, AWS CLI, uv, jq) and the Region deploy.sh
# will use (shell or infrastructure/.env)
./scripts/check-prerequisites.sh

# List the stacks deployed in the Region (doesn't synthesize the app)
aws cloudformation list-stacks --region "$AWS_REGION" \
  --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE UPDATE_ROLLBACK_COMPLETE ROLLBACK_COMPLETE \
  --query 'StackSummaries[?starts_with(StackName, `AgentCore`)].StackName'

# Or list the stacks the app defines: needs `npm ci` and the web console build
# first (see "Validate Configuration" below)
cd infrastructure && npx cdk ls

# Check stack status
aws cloudformation describe-stacks --region "$AWS_REGION" --query 'Stacks[?starts_with(StackName, `AgentCore`)].{Name:StackName,Status:StackStatus}' --output table

# View recent CloudFormation events
aws cloudformation describe-stack-events --region "$AWS_REGION" --stack-name AgentCoreApiStack --max-items 10
```

## Phase 1: Environment Preparation Issues

### Issue: AWS CLI Not Configured

**Error Message:** `Unable to locate credentials` **Symptoms:** AWS commands
fail with authentication errors

**Solution:**

```bash
# Configure AWS CLI with your credentials
aws configure

# Or use a named profile
export AWS_PROFILE=your-profile-name

# Verify configuration
aws sts get-caller-identity
```

### Issue: CDK Bootstrap Required

**Error Message:**
`This stack uses assets, so the toolkit stack must be deployed to the environment`
**Symptoms:** CDK deployment fails before creating any resources

**Solution:**

```bash
# Bootstrap CDK in your account and region (deploy.sh does this for you)
cd infrastructure
npx cdk bootstrap

# If using a specific profile
npx cdk bootstrap --profile your-profile-name

# Verify bootstrap stack exists
aws cloudformation describe-stacks --region "$AWS_REGION" --stack-name CDKToolkit
```

### Issue: Node.js Version Incompatibility

**Error Message:** `Node.js version X.X.X is not supported` **Symptoms:** npm
install fails or CDK commands don't work

**Solution:**

```bash
# Check current Node.js version
node --version

# Install Node.js 24 using nvm
nvm install 24
nvm use 24

# Or download from nodejs.org
# Verify installation
node --version  # Should show 24.8.0 or higher
npm --version   # Should show 10 or higher
```

### Issue: uv Not Installed

**Error Message:** `Bundling the AgentCore agent needs uv on PATH` **Symptoms:**
`cdk synth` or `deploy.sh` fails while bundling the runtime stack

**Solution:** Install
[uv](https://docs.astral.sh/uv/getting-started/installation/), then run
`uv --version`. CDK builds the agent zip with
`uv pip install --python-platform aarch64-manylinux2014 --python-version 3.13 --only-binary=:all:`.
Docker is not used.

### Issue: Agent Dependency Has No Linux arm64 Wheel

**Error Message:** `No solution found when resolving dependencies` or
`no matching distribution` **Symptoms:** `./scripts/lock-agent-requirements.sh`
fails

**Solution:** A package in `infrastructure/agent/requirements.txt` has no
prebuilt Linux arm64 (`aarch64-manylinux2014`) wheel for Python 3.13. The lock
script and the bundler accept only binary wheels. Pick another version or
another package, then run the lock script again.

### Issue: A New Agent Dependency Is Missing at Runtime

**Error Message:** `ModuleNotFoundError` or `ImportError` in the agent's log
**Symptoms:** The agent fails after you added a package to `requirements.txt`

**Solution:** The CDK bundler installs only from
`infrastructure/agent/requirements.lock`. Run
`./scripts/lock-agent-requirements.sh`, run `./scripts/test-agent.sh` (its
`tests/test_lock.py` fails when a requirement is missing from the lock or its
locked version doesn't satisfy it), and redeploy.

### Issue: Agent Package Too Large

**Symptoms:** Runtime deployment fails on the code package size

**Solution:** The zipped agent package must be 250 MB or smaller. Remove
dependencies the agent doesn't use from `infrastructure/agent/requirements.txt`,
then run `./scripts/lock-agent-requirements.sh`.

### Issue: Environment Configuration

**Symptoms:** Deploy uses the wrong Region, model or settings

**Solution:**

```bash
# Copy and edit environment file
cp infrastructure/.env.example infrastructure/.env
nano infrastructure/.env
```

The settings the sample reads are `AWS_REGION`, `AWS_DEFAULT_REGION`,
`AGENTCORE_MODEL_ID`, `ENABLE_TRACING`, `ALERT_EMAIL`, `CORS_ORIGINS` and
`CDK_NAG_ENABLED`. Others are ignored. The file is read the way dotenv reads it:
an unquoted value ends at `#`. A value set in the shell wins, even an empty one,
so check `echo $AWS_REGION $AWS_DEFAULT_REGION $ENABLE_TRACING` if the file
seems to be ignored. A plain shell assignment without `export` doesn't reach
`deploy.sh`: set the value in `infrastructure/.env`, or write it before the
command (`ENABLE_TRACING=false ./scripts/deploy.sh`).

The Region is the first one set of: `AWS_REGION` in the shell, `AWS_REGION` in
`infrastructure/.env`, `AWS_DEFAULT_REGION` (shell, then `.env`), and your AWS
CLI profile's region. CDK, `deploy.sh`, `enable-transaction-search.sh` and
`upload-documents.sh` all use this order; with none set, each stops rather than
guess. The account comes from your credentials. Commands you run by hand use the
Region you pass with `--region`.

### Issue: The Model Isn't Offered in the Deploy Region

**Symptoms:** `deploy.sh` stops with "Bedrock has no model or inference profile
... in <Region>", or says the model is offered only through inference profiles

**Solution:** `deploy.sh` treats an ID starting with `us.`, `eu.`, `apac.`,
`global.`, `us-gov.`, `jp.`, `au.` or `ca.` as an inference profile and checks
that it exists in the deploy Region. Any other ID is a model, which must exist
there and support on-demand invocation. Inference profiles exist only in their
source Regions; the default model is a `us.` profile. Set `AGENTCORE_MODEL_ID`
to a profile or model Bedrock offers in the deploy Region, such as a `global.`
profile. A model offered only through inference profiles (for example
`anthropic.claude-sonnet-4-5-20250929-v1:0`) makes `deploy.sh` stop and name a
profile to use instead. Check a profile with
`aws bedrock get-inference-profile --region <Region> --inference-profile-identifier <id>`.
See [MODEL_CONFIGURATION.md](MODEL_CONFIGURATION.md#model-and-deploy-region).

## Phase 2: Infrastructure Deployment Issues

### Issue: CloudWatch Transaction Search Not Enabled

**Error Message:** `CloudWatch Transaction Search is not enabled` **Symptoms:**
`deploy.sh` stops before deploying any stack

**Solution:**

```bash
# Enable it once per account and Region (idempotent; waits until ACTIVE)
./scripts/enable-transaction-search.sh --dry-run
./scripts/enable-transaction-search.sh

# Or deploy without tracing
ENABLE_TRACING=false ./scripts/deploy.sh
```

### Issue: Bedrock Model Access Denied

**Error Message:** `AccessDeniedException: You don't have access to the model`
**Symptoms:** The agent fails on its first model call

**Solution:**

1. **Request Model Access:**
   - Go to Amazon Bedrock console
   - Navigate to "Model access" in left sidebar
   - Click "Request model access"
   - Select "Claude Sonnet 5.5" and submit request

2. **Verify Access:**

```bash
# Check available models
aws bedrock list-foundation-models --region "$AWS_REGION" --by-provider anthropic \
  --query 'modelSummaries[?contains(modelId, `claude-sonnet-5-5`)].modelId'
```

### Issue: Model Has Reached End of Life

**Error Message:** In the console, every reply is "Sorry, something went wrong"
(the API returns 502). The agent's log says the model "has reached the end of
its life" **Symptoms:** Every chat request fails

**Solution:** Check the agent's log:

```bash
aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --since 1h --region "$AWS_REGION"
```

If it shows the end-of-life message, the model in `AGENTCORE_MODEL_ID` is
retired (for example Claude Sonnet 4,
`anthropic.claude-sonnet-4-20250514-v1:0`). List active models with
`aws bedrock list-foundation-models --region "$AWS_REGION" --by-provider anthropic`,
set `AGENTCORE_MODEL_ID` to one of them or unset it to use the default
`us.anthropic.claude-sonnet-5-5`, and redeploy the runtime stack. See
[MODEL_CONFIGURATION.md](MODEL_CONFIGURATION.md).

### Issue: CloudFormation Stack Rollback

**Error Message:** `Stack is in ROLLBACK_COMPLETE state` **Symptoms:**
Deployment fails and stack rolls back

**Solution:**

```bash
# Check stack events for root cause
aws cloudformation describe-stack-events --region "$AWS_REGION" --stack-name failed-stack-name --max-items 20

# Delete failed stack and retry
aws cloudformation delete-stack --region "$AWS_REGION" --stack-name failed-stack-name

# Wait for deletion to complete
aws cloudformation wait stack-delete-complete --region "$AWS_REGION" --stack-name failed-stack-name

# Retry deployment
./scripts/deploy.sh
```

### Issue: An Earlier Version of the Sample Is Deployed

**Symptoms:** `deploy.sh` stops because `AgentCoreOpenSearchStack` exists, or
because the table `AgentCore-Sessions` exists without `AgentCoreDatabaseStack`;
or it warns that `AgentCoreNetworkStack` is still deployed

**Solution:** This version is not an in-place upgrade from the one that used
OpenSearch Serverless. Follow
[Upgrading from an Earlier Version](DEPLOYMENT.md#upgrading-from-an-earlier-version).
`AgentCoreNetworkStack` is no longer used, and its NAT gateway bills by the
hour; delete it with
`aws cloudformation delete-stack --region "$AWS_REGION" --stack-name AgentCoreNetworkStack`.

### Issue: Managed Knowledge Base Deployment Is Slow

**Symptoms:** `AgentCoreKnowledgeBaseStack` stays in `CREATE_IN_PROGRESS` for a
long time

**Solution:** This is expected. Creating the managed knowledge base takes about
20 minutes of a 30 to 40 minute first deploy. Check the stack events for
progress rather than cancelling the deploy.

### Issue: IAM Permission Denied

**Error Message:**
`User: arn:aws:iam::account:user/username is not authorized to perform: action`
**Symptoms:** CDK deployment fails with permission errors

**Solution:**

1. **Attach Required Policies:**
   - `AdministratorAccess` in a development account
   - Or a policy that lets CDK create IAM roles, CloudFormation stacks, S3,
     Lambda, API Gateway, Cognito, DynamoDB, KMS, CloudWatch, Bedrock knowledge
     bases and AgentCore resources

2. **Verify Permissions:**

```bash
# Check current user permissions
aws iam get-user
aws iam list-attached-user-policies --user-name your-username
```

### Issue: Resource Name Conflicts

**Error Message:** `AlreadyExistsException: Resource already exists`
**Symptoms:** Stack deployment fails due to naming conflicts

**Solution:** Resources kept by an earlier `cdk destroy` can block a new deploy:
the DynamoDB table `AgentCore-Sessions` uses `RemovalPolicy.RETAIN`. An
`AgentCore-ChatHistory` table left by an older version of this sample is no
longer used. Delete them if you don't need their data
(`aws dynamodb delete-table --region "$AWS_REGION" --table-name AgentCore-Sessions`),
or deploy to another account or Region.

```bash
aws dynamodb list-tables --region "$AWS_REGION" --query 'TableNames[?starts_with(@, `AgentCore-`)]'
```

## Phase 3: Knowledge Base Configuration Issues

### Issue: Knowledge Base Ingestion Fails

**Error Message:** `IngestionJob status: FAILED` **Symptoms:** Documents not
appearing in knowledge base

**Solution:** `./scripts/upload-documents.sh --wait` exits 1 and prints the
job's failure reasons when the sync fails or stops. When the sync is still
running after 10 minutes, it prints "Sync is still in progress after 10
minutes", with commands to check the job (they pass `--region`), and exits 1. To
look at the jobs yourself:

```bash
# Get the knowledge base ID
KB_ID=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreKnowledgeBaseStack \
  --query 'Stacks[0].Outputs[?OutputKey==`KnowledgeBaseId`].OutputValue' \
  --output text)

# Check ingestion job status
DATA_SOURCE_ID=$(aws bedrock-agent list-data-sources --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" \
  --query 'dataSourceSummaries[0].dataSourceId' \
  --output text)
aws bedrock-agent list-ingestion-jobs --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" --data-source-id "$DATA_SOURCE_ID"

# Common fixes:
# 1. Check document formats (PDF, TXT, MD, DOCX, HTML)
# 2. Verify file sizes (< 50MB per file)
# 3. Ensure documents contain readable text
```

### Issue: No Documents in S3 Bucket

**Error Message:** `No objects found in bucket` **Symptoms:** Knowledge base has
no content to ingest

**Solution:**

```bash
# Upload the example documents and wait for the sync
./scripts/upload-documents.sh --examples --wait

# Or by hand
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)
aws s3 cp docs/knowledge-base-examples/ "s3://$BUCKET_NAME/" --recursive --no-follow-symlinks \
  --exclude "README.md" --region "$AWS_REGION"
aws s3 ls "s3://$BUCKET_NAME/" --region "$AWS_REGION"

# Start a new sync
./scripts/upload-documents.sh --sync-only --wait
```

### Issue: Knowledge Base Returns No Results

**Error Message:** `No relevant documents found` **Symptoms:** Agent cannot find
information from uploaded documents

**Solution:**

1. **Verify Ingestion Completed:**

```bash
# Check ingestion job status (KB_ID and DATA_SOURCE_ID as above)
aws bedrock-agent list-ingestion-jobs --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" --data-source-id "$DATA_SOURCE_ID"

# Status should be "COMPLETE"
```

2. **Test Knowledge Base Directly:**

```bash
# Test retrieval with the knowledge base's default search settings.
# The agent itself calls Retrieve with managedSearchConfiguration.
aws bedrock-agent-runtime retrieve --region "$AWS_REGION" \
  --knowledge-base-id "$KB_ID" \
  --retrieval-query text="test query"
```

3. **Check Document Content:**
   - Ensure documents contain searchable text
   - Verify documents are in supported formats
   - Check that document content matches your queries

## Phase 4: Application Testing Issues

### Issue: Web Interface Not Loading

**Error Message:** `403 Forbidden` or `404 Not Found` **Symptoms:** CloudFront
URL returns errors

**Solution:**

```bash
# Get the CloudFront URL and check the distribution status
aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreWebConsoleStack \
  --query 'Stacks[0].Outputs'

aws cloudfront list-distributions \
  --query 'DistributionList.Items[].{Id:Id,Status:Status,DomainName:DomainName}'

# Status should be "Deployed" (can take 10-15 minutes)
```

The website bucket blocks public access and is reachable only through CloudFront
Origin Access Control, so opening the bucket URL directly returns 403.

### Issue: User Registration Fails

**Error Message:** `InvalidParameterException: Invalid email address format` or
`InvalidPasswordException` **Symptoms:** Cannot create user accounts

**Solution:**

```bash
# Check Cognito User Pool configuration
USER_POOL_ID=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' \
  --output text)

aws cognito-idp describe-user-pool --region "$AWS_REGION" --user-pool-id "$USER_POOL_ID"

# Common fixes:
# 1. Use valid email format (user@domain.com)
# 2. Use a password of at least 12 characters
# 3. Check email verification settings
```

Self sign-up is off, so users can't register themselves. An administrator
creates them with `aws cognito-idp admin-create-user` (see
[DEPLOYMENT.md](DEPLOYMENT.md#42-sign-in)).

### Issue: API Returns 400, 401, 403, 500 or 502

**Symptoms:** Chat requests are rejected

**Solution:** The chat endpoint needs two tokens:
`Authorization: Bearer <ID token>` for the API Gateway authorizer and
`X-AgentCore-Token: <access token>` for AgentCore Runtime.

- **400**: the body failed API Gateway's request model (a field other than
  `message` and `sessionId`, a `message` over 4000 characters, a `sessionId`
  under 33 characters), isn't JSON, or has a `message` that is empty or only
  whitespace.
- **401**: the ID token is missing, expired or invalid (API Gateway).
- **403**: the access token is missing, or was issued to a different user or app
  client than the ID token; or the request sent a `sessionId` the API didn't
  create for this user (chat Lambda). Omit `sessionId` on a conversation's first
  message and send back the one the response returns. API Gateway itself returns
  403 for a path or method the API doesn't define ("Missing Authentication
  Token", or an Authorization header error when a token is sent).
- **500**: an internal error other than the agent, for example DynamoDB
  unavailable during the ownership check or the session write. Check the chat
  Lambda's log.
- **502**: the agent refused the request or failed, including when the runtime
  call returned an HTTP error or a reply that isn't JSON. The body has `error`
  and `message`, and no session is recorded. Check the agent's log group
  (`/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`) and the chat Lambda's
  log. A guardrail refusal is not an error: it comes back as a 200 with the
  refusal as the reply.

With `CORS_ORIGINS` set, a browser client on another origin sees API Gateway's
own 400, 401 and throttling responses as CORS errors, because they carry no CORS
header. Check the status in the API Gateway access log
(`/aws/apigateway/AgentCoreApi`).

Get fresh tokens as shown in [API_USAGE.md](API_USAGE.md), which has a table of
the status codes.

### Issue: API Gateway Timeout

**Error Message:** `504 Gateway Timeout` **Symptoms:** API requests take too
long or fail

**Solution:**

```bash
# View recent errors in the chat Lambda log
aws logs tail /aws/lambda/AgentCoreApi-Chat --since 1h --region "$AWS_REGION"

# And in the agent's own output
aws logs tail /aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT --since 1h --region "$AWS_REGION"

# Common fixes:
# 1. API Gateway ends every request at 29 seconds; ask a shorter question or
#    lower the knowledge base results the agent retrieves
# 2. Check Bedrock service quotas
```

### Issue: Agent Responses Are Slow

**Error Message:** No error, but responses take > 30 seconds **Symptoms:** Long
wait times for agent responses

**Solution:**

1. **Check Bedrock Quotas:**

```bash
# View service quotas
aws service-quotas list-service-quotas --region "$AWS_REGION" --service-code bedrock
```

2. **Find where the time goes:**
   - Open the request's trace in CloudWatch → Application Signals → Transaction
     Search, or the CloudWatch GenAI Observability page
   - Check the AgentCore usage logs in
     `/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent`

3. **Monitor Lambda Duration:**

```bash
# GNU date (Linux). On macOS use: START=$(date -u -v-1H +%Y-%m-%dT%H:%M:%SZ)
START=$(date -u -d '1 hour ago' +%Y-%m-%dT%H:%M:%SZ)

aws cloudwatch get-metric-statistics --region "$AWS_REGION" \
  --namespace AWS/Lambda \
  --metric-name Duration \
  --dimensions Name=FunctionName,Value=AgentCoreApi-Chat \
  --start-time "$START" \
  --end-time $(date -u +%Y-%m-%dT%H:%M:%SZ) \
  --period 300 \
  --statistics Average
```

## Phase 5: Operational Issues

### Issue: High Costs

**Symptoms:** Unexpected AWS charges

**Solution:**

1. **Know what bills while deployed:** the KMS key, the Secrets Manager secret
   for the initial user's password, and the CloudWatch dashboard and alarms bill
   even when the sample is idle. An `AgentCoreNetworkStack` left from an earlier
   version bills by the hour for its NAT gateway; delete it.
2. **Know what bills by use:** Bedrock model tokens, the managed knowledge base,
   AgentCore Runtime and Memory, Lambda, API Gateway, DynamoDB, S3, CloudFront,
   X-Ray spans and CloudWatch Logs.
3. **Act on it:**
   - Price your expected usage with the
     [AWS Pricing Calculator](https://calculator.aws)
   - Set up cost alerts and budgets
   - Keep Cognito self sign-up off so strangers cannot run up model costs
   - Clean up when you finish (see [Cleanup](../README.md#cleanup))

### Issue: Security Concerns

**Symptoms:** Security scan findings or compliance issues

**Solution:**

1. **Review Security Settings:**

```bash
# Check S3 bucket encryption (expect aws:kms)
aws s3api get-bucket-encryption --region "$AWS_REGION" --bucket "$BUCKET_NAME"

# Review IAM roles
aws iam list-roles --query 'Roles[?contains(RoleName, `AgentCore`)].RoleName'
```

2. **Add what the sample leaves to you:** see "What it leaves to you" in the
   README's [Security](../README.md#security) section (MFA, AWS WAF, CORS
   origins, retention and alerting) and
   [Production Hardening](SECURITY.md#production-hardening).

## General Debugging Strategies

### 1. Check CloudWatch Logs

```bash
# Chat Lambda
aws logs tail /aws/lambda/AgentCoreApi-Chat --follow --region "$AWS_REGION"

# API Gateway access logs
aws logs tail /aws/apigateway/AgentCoreApi --follow --region "$AWS_REGION"

# API Gateway execution logs
aws logs describe-log-groups --region "$AWS_REGION" --log-group-name-prefix API-Gateway-Execution-Logs_

# AgentCore usage logs
aws logs tail /aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent --follow --region "$AWS_REGION"

# The agent's own output: truncated IDs and errors, no chat text
aws logs describe-log-groups --region "$AWS_REGION" --log-group-name-prefix /aws/bedrock-agentcore/runtimes/
```

The runtime doesn't deliver AgentCore application logs, which record each
request's prompt. To debug with them, add an `APPLICATION_LOGS` entry to the
runtime's `loggingConfigs`
(`infrastructure/lib/stacks/agentcore-runtime-stack.ts`) in a non-production
account.

### 2. Monitor CloudFormation Events

```bash
# Check stack events for errors
aws cloudformation describe-stack-events --region "$AWS_REGION" \
  --stack-name AgentCoreApiStack \
  --query 'StackEvents[?ResourceStatus==`CREATE_FAILED` || ResourceStatus==`UPDATE_FAILED`]'
```

### 3. Validate Configuration

```bash
# Check environment configuration
cat infrastructure/.env

# Verify CDK synthesis (also bundles the agent zip). From the sample folder,
# install dependencies and build the web console first:
npm ci
npm run build --workspace=web-console
cd infrastructure && npx cdk synth
```

### 4. Test Individual Components

```bash
# Test the health endpoint
API_URL=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)
API_URL=${API_URL%/}

curl -X GET "$API_URL/api/health"

# Test the model directly through its inference profile (use the profile in
# AGENTCORE_MODEL_ID; the default us. profile works only in US Regions)
aws bedrock-runtime converse --region "$AWS_REGION" \
  --model-id us.anthropic.claude-sonnet-5-5 \
  --messages '[{"role":"user","content":[{"text":"Hello"}]}]'
```

## Getting Additional Help

### AWS Support Resources

- **AWS Support Center**: For service-specific issues and quota increases
- **AWS Documentation**: Guides for all services used
- **AWS re:Post**: Q&A platform for technical questions

### Monitoring and Alerting

The sample always deploys the `Knowledge-Base-RAG-Agent` CloudWatch dashboard
and alarms (API 5XX errors, chat function errors, and chat function duration
above 80% of its timeout). Alarms go to the SNS topic, which emails
`ALERT_EMAIL`, or `admin@example.com` if it isn't set. The recipient must
confirm the SNS subscription before alarm email arrives.

```bash
# Set up cost alerts. The sample ships no budget file: write my-budget.json
# yourself (see the AWS Budgets documentation for its format).
aws budgets create-budget \
  --account-id $(aws sts get-caller-identity --query Account --output text) \
  --budget file://my-budget.json
```

### Log Analysis

Use CloudWatch Logs Insights for log analysis:

```sql
-- Query for errors in Lambda logs
fields @timestamp, @message
| filter @message like /ERROR/
| sort @timestamp desc
| limit 20
```

---

_This troubleshooting guide covers the most common issues encountered during
deployment and operation. For issues not covered here, check CloudWatch logs for
detailed error information and consult AWS documentation for service-specific
guidance._
