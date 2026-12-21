import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import { NagSuppressions } from 'cdk-nag';

export class StorageStack extends cdk.Stack {
  public readonly dataBucket: s3.Bucket;
  public readonly accessLogsBucket: s3.Bucket;
  public readonly encryptionKey: kms.Key;

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    // Parameter prefix for SSM parameters
    const paramPrefix = '/AgentCoreTemplate';

    // Create KMS key for S3 encryption
    this.encryptionKey = new kms.Key(this, 'EncryptionKey', {
      enableKeyRotation: true,
      description: 'KMS key for Knowledge Base RAG Agent S3 buckets',
      alias: 'alias/knowledge-base-rag-agent-s3',
      policy: new iam.PolicyDocument({
        statements: [
          // Allow root account full access (required for key management)
          new iam.PolicyStatement({
            sid: 'Enable IAM User Permissions',
            effect: iam.Effect.ALLOW,
            principals: [new iam.AccountRootPrincipal()],
            actions: ['kms:*'],
            resources: ['*'],
          }),
          // Allow S3 service to use the key for server-side encryption
          new iam.PolicyStatement({
            sid: 'Allow S3 Service',
            effect: iam.Effect.ALLOW,
            principals: [new iam.ServicePrincipal('s3.amazonaws.com')],
            actions: [
              'kms:Decrypt',
              'kms:DescribeKey',
              'kms:Encrypt',
              'kms:GenerateDataKey',
              'kms:ReEncrypt*',
            ],
            resources: ['*'],
            conditions: { StringEquals: { 'aws:SourceAccount': this.account } },
          }),
          // Allow CloudFront OAC to decrypt objects for distribution
          new iam.PolicyStatement({
            sid: 'Allow CloudFront OAC',
            effect: iam.Effect.ALLOW,
            principals: [new iam.ServicePrincipal('cloudfront.amazonaws.com')],
            actions: ['kms:Decrypt', 'kms:DescribeKey'],
            resources: ['*'],
            conditions: {
              StringEquals: {
                'kms:ViaService': [`s3.${this.region}.amazonaws.com`],
                'aws:SourceAccount': this.account,
              },
            },
          }),
          // Allow CloudWatch Logs to encrypt this account's log groups
          new iam.PolicyStatement({
            sid: 'Allow CloudWatch Logs',
            effect: iam.Effect.ALLOW,
            principals: [new iam.ServicePrincipal(`logs.${this.region}.amazonaws.com`)],
            actions: [
              'kms:Encrypt*',
              'kms:Decrypt*',
              'kms:ReEncrypt*',
              'kms:GenerateDataKey*',
              'kms:Describe*',
            ],
            resources: ['*'],
            conditions: {
              ArnLike: {
                'kms:EncryptionContext:aws:logs:arn': `arn:aws:logs:${this.region}:${this.account}:log-group:*`,
              },
            },
          }),
          // Allow CloudWatch alarms to publish to the encrypted SNS topic
          new iam.PolicyStatement({
            sid: 'Allow CloudWatch alarms',
            effect: iam.Effect.ALLOW,
            principals: [new iam.ServicePrincipal('cloudwatch.amazonaws.com')],
            actions: ['kms:Decrypt', 'kms:GenerateDataKey*'],
            resources: ['*'],
            conditions: { StringEquals: { 'aws:SourceAccount': this.account } },
          }),
        ],
      }),
    });

    // Bucket for S3 server access logs from every bucket in the template.
    // S3 can only deliver access logs to a bucket with SSE-S3 encryption.
    this.accessLogsBucket = new s3.Bucket(this, 'AccessLogsBucket', {
      encryption: s3.BucketEncryption.S3_MANAGED,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      objectOwnership: s3.ObjectOwnership.BUCKET_OWNER_ENFORCED,
      enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY, // For dev/demo - use RETAIN for production
      autoDeleteObjects: true, // For dev/demo - remove for production
      lifecycleRules: [{ id: 'expire-access-logs', expiration: cdk.Duration.days(90) }],
    });
    // Buckets in other stacks import this one, so CDK can't add the delivery
    // grant for them: allow S3 log delivery from this account's buckets.
    this.accessLogsBucket.addToResourcePolicy(
      new iam.PolicyStatement({
        sid: 'S3ServerAccessLogsPolicy',
        effect: iam.Effect.ALLOW,
        principals: [new iam.ServicePrincipal('logging.s3.amazonaws.com')],
        actions: ['s3:PutObject'],
        resources: [this.accessLogsBucket.arnForObjects('*')],
        conditions: { StringEquals: { 'aws:SourceAccount': this.account } },
      })
    );

    NagSuppressions.addResourceSuppressions(this.accessLogsBucket, [
      {
        id: 'AwsSolutions-S1',
        reason: 'This is the access logs bucket; it does not log to itself',
      },
    ]);

    // Create S3 bucket for data storage
    this.dataBucket = new s3.Bucket(this, 'DataBucket', {
      bucketName: cdk.PhysicalName.GENERATE_IF_NEEDED, // Let CloudFormation generate a unique name
      encryption: s3.BucketEncryption.KMS,
      encryptionKey: this.encryptionKey,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
      versioned: true,
      enforceSSL: true, // Require SSL/TLS for all requests
      serverAccessLogsBucket: this.accessLogsBucket,
      serverAccessLogsPrefix: 'data-bucket/',
      lifecycleRules: [
        {
          id: 'archive-after-90-days',
          transitions: [
            {
              storageClass: s3.StorageClass.INFREQUENT_ACCESS,
              transitionAfter: cdk.Duration.days(30),
            },
            {
              storageClass: s3.StorageClass.GLACIER,
              transitionAfter: cdk.Duration.days(90),
            },
          ],
        },
      ],
    });

    // Store KMS key ARN in SSM Parameter Store for other stacks to use
    new ssm.StringParameter(this, 'EncryptionKeyArnParameter', {
      parameterName: `${paramPrefix}/EncryptionKeyArn`,
      description: 'KMS key ARN for S3 encryption',
      stringValue: this.encryptionKey.keyArn,
    });

    new ssm.StringParameter(this, 'AccessLogsBucketNameParameter', {
      parameterName: `${paramPrefix}/AccessLogsBucketName`,
      description: 'Bucket for S3 server access logs',
      stringValue: this.accessLogsBucket.bucketName,
    });

    // Store bucket names in SSM Parameter Store
    new ssm.StringParameter(this, 'DataBucketNameParameter', {
      parameterName: `${paramPrefix}/DataBucketName`,
      description: 'Data bucket name',
      stringValue: this.dataBucket.bucketName,
    });

    // Outputs
    new cdk.CfnOutput(this, 'DataBucketName', {
      value: this.dataBucket.bucketName,
      description: 'Data bucket name',
      exportName: `${this.stackName}-DataBucketName`,
    });
  }
}
