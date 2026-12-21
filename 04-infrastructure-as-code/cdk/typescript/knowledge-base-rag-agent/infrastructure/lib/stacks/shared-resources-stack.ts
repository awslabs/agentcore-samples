import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import * as path from 'path';

/**
 * Properties for the Shared Resources Stack
 */
// No specific props needed for now; kept as a named type for future extensibility
export type SharedResourcesStackProps = cdk.StackProps;

/**
 * AWS CDK Stack for Shared Resources
 *
 * This stack creates common resources that are used by multiple other stacks:
 * - Lambda layers for shared dependencies
 * - Common utilities and configurations
 * - Shared IAM policies and roles
 *
 * This stack is deployed first to avoid circular dependencies between other stacks.
 */
export class SharedResourcesStack extends cdk.Stack {
  /** Common Lambda layer for shared dependencies */
  public readonly commonLayer: lambda.LayerVersion;

  constructor(scope: Construct, id: string, props?: SharedResourcesStackProps) {
    super(scope, id, props);

    // Parameter prefix for SSM parameters
    const paramPrefix = '/AgentCoreTemplate';

    // Create a common Lambda Layer for shared dependencies
    // This layer contains common Node.js packages used across multiple Lambda functions
    this.commonLayer = new lambda.LayerVersion(this, 'CommonLayer', {
      layerVersionName: 'AgentCoreTemplate-CommonLayer',
      code: lambda.Code.fromAsset(path.join(__dirname, '../../src/functions/layers/common')),
      compatibleRuntimes: [lambda.Runtime.NODEJS_20_X, lambda.Runtime.NODEJS_18_X],
      description: 'Common dependencies for Knowledge Base RAG Agent Lambda functions',
    });

    // Store the common layer ARN in SSM Parameter Store for other stacks to reference
    new ssm.StringParameter(this, 'CommonLayerArnParameter', {
      parameterName: `${paramPrefix}/CommonLayerArn`,
      stringValue: this.commonLayer.layerVersionArn,
      description: 'Common Lambda Layer ARN for shared dependencies',
    });

    // Store the parameter prefix for consistency across stacks
    new ssm.StringParameter(this, 'ParameterPrefixParameter', {
      parameterName: `${paramPrefix}/ParameterPrefix`,
      stringValue: paramPrefix,
      description: 'Common parameter prefix for all SSM parameters',
    });

    // CloudFormation outputs for easy reference
    new cdk.CfnOutput(this, 'CommonLayerArn', {
      value: this.commonLayer.layerVersionArn,
      description: 'Common Lambda Layer ARN',
      exportName: `${this.stackName}-CommonLayerArn`,
    });

    new cdk.CfnOutput(this, 'ParameterPrefix', {
      value: paramPrefix,
      description: 'Common parameter prefix',
      exportName: `${this.stackName}-ParameterPrefix`,
    });

    // Tag all resources for organization and cost tracking
    cdk.Tags.of(this).add('Project', 'AgentCoreTemplate');
    cdk.Tags.of(this).add('Component', 'SharedResources');
  }
}
