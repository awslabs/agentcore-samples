import { NagSuppressions } from 'cdk-nag';
import { Stack } from 'aws-cdk-lib';

/**
 * Apply cdk-nag suppressions for acceptable warnings in the Knowledge Base RAG Agent
 * This is an educational template, so some best practices are relaxed for simplicity
 */
export function applyNagSuppressions(stack: Stack): void {
  // Suppress IAM4: AWS Managed Policies
  // Justification: Using AWS managed policies for Lambda execution is standard practice
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-IAM4',
      reason:
        'AWS managed policies (AWSLambdaBasicExecutionRole) are standard for Lambda functions',
    },
  ]);

  // Suppress Lambda4: Lambda DLQ
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-Lambda4',
      reason:
        'DLQ not required for educational template Lambda functions; add in production workloads',
    },
  ]);

  // Suppress Lambda6: Lambda reserved concurrency
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-Lambda6',
      reason: 'Reserved concurrency not set for educational templates; configure in production',
    },
  ]);

  // Suppress Lambda10: Lambda code signing
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-Lambda10',
      reason: 'Code signing not required for educational templates',
    },
  ]);

  // Suppress IAM5: Wildcard Permissions
  // Justification: Bedrock model and AgentCore resource ARNs are created at deploy time
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-IAM5',
      reason:
        'Wildcards cover Bedrock foundation models and inference profiles across Regions, and AgentCore resources created at deploy time',
    },
  ]);
}

/**
 * Apply suppressions for Cognito warnings
 */
export function suppressCognitoWarnings(stack: Stack): void {
  // Suppress COG2: MFA
  // Justification: MFA is optional for demo templates, should be enabled in production
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-COG2',
      reason:
        'MFA is optional for educational templates. Enable in production for enhanced security.',
    },
  ]);

  // Suppress COG3: Advanced Security Mode
  // Justification: Advanced Security Mode requires Cognito Plus plan (additional cost)
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-COG3',
      reason:
        'Advanced Security Mode requires Cognito Plus feature plan. Enable in production if budget allows.',
    },
  ]);

  // Suppress COG8: Cognito Plus feature plan (threat protection), for the same
  // reason as COG3
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-COG8',
      reason:
        'The Plus feature plan costs extra per user; turn it on in production for threat protection.',
    },
  ]);

  // Suppress SMG4: Secrets Manager Automatic Rotation
  // Justification: Automatic rotation is optional for initial user passwords in demo templates
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-SMG4',
      reason:
        'Automatic rotation is optional for initial user passwords in educational templates. Enable in production for enhanced security.',
    },
  ]);
}

/**
 * Apply suppressions for API Gateway warnings
 */
export function suppressApiGatewayWarnings(stack: Stack): void {
  // Suppress APIG3: WAF Integration
  // Justification: WAF is optional for demo templates, adds significant cost
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-APIG3',
      reason:
        'AWS WAF integration is optional for educational templates. Enable in production for DDoS protection.',
    },
  ]);

  // Suppress APIG4: Authorization (for health check endpoint only)
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-APIG4',
      reason: 'Health check endpoint is intentionally public for monitoring',
    },
  ]);

  // Suppress COG4: Cognito Authorizer (for health check endpoint only)
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-COG4',
      reason: 'Health check endpoint does not require authentication',
    },
  ]);
}

/**
 * Apply suppressions for CloudFront warnings
 */
export function suppressCloudFrontWarnings(stack: Stack): void {
  // Suppress CFR1: Geo Restrictions
  // Justification: Geo restrictions are optional for demo templates
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-CFR1',
      reason:
        'Geo restrictions are optional for educational templates. Configure based on compliance requirements.',
    },
  ]);

  // Suppress CFR2: WAF Integration
  // Justification: WAF is optional for demo templates, adds significant cost
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-CFR2',
      reason:
        'AWS WAF integration is optional for educational templates. Enable in production for DDoS protection.',
    },
  ]);

  // Suppress CFR3: CloudFront Access Logging
  // Justification: Access logging is optional for demo templates
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-CFR3',
      reason:
        'CloudFront access logging is optional for educational templates. Enable in production.',
    },
  ]);

  // Suppress CFR4: TLS Version
  // Justification: the *.cloudfront.net default certificate can't set a
  // minimum TLS version; a custom domain and certificate can (docs/SECURITY.md)
  NagSuppressions.addStackSuppressions(stack, [
    {
      id: 'AwsSolutions-CFR4',
      reason:
        'The default CloudFront certificate cannot set a minimum TLS version; use a custom domain and certificate in production',
    },
  ]);
}
