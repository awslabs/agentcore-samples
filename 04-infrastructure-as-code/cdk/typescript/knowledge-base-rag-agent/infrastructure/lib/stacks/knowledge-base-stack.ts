import * as cdk from 'aws-cdk-lib';
import * as bedrock from 'aws-cdk-lib/aws-bedrock';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import { Construct } from 'constructs';
import { importAccessLogsBucket } from '../utils/shared-resources';

/**
 * Properties for the Knowledge Base Stack
 */
export interface KnowledgeBaseStackProps extends cdk.StackProps {
  /** The name of the IAM role that Bedrock uses to read the document bucket */
  bedrockRoleName: string;
  /** The name of the Bedrock Knowledge Base */
  knowledgeBaseName?: string;
}

/**
 * AWS CDK Stack for a managed Amazon Bedrock Knowledge Base
 *
 * A managed knowledge base has no vector store to provision: Amazon Bedrock
 * runs the embedding model, the vector index and the search for you. This stack
 * creates:
 * - An S3 bucket for the documents the agent searches
 * - A managed knowledge base whose vector store is encrypted with the
 *   template's customer managed KMS key
 * - An S3 data source that connects the bucket to the knowledge base
 * - A service role that lets Bedrock read the bucket, and nothing else
 *
 * See https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-create.html
 */
export class KnowledgeBaseStack extends cdk.Stack {
  /** The IAM role that Bedrock assumes to read the document bucket */
  public readonly bedrockRole: iam.Role;
  /** The S3 bucket for knowledge base documents */
  public readonly knowledgeBaseBucket: s3.Bucket;
  /** The Bedrock Knowledge Base ID */
  public readonly knowledgeBaseId: string;
  /** The Bedrock Knowledge Base ARN */
  public readonly knowledgeBaseArn: string;
  /** The Bedrock Data Source ID */
  public readonly dataSourceId: string;

