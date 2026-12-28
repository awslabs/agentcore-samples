/**
 * AgentCoreRuntimeStack Tests
 *
 * Checks the runtime role's grants: knowledge base search is limited to the
 * template's own knowledge base, and nothing reaches OpenSearch Serverless.
 */

import * as cdk from 'aws-cdk-lib';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import { Template } from 'aws-cdk-lib/assertions';
import { AgentCoreRuntimeStack } from '../../lib/stacks/agentcore-runtime-stack';

type Statement = { Action: string | string[]; Resource: unknown };

describe('AgentCoreRuntimeStack', () => {
  let statements: Statement[];
  let template: Template;

  beforeAll(() => {
    // Skip asset bundling: these tests check the template, not the zip
    const app = new cdk.App({ context: { 'aws:cdk:bundling-stacks': [] } });
    const env = { account: '111111111111', region: 'us-east-1' };
    const auth = new cdk.Stack(app, 'TestAuthStack', { env });
    const userPool = new cognito.UserPool(auth, 'Pool');
    const userPoolClient = userPool.addClient('Client');
    const stack = new AgentCoreRuntimeStack(app, 'TestRuntimeStack', {
      env,
      userPool,
      userPoolClient,
    });
    template = Template.fromStack(stack);
    statements = Object.values(template.findResources('AWS::IAM::Policy')).flatMap(
      p =>
        (p as { Properties: { PolicyDocument: { Statement: Statement[] } } }).Properties
          .PolicyDocument.Statement
    );
  });

  const actionsOf = (s: Statement) => (Array.isArray(s.Action) ? s.Action : [s.Action]);

  it('grants no OpenSearch Serverless access', () => {
    expect(statements.flatMap(actionsOf).filter(a => a.startsWith('aoss:'))).toEqual([]);
  });

  it('scopes Retrieve to the knowledge base ARN from SSM, not a wildcard', () => {
    const retrieve = statements.filter(s => actionsOf(s).includes('bedrock:Retrieve'));
    expect(retrieve).toHaveLength(1);
    expect(actionsOf(retrieve[0])).toEqual(['bedrock:Retrieve']);
    const resource = JSON.stringify(retrieve[0].Resource);
    expect(resource).not.toContain('knowledge-base/*');
    expect(resource).toContain('KnowledgeBaseArn');
  });

  it('can decrypt the knowledge base key, only through Bedrock', () => {
    const decrypt = statements.filter(
      s =>
        actionsOf(s).includes('kms:Decrypt') &&
        JSON.stringify(s.Resource).includes('EncryptionKeyArn') &&
        (s as unknown as { Condition?: { StringEquals?: Record<string, string> } }).Condition
          ?.StringEquals?.['kms:ViaService'] === 'bedrock.us-east-1.amazonaws.com'
    );
    expect(decrypt).toHaveLength(1);
    expect(actionsOf(decrypt[0])).toEqual(['kms:Decrypt']);
    expect((decrypt[0] as unknown as { Condition: unknown }).Condition).toEqual({
      StringEquals: { 'kms:ViaService': 'bedrock.us-east-1.amazonaws.com' },
    });
  });

  it('deploys the agent as direct code on Python 3.13, not a container', () => {
    template.hasResourceProperties('AWS::BedrockAgentCore::Runtime', {
      AgentRuntimeArtifact: {
        CodeConfiguration: {
          Runtime: 'PYTHON_3_13',
          EntryPoint: ['opentelemetry-instrument', 'main.py'],
        },
      },
    });
    const runtimes = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'));
    for (const r of runtimes) {
      const artifact = (r as { Properties: { AgentRuntimeArtifact: Record<string, unknown> } })
        .Properties.AgentRuntimeArtifact;
      expect(artifact).not.toHaveProperty('ContainerConfiguration');
    }
  });

  it('turns on X-Ray tracing and delivers usage logs, not application logs', () => {
    template.hasResourceProperties('AWS::Logs::LogGroup', {
      LogGroupName: '/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent',
      RetentionInDays: 7,
    });
    const sources = Object.values(template.findResources('AWS::Logs::DeliverySource')).map(
      r => (r as { Properties: { LogType: string } }).Properties.LogType
    );
    expect(sources).toEqual(expect.arrayContaining(['USAGE_LOGS', 'TRACES']));
    // Application logs record each prompt
    expect(sources).not.toContain('APPLICATION_LOGS');
    const destinations = Object.values(
      template.findResources('AWS::Logs::DeliveryDestination')
    ).map(
      r =>
        (r as { Properties: { DeliveryDestinationType?: string } }).Properties
          .DeliveryDestinationType
    );
    expect(destinations).toContain('XRAY');
  });

  it('passes no OpenSearch settings to the agent', () => {
    const runtimes = template.findResources('AWS::BedrockAgentCore::Runtime');
    const env = JSON.stringify(
      Object.values(runtimes).map(
        r =>
          (r as { Properties: { EnvironmentVariables?: unknown } }).Properties.EnvironmentVariables
      )
    );
    expect(env).not.toMatch(/OPENSEARCH/);
    expect(env).toContain('KNOWLEDGE_BASE_ID');
  });
});
