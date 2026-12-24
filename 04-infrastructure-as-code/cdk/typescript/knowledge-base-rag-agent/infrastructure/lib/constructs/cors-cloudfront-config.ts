import * as cdk from 'aws-cdk-lib';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import { Construct } from 'constructs';

export interface CorsCloudFrontConfigProps {
  apiGateway: apigateway.IRestApi;
  bedrockApiGateway?: apigateway.IRestApi;
  allowedOrigins?: string[];
  webBucketOrigin: cloudfront.IOrigin;
  apiStageName?: string;
  /** Content-Security-Policy header for every response */
  contentSecurityPolicy: string;
}

export class CorsCloudFrontConfig extends Construct {
  public readonly distribution: cloudfront.Distribution;

  constructor(scope: Construct, id: string, props: CorsCloudFrontConfigProps) {
    super(scope, id);

    // Configuration for CloudFront and CORS

    // The site and its API share one CloudFront origin, so browsers need no
    // CORS for it. Allow other origins (a local dev server, say) only when
    // passed in; never by default.
    const allowedOrigins = [...new Set(props.allowedOrigins ?? [])];

    const corsHeadersPolicy = new cloudfront.ResponseHeadersPolicy(this, 'CorsHeadersPolicy', {
      ...(allowedOrigins.length > 0
        ? {
            corsBehavior: {
              accessControlAllowOrigins: allowedOrigins,
              accessControlAllowMethods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
              accessControlAllowHeaders: [
                'Content-Type',
                'Authorization',
                'X-AgentCore-Token',
                'Accept',
                'Origin',
              ],
              accessControlAllowCredentials: false,
              accessControlMaxAge: cdk.Duration.seconds(600),
              originOverride: true,
            },
          }
        : {}),
      securityHeadersBehavior: {
        strictTransportSecurity: {
          accessControlMaxAge: cdk.Duration.days(365),
          includeSubdomains: true,
          override: true,
        },
        contentTypeOptions: { override: true },
        frameOptions: { frameOption: cloudfront.HeadersFrameOption.DENY, override: true },
        referrerPolicy: {
          referrerPolicy: cloudfront.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
          override: true,
        },
        contentSecurityPolicy: {
          contentSecurityPolicy: props.contentSecurityPolicy,
          override: true,
        },
      },
    });

    // Create API Gateway origin using HttpOrigin
    const apiDomain = `${props.apiGateway.restApiId}.execute-api.${cdk.Stack.of(this).region}.amazonaws.com`;
    const apiGatewayOrigin = new origins.HttpOrigin(apiDomain, {
      originPath: `/${props.apiStageName || 'v1'}`,
    });

    // Initialize empty behaviors object
    const additionalBehaviors: Record<string, cloudfront.BehaviorOptions> = {};

    // Add Bedrock API behavior if provided
    if (props.bedrockApiGateway) {
      const bedrockApiDomain = `${props.bedrockApiGateway.restApiId}.execute-api.${cdk.Stack.of(this).region}.amazonaws.com`;
      const bedrockApiGatewayOrigin = new origins.HttpOrigin(bedrockApiDomain, {
        originPath: `/${props.apiStageName || 'v1'}`,
      });

      // Add specific paths for chat session API first (more specific patterns)
      additionalBehaviors['/api/session'] = {
        origin: bedrockApiGatewayOrigin,
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
        allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
        cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
        cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
        originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        responseHeadersPolicy: corsHeadersPolicy,
      };

      additionalBehaviors['/api/chat'] = {
        origin: bedrockApiGatewayOrigin,
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
        allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
        cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
        cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
        originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        responseHeadersPolicy: corsHeadersPolicy,
      };

      additionalBehaviors['/api/bedrock-agent/*'] = {
        origin: bedrockApiGatewayOrigin,
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
        allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
        cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
        cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
        originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        responseHeadersPolicy: corsHeadersPolicy,
      };
    }

    // Add root API behavior for exact /api path
    additionalBehaviors['/api'] = {
      origin: apiGatewayOrigin,
      viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
      allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
      cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
      cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
      originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
      responseHeadersPolicy: corsHeadersPolicy,
    };

    // Add general API behavior last (less specific pattern)
    additionalBehaviors['/api/*'] = {
      origin: apiGatewayOrigin,
      viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.HTTPS_ONLY,
      allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
      cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
      cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
      originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
      responseHeadersPolicy: corsHeadersPolicy,
    };

    // The static export puts each page at <path>/index.html. Map page paths
    // to those files at the edge, instead of distribution-wide error
    // responses, which also turned API errors (403, 500) into 200 OK pages.
    const pageRouting = new cloudfront.Function(this, 'PageRoutingFunction', {
      comment: 'Serve <path>/index.html for page paths of the static site',
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      code: cloudfront.FunctionCode.fromInline(`
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri.endsWith('/')) {
    request.uri = uri + 'index.html';
  } else if (uri.split('/').pop().indexOf('.') === -1) {
    request.uri = uri + '/index.html';
  }
  return request;
}`),
    });

    // Create the CloudFront distribution with S3 origin as default and API Gateway for API paths
    this.distribution = new cloudfront.Distribution(this, 'Distribution', {
      defaultBehavior: {
        origin: props.webBucketOrigin,
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        allowedMethods: cloudfront.AllowedMethods.ALLOW_GET_HEAD_OPTIONS,
        cachedMethods: cloudfront.CachedMethods.CACHE_GET_HEAD_OPTIONS,
        compress: true,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
        responseHeadersPolicy: corsHeadersPolicy,
        functionAssociations: [
          { function: pageRouting, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST },
        ],
      },
      additionalBehaviors: additionalBehaviors,
      defaultRootObject: 'index.html',
    });
  }
}
