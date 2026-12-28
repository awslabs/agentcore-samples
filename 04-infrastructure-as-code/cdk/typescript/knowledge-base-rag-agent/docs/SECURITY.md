# Security

## Security Features Implemented

This Bedrock AgentCore Template implements security controls following AWS best
practices and the Well-Architected Framework security pillar. It is sample code
for non-production use; see [Production Hardening](#production-hardening) for
what it leaves to you.

### 🔐 Authentication & Authorization

- **AWS Cognito User Pool** - Secure user authentication with email verification
- **Enhanced Password Policy** - 12-character minimum with complexity
  requirements
- **Self Sign-up Off** - Only an administrator creates users, so strangers can't
  create accounts and run up model costs
- **API Gateway Authorizers** - The Cognito authorizer validates the ID token
  (`Authorization: Bearer <ID token>`) on protected endpoints
- **AgentCore Runtime Token Validation** - The chat Lambda passes the user's
  Cognito access token (`X-AgentCore-Token`) to AgentCore Runtime over HTTPS,
  and the runtime validates it (OAuth)
- **Token Bound to the Signed-In User** - The chat Lambda refuses an
  `X-AgentCore-Token` whose `sub` or app client differs from the ID token the
  authorizer verified
- **Agent Identity From the Token** - AgentCore Runtime forwards the validated
  `Authorization` header (request header allowlist), and the agent takes the
  user from its `sub` claim. It ignores any `user_id` or `session_id` in the
  payload, and refuses a runtime session ID that doesn't start with the caller's
  `sub`, so a user calling the runtime directly can't reach another user's
  memory or session
- **One Agent per Invocation** - The agent is built for each request, so no
  conversation state is shared between users served by the same runtime process
- **Chat Lambda Has No Bedrock or AgentCore Permissions** - Its own grants are
  DynamoDB read and write on the `AgentCore-Sessions` table, which records who
  owns each chat session, plus use of the KMS key through DynamoDB. Like every
  Lambda function's role, it also has the `AWSLambdaBasicExecutionRole` managed
  policy (see below)
- **IAM Least Privilege** - Each role grants only what its function uses. The
  runtime can call `bedrock:Retrieve` on this knowledge base only, use this
  memory only, use this key only, and invoke only the configured model. The
  exceptions are named:
  - AWS managed policies: `AWSLambdaBasicExecutionRole` on every Lambda
    function's role (CDK's default; it allows writing to any log group) and
    `AmazonAPIGatewayPushToCloudWatchLogs` on API Gateway's logging role.
  - The AgentCore Runtime construct grants the runtime's role workload access
    tokens and log writes for any agent in the account. The stack adds Deny
    statements that confine both to this runtime's own workload identity
    (`knowledge_base_rag_agent-*`) and log groups
    (`/aws/bedrock-agentcore/runtimes/knowledge_base_rag_agent-*`).
  - X-Ray and CloudWatch metrics actions, which don't support resource scoping.
    The metrics grant is conditioned on the `bedrock-agentcore` namespace.

  A unit test synthesizes every stack and fails on any other type-wide or
  account-wide grant and on any other managed policy.

- **Service Role Trust** - The runtime, memory and knowledge base roles trust
  their service only for this account, with `aws:SourceAccount` and
  `aws:SourceArn` conditions. The Lambda and API Gateway logging roles have no
  such conditions

### 🔒 Data Protection

