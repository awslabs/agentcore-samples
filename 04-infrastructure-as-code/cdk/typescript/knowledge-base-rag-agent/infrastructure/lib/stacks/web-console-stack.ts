import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import { encryptedLogGroup, importAccessLogsBucket } from '../utils/shared-resources';
import * as s3deploy from 'aws-cdk-lib/aws-s3-deployment';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as path from 'path';
import { CorsCloudFrontConfig } from '../constructs/cors-cloudfront-config';

export interface WebConsoleStackProps extends cdk.StackProps {
  userPoolId: string;
  userPoolClientId: string;
  identityPoolId: string;
  apiGatewayId: string;
}

export class WebConsoleStack extends cdk.Stack {
  public readonly distributionUrl: string;

  constructor(scope: Construct, id: string, props: WebConsoleStackProps) {
    super(scope, id, props);

    const { userPoolId, userPoolClientId, identityPoolId, apiGatewayId } = props;

    // Parameter prefix for SSM parameters
    const paramPrefix = '/AgentCoreTemplate';

    // Import KMS key from storage stack for consistent encryption
    const encryptionKeyArn = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/EncryptionKeyArn`
    );
    const encryptionKey = kms.Key.fromKeyArn(this, 'ImportedEncryptionKey', encryptionKeyArn);

    // S3 bucket for static website hosting with SSE-KMS encryption
    const websiteBucket = new s3.Bucket(this, 'WebsiteBucket', {
      encryption: s3.BucketEncryption.KMS,
      encryptionKey: encryptionKey,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      // The site is rebuilt from source on every deploy; empty the bucket on
      // destroy, which otherwise fails on a non-empty bucket
      autoDeleteObjects: true,
      enforceSSL: true, // Require SSL/TLS for all requests
      serverAccessLogsBucket: importAccessLogsBucket(this),
      serverAccessLogsPrefix: 'website-bucket/',
    });

    // Origin Access Control for CloudFront
    const originAccessControl = new cloudfront.S3OriginAccessControl(this, 'OAC', {
      description: 'OAC for Bedrock Agent web console',
    });

    // S3 Origin for static content using modern S3BucketOrigin
    const webBucketOrigin = origins.S3BucketOrigin.withOriginAccessControl(websiteBucket, {
      originAccessControl: originAccessControl,
    });

    // Import API Gateway by ID to avoid hard dependency
    const apiGateway = apigateway.RestApi.fromRestApiId(this, 'ImportedApi', apiGatewayId);

    // Use the CORS CloudFront construct
    const corsCloudFront = new CorsCloudFrontConfig(this, 'CorsCloudFront', {
      apiGateway: apiGateway,
      bedrockApiGateway: apiGateway,
      webBucketOrigin: webBucketOrigin,
      apiStageName: 'v1',
      // The site loads only its own scripts and talks only to its own /api
      // path and Cognito. MUI injects style elements, hence 'unsafe-inline'
      // for styles only.
      contentSecurityPolicy: [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
        `connect-src 'self' https://cognito-idp.${this.region}.amazonaws.com https://cognito-identity.${this.region}.amazonaws.com`,
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
      ].join('; '),
    });

    const distribution = corsCloudFront.distribution;

    // CloudFront access logs (standard logging v2) to an encrypted log group.
    // CloudFront log deliveries can be created only in us-east-1, so a stack
    // in another Region skips them and says so at synth.
    if (this.region === 'us-east-1') {
      const accessLogGroup = new logs.LogGroup(this, 'CloudFrontAccessLogGroup', {
        logGroupName: '/aws/vendedlogs/cloudfront/knowledge-base-rag-agent',
        encryptionKey,
        retention: logs.RetentionDays.ONE_WEEK,
        removalPolicy: cdk.RemovalPolicy.DESTROY,
      });
      const logSource = new logs.CfnDeliverySource(this, 'CloudFrontLogSource', {
        name: 'knowledge-base-rag-agent-cloudfront',
        logType: 'ACCESS_LOGS',
        resourceArn: `arn:${this.partition}:cloudfront::${this.account}:distribution/${distribution.distributionId}`,
      });
      const logDestination = new logs.CfnDeliveryDestination(this, 'CloudFrontLogDestination', {
        name: 'knowledge-base-rag-agent-cloudfront-logs',
        destinationResourceArn: accessLogGroup.logGroupArn,
      });
      const logDelivery = new logs.CfnDelivery(this, 'CloudFrontLogDelivery', {
        deliverySourceName: logSource.name,
        deliveryDestinationArn: logDestination.attrArn,
      });
      logDelivery.addDependency(logSource);
    } else {
      cdk.Annotations.of(this).addWarning(
        'CloudFront access logging is configured only when deploying to us-east-1.'
      );
    }

    // Create configuration file for the web app
    const webConfig = {
      apiUrl: `/api`, // Use CloudFront path instead of direct API Gateway URL
      userPoolId,
      userPoolClientId,
      identityPoolId,
      region: this.region,
      // Environment variables for Next.js
      NEXT_PUBLIC_API_ENDPOINT: `/api`,
      NEXT_PUBLIC_BEDROCK_AGENT_API_URL: `/api`,
      NEXT_PUBLIC_COGNITO_REGION: this.region,
      NEXT_PUBLIC_COGNITO_USER_POOL_ID: userPoolId,
      NEXT_PUBLIC_COGNITO_USER_POOL_WEB_CLIENT_ID: userPoolClientId,
      NEXT_PUBLIC_COGNITO_IDENTITY_POOL_ID: identityPoolId,
      NEXT_PUBLIC_ENVIRONMENT: 'production',
      NEXT_PUBLIC_REGION: this.region,
    };

    // Deploy the site and its config.json in one deployment. Pruning removes
    // anything not in the sources, so a separate config deployment would lose
    // config.json (and sign-in) every time the site was redeployed.
    // S3 sets each file's content type from its extension.
    const websiteDeployment = new s3deploy.BucketDeployment(this, 'WebsiteDeployment', {
      sources: [
        s3deploy.Source.asset(path.join(__dirname, '../../../web-console/build')),
        s3deploy.Source.jsonData('config.json', webConfig),
      ],
      destinationBucket: websiteBucket,
      memoryLimit: 512,
      logGroup: encryptedLogGroup(this, 'WebsiteDeploymentLogGroup', encryptionKey),
      ephemeralStorageSize: cdk.Size.mebibytes(1024),
    });

    // The BucketDeployment handler writes the site to the KMS-encrypted
    // bucket; allow the key only through S3
    websiteDeployment.handlerRole.addToPrincipalPolicy(
      new iam.PolicyStatement({
        actions: [
          'kms:Encrypt',
          'kms:Decrypt',
          'kms:ReEncrypt*',
          'kms:GenerateDataKey*',
          'kms:DescribeKey',
        ],
        resources: [encryptionKeyArn],
        conditions: { StringEquals: { 'kms:ViaService': `s3.${this.region}.amazonaws.com` } },
      })
    );

    this.distributionUrl = `https://${distribution.distributionDomainName}`;

    // Outputs
    new cdk.CfnOutput(this, 'WebsiteUrl', {
      value: this.distributionUrl,
      description: 'CloudFront distribution URL for web console',
    });

    new cdk.CfnOutput(this, 'DistributionId', {
      value: distribution.distributionId,
      description: 'CloudFront distribution ID for cache invalidation',
    });

    new cdk.CfnOutput(this, 'WebsiteBucketName', {
      value: websiteBucket.bucketName,
      description: 'S3 bucket for web console static files',
    });
  }
}
