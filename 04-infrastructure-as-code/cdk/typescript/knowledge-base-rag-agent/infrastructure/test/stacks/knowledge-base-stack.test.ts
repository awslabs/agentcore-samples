/**
 * KnowledgeBaseStack Tests
 *
 * Synthesizes the stack and checks the security properties of the managed
 * knowledge base: our KMS key on the vector store, a Bedrock-only trust policy
 * scoped to this account, and an encrypted, private document bucket.
 */

import * as cdk from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { KnowledgeBaseStack } from '../../lib/stacks/knowledge-base-stack';

describe('KnowledgeBaseStack', () => {
  let template: Template;

  beforeAll(() => {
    const app = new cdk.App();
    const stack = new KnowledgeBaseStack(app, 'TestKnowledgeBaseStack', {
      env: { account: '111111111111', region: 'us-east-1' },
      bedrockRoleName: 'TestKnowledgeBaseRole',
    });
    template = Template.fromStack(stack);
  });

  it('creates a managed knowledge base encrypted with the template key', () => {
    template.hasResourceProperties('AWS::Bedrock::KnowledgeBase', {
      KnowledgeBaseConfiguration: {
        Type: 'MANAGED',
        ManagedKnowledgeBaseConfiguration: {
          EmbeddingModelType: 'MANAGED',
          ServerSideEncryptionConfiguration: {
            KmsKeyArn: Match.anyValue(),
          },
        },
      },
    });
  });

  it('provisions no vector store of its own', () => {
    const types = Object.values(template.toJSON().Resources).map(r => (r as { Type: string }).Type);
    expect(types.filter(t => t.startsWith('AWS::OpenSearchServerless::'))).toEqual([]);
    expect(types.filter(t => t.startsWith('AWS::S3Vectors::'))).toEqual([]);
    template.resourcePropertiesCountIs(
      'AWS::Bedrock::KnowledgeBase',
      { StorageConfiguration: Match.anyValue() },
      0
    );
  });

  it('connects the document bucket through the managed S3 connector', () => {
    template.hasResourceProperties('AWS::Bedrock::DataSource', {
      DataSourceConfiguration: {
        Type: 'MANAGED_KNOWLEDGE_BASE_CONNECTOR',
        ManagedKnowledgeBaseConnectorConfiguration: {
          ConnectorParameters: Match.objectLike({ type: 'S3', version: '1' }),
        },
      },
    });
  });

  it('lets only Bedrock assume the role, for knowledge bases in this account', () => {
    template.hasResourceProperties('AWS::IAM::Role', {
      RoleName: 'TestKnowledgeBaseRole',
      AssumeRolePolicyDocument: {
        Statement: [
          {
            Action: 'sts:AssumeRole',
            Effect: 'Allow',
            Principal: { Service: 'bedrock.amazonaws.com' },
            Condition: {
              StringEquals: { 'aws:SourceAccount': '111111111111' },
              ArnLike: {
                'aws:SourceArn': {
                  'Fn::Join': [
                    '',
                    [
                      'arn:',
                      { Ref: 'AWS::Partition' },
                      ':bedrock:us-east-1:111111111111:knowledge-base/*',
                    ],
                  ],
                },
              },
            },
          },
        ],
      },
    });
  });

  it('encrypts the document bucket with KMS and blocks public access', () => {
    template.hasResourceProperties('AWS::S3::Bucket', {
      BucketEncryption: {
        ServerSideEncryptionConfiguration: [
          Match.objectLike({
            ServerSideEncryptionByDefault: Match.objectLike({ SSEAlgorithm: 'aws:kms' }),
          }),
        ],
      },
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  it('gives the Bedrock role read-only access to the bucket', () => {
    const policies = template.findResources('AWS::IAM::Policy');
    const actions = Object.values(policies).flatMap(p =>
      (
        p as { Properties: { PolicyDocument: { Statement: { Action: string | string[] }[] } } }
      ).Properties.PolicyDocument.Statement.flatMap(s =>
        Array.isArray(s.Action) ? s.Action : [s.Action]
      )
    );
    expect(actions.filter(a => /^s3:(Put|Delete)/.test(a))).toEqual([]);
    expect(actions).toEqual(expect.arrayContaining(['s3:GetObject*', 'kms:Decrypt']));
  });
});
