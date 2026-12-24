#!/usr/bin/env node
import 'source-map-support/register';
import * as cdk from 'aws-cdk-lib';
import * as dotenv from 'dotenv';
import { AwsSolutionsChecks } from 'cdk-nag';

// Import all the modular stacks
import { SharedResourcesStack } from '../lib/stacks/shared-resources-stack';
import { NetworkStack } from '../lib/stacks/network-stack';
import { StorageStack } from '../lib/stacks/storage-stack';
import { CognitoStack } from '../lib/stacks/cognito-stack';
import { DatabaseStack } from '../lib/stacks/database-stack';
import { KnowledgeBaseStack } from '../lib/stacks/knowledge-base-stack';
import { AgentCoreMemoryStack } from '../lib/stacks/agentcore-memory-stack';
import { AgentCoreRuntimeStack } from '../lib/stacks/agentcore-runtime-stack';
import { ApiStack } from '../lib/stacks/api-stack';
import { MonitoringStack } from '../lib/stacks/monitoring-stack';
import { WebConsoleStack } from '../lib/stacks/web-console-stack';

// Import nag suppressions
import {
  applyNagSuppressions,
  suppressCognitoWarnings,
  suppressApiGatewayWarnings,
  suppressCloudFrontWarnings,
  suppressVpcWarnings,
} from '../lib/utils/nag-suppressions';

// Load environment variables
dotenv.config();

const app = new cdk.App({
  postCliContext: {
    // Grant S3 server access log delivery with a bucket policy, not the
    // LogDeliveryWrite ACL, so log buckets can keep ACLs disabled.
    '@aws-cdk/aws-s3:serverAccessLogsUseBucketPolicy': true,
  },
});

// Add cdk-nag security checks (only when CDK_NAG_ENABLED=true)
if (process.env.CDK_NAG_ENABLED === 'true') {
  cdk.Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
}

// Environment configuration
// The Region comes from the same places, in the same order, as scripts/deploy.sh
// and the AWS CLI: AWS_REGION, AWS_DEFAULT_REGION, then the CLI profile (which
// the CDK CLI passes in as CDK_DEFAULT_REGION). No silent default: a wrong one
// would split the deployment across Regions.
const region =
  process.env.AWS_REGION || process.env.AWS_DEFAULT_REGION || process.env.CDK_DEFAULT_REGION;
if (!region) {
  throw new Error('No AWS Region set. Set AWS_REGION, or a region in your AWS CLI profile.');
}
const account = process.env.CDK_DEFAULT_ACCOUNT;
const env = { account, region };

// Application configuration from environment variables
const config = {
  // AgentCore settings
  agentCoreModelId: process.env.AGENTCORE_MODEL_ID || 'us.anthropic.claude-sonnet-5-5',

  // Observability: set ENABLE_TRACING=false if Transaction Search is off
  tracingEnabled: process.env.ENABLE_TRACING !== 'false',

  // Network settings
  vpcCidr: process.env.VPC_CIDR || '10.0.0.0/18',
  vpcMaxAzs: parseInt(process.env.VPC_MAX_AZS || '2'),

  // Monitoring settings
  alertEmail: process.env.ALERT_EMAIL || 'admin@example.com',

  // API settings: exact origins allowed to call the API cross-origin, comma
  // separated. Empty (the default) means same-origin only, through CloudFront.
  corsOrigins: (process.env.CORS_ORIGINS || '')
    .split(',')
    .map(o => o.trim())
    .filter(o => o.length > 0),
};

// ============================================================================
// Stack Deployment Order:
// 1. Foundation Layer (no dependencies)
// 2. Core Infrastructure Layer
// 3. AgentCore Layer (Memory, then Runtime)
// 4. API Layer
// 5. Integration Layer (Monitoring, Web Console)
// ============================================================================

// 0. Shared Resources Layer - No dependencies (deployed first)
const sharedResourcesStack = new SharedResourcesStack(app, 'AgentCoreSharedResourcesStack', {
  env,
  description: 'Shared resources for AgentCore Template',
});

// 1. Foundation Layer - No dependencies
const networkStack = new NetworkStack(app, 'AgentCoreNetworkStack', {
  env,
  description: 'Network infrastructure for AgentCore Template',
  cidr: config.vpcCidr,
  maxAzs: config.vpcMaxAzs,
});

const storageStack = new StorageStack(app, 'AgentCoreStorageStack', {
  env,
  description: 'Storage infrastructure for AgentCore Template',
});

// 2. Core Infrastructure Layer
const cognitoStack = new CognitoStack(app, 'AgentCoreCognitoStack', {
  env,
  description: 'User authentication for AgentCore Template',
});