  constructor(scope: Construct, id: string, props: KnowledgeBaseStackProps) {
    super(scope, id, props);

    const paramPrefix = '/AgentCoreTemplate';

    // Customer managed key from the storage stack. It encrypts the document
    // bucket and the managed vector store.
    const encryptionKey = kms.Key.fromKeyArn(
      this,
      'ImportedEncryptionKey',
      ssm.StringParameter.valueForStringParameter(this, `${paramPrefix}/EncryptionKeyArn`)
    );

    // Service role for the knowledge base. The trust policy only lets Bedrock
    // assume it on behalf of knowledge bases in this account and Region.
    this.bedrockRole = new iam.Role(this, 'BedrockKnowledgeBaseRole', {
      roleName: props.bedrockRoleName,
      assumedBy: new iam.ServicePrincipal('bedrock.amazonaws.com', {
        conditions: {
          StringEquals: { 'aws:SourceAccount': this.account },
          ArnLike: {
            'aws:SourceArn': `arn:${this.partition}:bedrock:${this.region}:${this.account}:knowledge-base/*`,
          },
        },
      }),
      description: 'Lets Amazon Bedrock read the knowledge base document bucket',
    });

    // Document bucket, encrypted with the customer managed key
    this.knowledgeBaseBucket = new s3.Bucket(this, 'KnowledgeBaseBucket', {
      encryption: s3.BucketEncryption.KMS,
      encryptionKey,
      bucketKeyEnabled: true,
      serverAccessLogsBucket: importAccessLogsBucket(this),
      serverAccessLogsPrefix: 'knowledge-base-bucket/',
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      removalPolicy: cdk.RemovalPolicy.DESTROY, // For dev/demo - use RETAIN for production
      autoDeleteObjects: true, // For dev/demo - remove for production
      enforceSSL: true,
    });

    // Bedrock reads the documents (and decrypts them) through this role only
    this.knowledgeBaseBucket.grantRead(this.bedrockRole);

    // Managed knowledge base: Bedrock manages the embedding model and the
    // vector store, encrypted with our key. The identity that creates the
    // knowledge base (the CloudFormation execution role) needs kms:CreateGrant
    // through Bedrock; the key policy delegates that to IAM.
    const knowledgeBaseName = props.knowledgeBaseName || 'AgentCoreKnowledgeBase';
    const knowledgeBase = new bedrock.CfnKnowledgeBase(this, 'KnowledgeBase', {
      name: knowledgeBaseName,
      description: 'Managed knowledge base for the AgentCore RAG agent',
      roleArn: this.bedrockRole.roleArn,
      knowledgeBaseConfiguration: {
        type: 'MANAGED',
        managedKnowledgeBaseConfiguration: {
          embeddingModelType: 'MANAGED',
          serverSideEncryptionConfiguration: {
            kmsKeyArn: encryptionKey.keyArn,
          },
        },
      },
    });
    // The role's S3 and KMS permissions must exist before Bedrock validates them
    knowledgeBase.node.addDependency(this.bedrockRole);

    this.knowledgeBaseId = knowledgeBase.attrKnowledgeBaseId;
    this.knowledgeBaseArn = knowledgeBase.attrKnowledgeBaseArn;

    // S3 data source using the managed knowledge base connector
    const dataSource = new bedrock.CfnDataSource(this, 'KnowledgeBaseDataSource', {
      knowledgeBaseId: this.knowledgeBaseId,
      name: 'S3DataSource',
      description: 'S3 data source for knowledge base documents',
      dataSourceConfiguration: {
        type: 'MANAGED_KNOWLEDGE_BASE_CONNECTOR',
        managedKnowledgeBaseConnectorConfiguration: {
          connectorParameters: {
            type: 'S3',
            version: '1',
            connectionConfiguration: {
              bucketName: this.knowledgeBaseBucket.bucketName,
              bucketOwnerAccountId: this.account,
            },
          },
        },
      },
    });

    this.dataSourceId = dataSource.attrDataSourceId;

    // ========================================================================
    // SSM PARAMETERS
    // ========================================================================

    new ssm.StringParameter(this, 'KnowledgeBaseBucketParameter', {
      parameterName: `${paramPrefix}/KnowledgeBaseBucket`,
      stringValue: this.knowledgeBaseBucket.bucketName,
      description: 'S3 bucket for knowledge base documents',
    });

    new ssm.StringParameter(this, 'KnowledgeBaseIdParameter', {
      parameterName: `${paramPrefix}/KnowledgeBaseId`,
      stringValue: this.knowledgeBaseId,
      description: 'Bedrock Knowledge Base ID',
    });

    new ssm.StringParameter(this, 'KnowledgeBaseArnParameter', {
      parameterName: `${paramPrefix}/KnowledgeBaseArn`,
      stringValue: this.knowledgeBaseArn,
      description: 'Bedrock Knowledge Base ARN',
    });

    new ssm.StringParameter(this, 'DataSourceIdParameter', {
      parameterName: `${paramPrefix}/DataSourceId`,
      stringValue: this.dataSourceId,
      description: 'Bedrock Knowledge Base Data Source ID',
    });

    // ========================================================================
    // OUTPUTS (used by scripts/upload-documents.sh)
    // ========================================================================

    new cdk.CfnOutput(this, 'KnowledgeBaseBucketName', {
      value: this.knowledgeBaseBucket.bucketName,
      description: 'S3 bucket for knowledge base documents',
      exportName: `${this.stackName}-KnowledgeBaseBucketName`,
    });

    new cdk.CfnOutput(this, 'KnowledgeBaseId', {
      value: this.knowledgeBaseId,
      description: 'Bedrock Knowledge Base ID',
      exportName: `${this.stackName}-KnowledgeBaseId`,
    });

    new cdk.CfnOutput(this, 'DataSourceId', {
      value: this.dataSourceId,
      description: 'Bedrock Knowledge Base Data Source ID',
      exportName: `${this.stackName}-DataSourceId`,
    });

    new cdk.CfnOutput(this, 'BedrockRoleArn', {
      value: this.bedrockRole.roleArn,
      description: 'IAM role ARN that Bedrock uses to read the document bucket',
      exportName: `${this.stackName}-BedrockRoleArn`,
    });

    cdk.Tags.of(this).add('Project', 'AgentCore');
  }
}