- **Encryption at Rest** - One customer managed KMS key, with rotation on,
  encrypts the knowledge base and website buckets, the managed knowledge base's
  vector store, AgentCore Memory, the DynamoDB table, the log groups the stacks
  create (including API Gateway's execution log group), the initial-user secret
  and the alert SNS topic. Not encrypted with the sample's key: the account-wide
  `aws/spans` log group (traces) and the log groups of CDK's S3 auto-delete
  Lambda functions
- **Access Logs Bucket** - A separate bucket receives S3 server access logs from
  every other bucket. It uses SSE-S3, because S3 server access log delivery to a
  bucket supports SSE-S3 only (S3 User Guide,
  [Logging requests with server access logging](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ServerLogs.html),
  comparison table: "AWS KMS encryption ... No (SSE-S3 only)"). It has ACLs
  disabled and expires objects after 90 days.
- **Encryption in Transit** - Every bucket denies non-TLS requests; CloudFront
  serves HTTPS only
- **Short-lived Tokens** - 1-hour access and ID tokens with refresh capability.
  Signing out revokes the refresh token (see
  [Known Limitations](#known-limitations))
- **Message Text Kept Out of Logs** - The chat Lambda logs message and response
  lengths and truncated IDs, not message text or the user's email. The agent's
  own output has truncated IDs and errors, no chat text. The runtime delivers
  AgentCore usage logs only, not application logs, which record each request's
  prompt
- **Minimal Session Records** - The `AgentCore-Sessions` table stores only
  `sessionId`, `userId` and `timestamp`. Conversation turns live in AgentCore
  Memory
- **Bedrock Guardrail** - Every model call goes through a versioned guardrail,
  encrypted with the sample's key. On input it evaluates the user's message
  only: the agent puts long-term memories in the system prompt and earlier turns
  in prior messages, so the prompt attack filter doesn't mistake them for an
  attack. Bedrock's prompt attack filter never evaluates tool results, so
  knowledge base passages are not checked for prompt attacks; only upload
  documents you trust. The guardrail has a prompt attack filter; content filters
  (sexual, violence, hate, insults, misconduct) on the user's message and the
  model's reply; the managed profanity word list; and sensitive information
  filters that mask email addresses and phone numbers and block credentials,
  card and Social Security numbers. When the guardrail intervenes on the input
  or the output, the agent returns the refusal and stores nothing from that turn
  in AgentCore Memory, so a blocked prompt is neither replayed as history in
  later turns nor extracted into long-term memory
- **Browser Token Storage** - The web console keeps Cognito tokens in
  `sessionStorage`, so they last only as long as the tab
- **No Fixed API Host** - Without a configured API URL the web console uses its
  own `/api` path, so the ID token never goes to a host the deployment doesn't
  own
- **Password Not Printed** - `deploy.sh` prints the command that reads the
  initial password from Secrets Manager, not the password
- **Generic Errors** - The agent and the chat API return generic error messages;
  details go to the logs only. When the agent refuses or fails, including when
  the runtime call returns an HTTP error or a reply that isn't JSON, the chat
  API returns 502. Any other internal error (for example DynamoDB unavailable
  during the ownership check or the session write) returns 500. The session is
  recorded only when the agent answers
- **No Hardcoded Secrets** - The initial user's password is in Secrets Manager
  (`KnowledgeBaseRagAgent/InitialUserPassword`). It is temporary: Cognito makes
  the user choose a new one at first sign-in, so the stored copy stops working
- **Pinned Agent Dependencies** - The agent's Python packages install only from
  `requirements.lock` with `--require-hashes`, so a package that doesn't match
  its recorded hash fails the build. A test fails when `requirements.txt` and
  the lock disagree. `./scripts/test-agent.sh` installs the same lock, and
  pytest from `requirements-test.lock`, with hashes required

### 🛡️ Network Security

- **CloudFront OAC** - Modern origin access control (not deprecated OAI)
- **S3 Public Access Blocked** - All buckets secured with proper access policies
- **CORS Off by Default** - The web console and the API share one CloudFront
  origin, so the API sends no CORS headers. `CORS_ORIGINS` accepts exact origins
  only (a wildcard fails the deploy), never allows credentials, and allows the
  headers the console sends. The chat Lambda answers with the matching origin;
  API Gateway's own error responses (401, 400 from the validator, throttling)
  carry no CORS header, so a cross-origin browser client sees a CORS error
  instead of the status
- **Rate Limiting** - API Gateway stage throttling (100 req/sec, 200 burst). The
  limit is shared by all callers, not per user; add AWS WAF rate-based rules for
  per-client limits
- **Request Validation** - API Gateway checks the chat request body against a
  JSON schema (`message` 1-4000 characters, an optional `sessionId` of 33-256
  characters, no other fields) whatever its Content-Type, before Lambda runs.
  The Lambda applies the same rules itself, and also refuses a body that isn't
  JSON and a message that is only whitespace (400)
- **Security Headers** - CloudFront adds `Strict-Transport-Security`, a
  `Content-Security-Policy` that allows scripts from the site only and
  connections to the site and Cognito, `X-Frame-Options: DENY`,
  `X-Content-Type-Options` and a referrer policy
- **Health Checks Run No Code** - `/api/health` and `/api/auth-health` are API
  Gateway mock integrations, so nothing logs the request or its token

### 📊 Monitoring & Compliance

- **CloudWatch Logging** - S3 server access logs, API Gateway access and
  execution logs, AgentCore usage logs, the agent's and the Lambda's own logs,
  and X-Ray traces. API Gateway data trace (full request and response bodies) is
  off, and AgentCore application logs are not delivered, so chat messages and
  tokens are not written to logs.
- **CloudFront Access Logs** - Standard logging (v2) to an encrypted CloudWatch
  log group, created only when deploying to us-east-1. CloudFront log deliveries
  can be created only there; in another Region the stack skips them and warns at
  synth.
- **Alarms** - Alarm notifications go to an SNS topic that emails `ALERT_EMAIL`,
  or `admin@example.com` if it isn't set. The recipient must confirm the SNS
  subscription before any alarm email arrives.
- **Log Retention** - The log groups the stacks create, including API Gateway's
  execution log group (`API-Gateway-Execution-Logs_<api-id>/v1`), are kept for
  one week and encrypted with the KMS key. The account-wide `aws/spans` group
  and the log groups of CDK's S3 auto-delete Lambda functions are neither; they
  have no retention and stay after `cdk destroy`
- **Session Ownership** - The chat Lambda creates each session ID, records its
  owner in DynamoDB, and refuses a session ID it didn't create for the caller
  (403)

## Quick Security Validation

After deployment, validate that security controls are working properly. The
`aws` commands pass `--region "$AWS_REGION"`; set it in the shell to your deploy
Region first.

### 1. Verify S3 Bucket Security

```bash
# Get bucket name from CloudFormation outputs
BUCKET_NAME=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)

# Verify public access is blocked
aws s3api get-public-access-block --region "$AWS_REGION" --bucket "$BUCKET_NAME"

# Verify encryption is enabled (expect aws:kms with the sample's key)
aws s3api get-bucket-encryption --region "$AWS_REGION" --bucket "$BUCKET_NAME"
```

### 2. Test API Authentication

```bash
# Get API endpoint (ends in /v1/)
API_ENDPOINT=$(aws ssm get-parameter --region "$AWS_REGION" \
  --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)

# Test unauthenticated access (should return 401)
curl -X POST "${API_ENDPOINT}api/chat/invoke" \
  -H "Content-Type: application/json" \
  -d '{"message":"test"}'

# Health check should work without auth
curl "${API_ENDPOINT}api/health"
```

### 3. Verify HTTPS Enforcement

```bash
# Get CloudFront domain
CLOUDFRONT_DOMAIN=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreWebConsoleStack \
  --query 'Stacks[0].Outputs[?OutputKey==`WebsiteUrl`].OutputValue' \
  --output text)

# Test HTTP redirect (should redirect to HTTPS)
curl -I ${CLOUDFRONT_DOMAIN/https:/http:}
```

### 4. Check Cognito Password Policy

```bash
# Get User Pool ID
USER_POOL_ID=$(aws cloudformation describe-stacks --region "$AWS_REGION" \
  --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' \
  --output text)

# Verify password policy (should show 12-character minimum)
aws cognito-idp describe-user-pool --region "$AWS_REGION" --user-pool-id "$USER_POOL_ID" \
  --query 'UserPool.Policies.PasswordPolicy'
```

## Known Limitations

These are accepted for a sample. Review each before real use.

- **Default CloudFront certificate** - The `*.cloudfront.net` certificate allows
  CloudFront's legacy TLS security policy. Use a custom domain with an ACM
  certificate and `TLSv1.2_2021` to set the minimum TLS version.
- **Public API endpoint** - API Gateway is a public regional endpoint, because
  the web console calls it from the browser. Every route except the health
  checks needs a Cognito token. Add AWS WAF, or a private API, for real use.
- **One shared knowledge base** - Every signed-in user searches the same
  knowledge base. Only an administrator, with the upload script, adds documents
  to it. Use separate knowledge bases or metadata filters if users must not see
  each other's documents.
- **Prompt injection through documents** - Knowledge base passages aren't
  checked for prompt attacks, and every signed-in user's agent reads every
  document. A document with instructions in it can steer the agent's answers.
  The agent's only tool is a read-only knowledge base search, and the reply
  still goes through the guardrail. Upload only documents you trust.
- **Tokens valid until they expire** - Signing out revokes the refresh token
  only. Access and ID tokens already issued stay valid until they expire (1
  hour), so a copied token keeps working until then, even after the user signs
  out.
- **Initial password** - The initial user's temporary password stays in Secrets
  Manager after it is replaced; it no longer signs in. Cognito expires an unused
  temporary password after 7 days: reset it with
  `aws cognito-idp admin-set-user-password` (without `--permanent`).
- **Traces** - The runtime keeps chat text out of its OpenTelemetry traces
  (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false`, and Strands span
  redaction through `OTEL_SEMCONV_STABILITY_OPT_IN`); spans keep timing, token
  counts and tool names. They go to the account-wide `aws/spans` log group,
  which this sample does not create or encrypt with its key, and which has no
  retention. To debug with full prompts, remove those two variables in a
  non-production account. The runtime doesn't deliver AgentCore's application
  logs, which record each request's prompt. To debug with them, add an
  `APPLICATION_LOGS` entry to the runtime's `loggingConfigs`
  (`infrastructure/lib/stacks/agentcore-runtime-stack.ts`) in a non-production
  account.
- **Direct runtime calls** - A signed-in user can call AgentCore Runtime
  directly with their own access token, skipping API Gateway's throttling. The
  agent applies the same checks as the chat API (verified token, own session, a
  text prompt of at most 4000 characters), but there is no per-user request
  quota at the runtime; AgentCore's service quotas are the limit.
- **Knowledge base role trust** - The knowledge base's service role trusts
  Bedrock for any knowledge base in this account and Region
  (`knowledge-base/*`), not only this one: the role must exist before the
  knowledge base, whose ID is assigned at creation. Only principals that can
  create knowledge bases and pass this role can use that.
- **Tokens readable by page scripts** - Any script running in the page can read
  `sessionStorage`. The content security policy limits scripts to the site's own
  files, and the chat view renders Markdown without raw HTML.
- **Development dependencies** - `npm audit` reports moderate advisories in
  `glob` and `minimatch`, used only by the lint and test tooling, never by
  deployed code. `sharp` (LGPL `libvips` binaries) is an optional Next.js
  dependency for image optimization, which the static export turns off, so it is
  not part of the built site.

## Production Hardening

This sample is not production-hardened. Before real use, implement at least
these:

- **Keep Cognito self sign-up off**, and add MFA or your own identity provider
- **Set `RemovalPolicy.RETAIN`** on the data stores you need to keep (only the
  DynamoDB table and the KMS key are retained after `cdk destroy`; the knowledge
  base bucket is deleted with its documents. See [Cleanup](../README.md#cleanup)
  for everything that stays)
- **Meet your organization's** logging retention, alerting and incident response
  requirements

Also consider:

### 🔒 Enhanced Access Control

- **Multi-Factor Authentication (MFA)** - Enable MFA for all Cognito users, or
  use your own identity provider
- **IP Allowlisting** - Restrict admin access to specific IP ranges
- **VPC Integration (optional)** - The sample runs nothing in a VPC. If your
  network rules require it, run the chat Lambda in private subnets
- **VPC Endpoints** - Use VPC endpoints for AWS service communication

### 🛡️ Advanced Threat Protection

- **AWS WAF** - Add Web Application Firewall to CloudFront and API Gateway
- **AWS GuardDuty** - Enable threat detection and monitoring
- **AWS Security Hub** - Centralized security findings and compliance
- **AWS Config** - Monitor configuration compliance

### 🔐 Enhanced Data Protection

- **Key Management** - The sample creates one customer managed KMS key; review
  its key policy and decide whether to use separate keys per data store
- **S3 Versioning** - The knowledge base bucket is not versioned; enable
  versioning if you need to recover deleted or overwritten documents
- **Cross-Region Backup** - Implement disaster recovery procedures

### 📊 Advanced Monitoring

- **CloudWatch Alarms** - Set up alerts for security events
- **AWS CloudTrail Insights** - Detect unusual API activity patterns
- **Custom Metrics** - Monitor business-specific security metrics
- **Automated Response** - Use Lambda for automated incident response

### 🏢 Compliance & Governance

- **AWS Organizations** - Use Service Control Policies (SCPs) for account
  governance
- **AWS Audit Manager** - Automate compliance evidence collection
- **Resource Tagging** - Implement comprehensive tagging strategy
- **Cost Allocation** - Monitor security-related costs

## Compliance

This template implements security controls that map to parts of these compliance
frameworks. As sample code, it does not by itself make a deployment compliant:

- **SOC 2 Type II** - Logical access controls, encryption, monitoring
- **ISO 27001** - Information security management system controls
- **NIST Cybersecurity Framework** - Identify, Protect, Detect, Respond, Recover
- **GDPR/CCPA** - Data protection and privacy controls

All AWS services used are covered by AWS compliance programs including SOC, ISO,
PCI DSS, HIPAA, and FedRAMP.

## Security Resources

### AWS Security Documentation

- [AWS Well-Architected Security Pillar](https://docs.aws.amazon.com/wellarchitected/latest/security-pillar/)
- [Amazon Bedrock Security](https://docs.aws.amazon.com/bedrock/latest/userguide/security.html)
- [AWS Cognito Security Best Practices](https://docs.aws.amazon.com/cognito/latest/developerguide/security.html)
- [IAM Best Practices](https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html)

### Security Tools

- [AWS Security Hub](https://aws.amazon.com/security-hub/) - Centralized
  security findings
- [AWS GuardDuty](https://aws.amazon.com/guardduty/) - Threat detection
- [AWS Config](https://aws.amazon.com/config/) - Configuration compliance
- [AWS CloudTrail](https://aws.amazon.com/cloudtrail/) - API activity logging

---

**Note:** This is sample code for non-production use. Before any real use,
review the "Production Hardening" section and implement additional controls
based on your specific security requirements and compliance needs.