const databaseStack = new DatabaseStack(app, 'AgentCoreDatabaseStack', {
  env,
  vpc: networkStack.vpc,
  description: 'Database infrastructure for AgentCore Template',
});

const knowledgeBaseStack = new KnowledgeBaseStack(app, 'AgentCoreKnowledgeBaseStack', {
  env,
  bedrockRoleName: 'AgentCoreKnowledgeBaseRole',
  description: 'Managed Bedrock knowledge base for AgentCore Template',
});

// 3. AgentCore Layer
const agentCoreMemoryStack = new AgentCoreMemoryStack(app, 'AgentCoreMemoryStack', {
  env,
  description: 'AgentCore Memory for conversation context and long-term recall',
});

const agentCoreRuntimeStack = new AgentCoreRuntimeStack(app, 'AgentCoreRuntimeStack', {
  env,
  userPool: cognitoStack.userPool,
  userPoolClient: cognitoStack.userPoolClient,
  modelId: config.agentCoreModelId,
  tracingEnabled: config.tracingEnabled,
  description: 'AgentCore Runtime for AI agent execution',
});

// 4. API Layer
const apiStack = new ApiStack(app, 'AgentCoreApiStack', {
  env,
  vpc: networkStack.vpc,
  userPool: cognitoStack.userPool,
  corsOrigins: config.corsOrigins,
  description: 'API Gateway for AgentCore Template',
});

// 5. Integration Layer
const monitoringStack = new MonitoringStack(app, 'AgentCoreMonitoringStack', {
  env,
  alertEmail: config.alertEmail,
  description: 'Monitoring and alerting for AgentCore Template',
});

const webConsoleStack = new WebConsoleStack(app, 'AgentCoreWebConsoleStack', {
  env,
  userPoolId: cognitoStack.userPool.userPoolId,
  userPoolClientId: cognitoStack.userPoolClient.userPoolClientId,
  identityPoolId: cognitoStack.identityPool.ref,
  apiGatewayId: apiStack.api.restApiId,
  description: 'Web console for AgentCore Template',
});

// ============================================================================
// Stack Dependencies
// ============================================================================

// Foundation layer dependencies
databaseStack.addDependency(networkStack);

// Cognito's initial-user Lambda uses the common layer; its secret uses the KMS key
cognitoStack.addDependency(sharedResourcesStack);
cognitoStack.addDependency(storageStack);

// Every stack that encrypts with the template key or logs to its access logs bucket
networkStack.addDependency(storageStack);
databaseStack.addDependency(storageStack);
apiStack.addDependency(storageStack);
monitoringStack.addDependency(storageStack);

// Knowledge base depends on storage (for the KMS key)
knowledgeBaseStack.addDependency(storageStack);

// AgentCore Memory depends on storage (for KMS key)
agentCoreMemoryStack.addDependency(storageStack);

// AgentCore Runtime depends on:
// - Cognito (for authentication)
// - Knowledge base (for RAG)
// - Memory (for conversation context)
agentCoreRuntimeStack.addDependency(cognitoStack);
agentCoreRuntimeStack.addDependency(knowledgeBaseStack);
agentCoreRuntimeStack.addDependency(agentCoreMemoryStack);

// API layer dependencies
apiStack.addDependency(networkStack);
apiStack.addDependency(cognitoStack);
apiStack.addDependency(sharedResourcesStack);
apiStack.addDependency(databaseStack);
apiStack.addDependency(agentCoreRuntimeStack);

// Integration layer dependencies
monitoringStack.addDependency(apiStack);
webConsoleStack.addDependency(apiStack);
webConsoleStack.addDependency(cognitoStack);
webConsoleStack.addDependency(storageStack);

// ============================================================================
// Tags
// ============================================================================
cdk.Tags.of(app).add('Project', 'AgentCoreTemplate');
cdk.Tags.of(app).add('ManagedBy', 'CDK');
cdk.Tags.of(app).add('Architecture', 'AgentCore');

// ============================================================================
// CDK-NAG Suppressions (only when CDK_NAG_ENABLED=true)
// ============================================================================
if (process.env.CDK_NAG_ENABLED === 'true') {
  // Apply common suppressions to all stacks
  [
    sharedResourcesStack,
    networkStack,
    storageStack,
    cognitoStack,
    databaseStack,
    knowledgeBaseStack,
    agentCoreMemoryStack,
    agentCoreRuntimeStack,
    apiStack,
    monitoringStack,
    webConsoleStack,
  ].forEach(stack => {
    applyNagSuppressions(stack);
  });

  // Apply specific suppressions
  suppressCognitoWarnings(cognitoStack);
  suppressApiGatewayWarnings(apiStack);
  suppressCloudFrontWarnings(webConsoleStack);
  suppressVpcWarnings(networkStack);
}
