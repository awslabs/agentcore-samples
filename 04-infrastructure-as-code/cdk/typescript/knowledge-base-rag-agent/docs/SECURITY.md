# Security

## Security Features Implemented

This Bedrock AgentCore Template implements security controls following AWS best practices and the Well-Architected Framework security pillar. It is sample code for non-production use; see [Production Hardening](#production-hardening) for what it leaves to you.

### 🔐 Authentication & Authorization
- **AWS Cognito User Pool** - Secure user authentication with email verification
- **Enhanced Password Policy** - 12-character minimum with complexity requirements
- **Self Sign-up Off** - Only an administrator creates users, so strangers can't create accounts and run up model costs
- **API Gateway Authorizers** - The Cognito authorizer validates the ID token (`Authorization: Bearer <ID token>`) on protected endpoints
- **AgentCore Runtime Token Validation** - The chat Lambda passes the user's Cognito access token (`X-AgentCore-Token`) to AgentCore Runtime over HTTPS, and the runtime validates it (OAuth)
- **Chat Lambda Has No Bedrock or AgentCore Permissions** - Its only grants are `dynamodb:PutItem` and `dynamodb:Query` on `AgentCore-ChatHistory` and `AgentCore-Sessions`, plus KMS decrypt through DynamoDB
- **IAM Least Privilege** - Roles are scoped to the sample's own resources. The runtime can call `bedrock:Retrieve` on this knowledge base only, use this memory only, use this key only, and invoke only the configured model. A unit test synthesizes every stack and fails on wildcard grants outside a short allowlist of actions that don't support resource-level permissions.
- **Service Role Trust** - The runtime, memory and knowledge base roles trust their service only for this account, with `aws:SourceAccount` and `aws:SourceArn` conditions

### 🔒 Data Protection
- **Encryption at Rest** - One customer managed KMS key, with rotation on, encrypts the data, knowledge base and website buckets, the managed knowledge base's vector store, AgentCore Memory, both DynamoDB tables, every log group, the initial-user secret and the alert SNS topic
- **Access Logs Bucket** - A separate bucket receives S3 server access logs from every other bucket. It uses SSE-S3, which S3 log delivery requires, has ACLs disabled, and expires objects after 90 days.
- **Encryption in Transit** - Every bucket denies non-TLS requests; CloudFront serves HTTPS only
- **Short-lived Tokens** - 1-hour access tokens with refresh capability
- **Input Sanitization** - PII detection and masking in logs
- **No Hardcoded Secrets** - The initial user's password is in Secrets Manager (`KnowledgeBaseRagAgent/InitialUserPassword`)

### 🛡️ Network Security
- **CloudFront OAC** - Modern origin access control (not deprecated OAI)
- **S3 Public Access Blocked** - All buckets secured with proper access policies
- **CORS Configuration** - `CORS_ORIGINS` defaults to `*`; restrict it to your web console's origin
- **Rate Limiting** - API Gateway throttling (100 req/sec, 200 burst)

### 📊 Monitoring & Compliance
- **CloudWatch Logging** - S3 server access logs, API Gateway access logs, runtime and Lambda logs, and X-Ray traces. API Gateway data trace (full request and response bodies) is off, so chat messages and tokens are not written to logs.
- **Log Retention** - Log groups are kept for one week (the network log group for one month) and encrypted with the KMS key
- **Session Tracking** - User-scoped session management with DynamoDB
- **Resource-Level Authorization** - Users can only access their own data
- **Audit-Ready** - All security events logged for compliance

## Quick Security Validation

After deployment, validate that security controls are working properly:

### 1. Verify S3 Bucket Security
```bash
# Get bucket name from CloudFormation outputs
BUCKET_NAME=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/KnowledgeBaseBucket \
  --query 'Parameter.Value' --output text)

# Verify public access is blocked
aws s3api get-public-access-block --bucket $BUCKET_NAME

# Verify encryption is enabled (expect aws:kms with the sample's key)
aws s3api get-bucket-encryption --bucket $BUCKET_NAME
```

### 2. Test API Authentication
```bash
# Get API endpoint (ends in /v1/)
API_ENDPOINT=$(aws ssm get-parameter \
  --name /AgentCoreTemplate/ApiEndpoint \
  --query 'Parameter.Value' --output text)

# Test unauthenticated access (should return 401/403)
curl -X POST "${API_ENDPOINT}api/chat/invoke" \
  -H "Content-Type: application/json" \
  -d '{"message":"test"}'

# Health check should work without auth
curl "${API_ENDPOINT}api/health"
```

### 3. Verify HTTPS Enforcement
```bash
# Get CloudFront domain
CLOUDFRONT_DOMAIN=$(aws cloudformation describe-stacks \
  --stack-name AgentCoreWebConsoleStack \
  --query 'Stacks[0].Outputs[?OutputKey==`WebsiteUrl`].OutputValue' \
  --output text)

# Test HTTP redirect (should redirect to HTTPS)
curl -I ${CLOUDFRONT_DOMAIN/https:/http:}
```

### 4. Check Cognito Password Policy
```bash
# Get User Pool ID
USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name AgentCoreCognitoStack \
  --query 'Stacks[0].Outputs[?OutputKey==`UserPoolId`].OutputValue' \
  --output text)

# Verify password policy (should show 12-character minimum)
aws cognito-idp describe-user-pool --user-pool-id $USER_POOL_ID \
  --query 'UserPool.Policies.PasswordPolicy'
```

## Production Hardening

This sample is not production-hardened. Before real use, implement at least these:

- **Keep Cognito self sign-up off**, and add MFA or your own identity provider
- **Restrict `CORS_ORIGINS`** to your web console's origin
- **Set `RemovalPolicy.RETAIN`** on the data stores you need to keep (only the data bucket and the DynamoDB tables keep their data on `cdk destroy`)
- **Meet your organization's** logging retention, alerting and incident response requirements

Also consider:

### 🔒 Enhanced Access Control
- **Multi-Factor Authentication (MFA)** - Enable MFA for all Cognito users, or use your own identity provider
- **IP Allowlisting** - Restrict admin access to specific IP ranges
- **VPC Integration** - Deploy Lambda functions in private subnets
- **VPC Endpoints** - Use VPC endpoints for AWS service communication

### 🛡️ Advanced Threat Protection
- **AWS WAF** - Add Web Application Firewall to CloudFront and API Gateway
- **AWS GuardDuty** - Enable threat detection and monitoring
- **AWS Security Hub** - Centralized security findings and compliance
- **AWS Config** - Monitor configuration compliance

### 🔐 Enhanced Data Protection
- **Key Management** - The sample creates one customer managed KMS key; review its key policy and decide whether to use separate keys per data store
- **S3 Versioning** - Enable versioning for data recovery
- **Cross-Region Backup** - Implement disaster recovery procedures

### 📊 Advanced Monitoring
- **CloudWatch Alarms** - Set up alerts for security events
- **AWS CloudTrail Insights** - Detect unusual API activity patterns
- **Custom Metrics** - Monitor business-specific security metrics
- **Automated Response** - Use Lambda for automated incident response

### 🏢 Compliance & Governance
- **AWS Organizations** - Use Service Control Policies (SCPs) for account governance
- **AWS Audit Manager** - Automate compliance evidence collection
- **Resource Tagging** - Implement comprehensive tagging strategy
- **Cost Allocation** - Monitor security-related costs

## Compliance

This template implements security controls that map to parts of these compliance frameworks. As sample code, it does not by itself make a deployment compliant:

- **SOC 2 Type II** - Logical access controls, encryption, monitoring
- **ISO 27001** - Information security management system controls
- **NIST Cybersecurity Framework** - Identify, Protect, Detect, Respond, Recover
- **GDPR/CCPA** - Data protection and privacy controls (PII sanitization)

All AWS services used are covered by AWS compliance programs including SOC, ISO, PCI DSS, HIPAA, and FedRAMP.

## Security Resources

### AWS Security Documentation
- [AWS Well-Architected Security Pillar](https://docs.aws.amazon.com/wellarchitected/latest/security-pillar/)
- [Amazon Bedrock Security](https://docs.aws.amazon.com/bedrock/latest/userguide/security.html)
- [AWS Cognito Security Best Practices](https://docs.aws.amazon.com/cognito/latest/developerguide/security.html)
- [IAM Best Practices](https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html)

### Security Tools
- [AWS Security Hub](https://aws.amazon.com/security-hub/) - Centralized security findings
- [AWS GuardDuty](https://aws.amazon.com/guardduty/) - Threat detection
- [AWS Config](https://aws.amazon.com/config/) - Configuration compliance
- [AWS CloudTrail](https://aws.amazon.com/cloudtrail/) - API activity logging

---

**Note:** This is sample code for non-production use. Before any real use, review the "Production Hardening" section and implement additional controls based on your specific security requirements and compliance needs.
