import {
  AgentCoreApplication,
  type AgentCoreApplicationProps,
  type AgentCoreProjectSpec,
} from '@aws/agentcore-cdk';
import { CfnOutput, type CfnResource, Stack, type StackProps } from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import { Construct } from 'constructs';
import { InfraConstruct } from './infra-construct';

export interface AgentCoreStackProps extends StackProps {
  /** Props for the AgentCore application, produced by transformAgentCoreJson from agentcore/agentcore.json. */
  application: AgentCoreApplicationProps;
}

/** The Runtime and the Gateway declared in agentcore/agentcore.json. */
const AGENT = 'receiptsagent';
const GATEWAY = 'ReceiptsGateway';

/**
 * CDK stack for the Receipts IDP agent, deployed by `agentcore deploy`.
 *
 * 1. InfraConstruct: DynamoDB, S3 inbox, tool and pipeline Lambdas, SQS, EventBridge,
 *    the AppConfig ladder and its controller, Cognito, the identity KMS key.
 * 2. AgentCoreApplication (from agentcore.json): the Runtime, the Gateway with its Lambda
 *    targets and Cedar policy engine, the evaluator and the online evaluation config. The
 *    Gateway's PLACEHOLDER_* Lambda ARNs are replaced first, and its JWT authorizer is pointed
 *    at this stack's Cognito pool and client.
 * 3. Runtime configuration: environment variables and IAM for what the agent calls.
 */
export class AgentCoreStack extends Stack {
  public readonly application: AgentCoreApplication;
  public readonly infra: InfraConstruct;

  constructor(scope: Construct, id: string, props: AgentCoreStackProps) {
    super(scope, id, props);

    // ─── Step 1: supplementary infrastructure ─────────────────────────────
    this.infra = new InfraConstruct(this, 'Infra', {
      destroyOnDelete: true,
      projectRoot: props.application.projectRoot,
    });

    // ─── Step 2: Runtime, Gateway, policy engine, evaluators (agentcore.json) ─
    this.application = new AgentCoreApplication(this, 'Application', {
      ...props.application,
      spec: this.patchSpec(props.application.spec),
    });

    // ─── Step 3: configure the Runtime ─────────────────────────────────────
    const runtime = this.application.runtime(AGENT);
    const gateway = this.application.gateway(GATEWAY);

    // The construct validates agentCoreGateways[].authorizerConfiguration as a URL, which a
    // token in the host name (the Region of an environment-agnostic `agentcore build` stack)
    // is not. agentcore.json keeps a placeholder URL; set the real values on the resource.
    const cfnGateway = gateway.resource.node.defaultChild as CfnResource;
    cfnGateway.addPropertyOverride(
      'AuthorizerConfiguration.CustomJWTAuthorizer.DiscoveryUrl',
      this.infra.cognitoDiscoveryUrl
    );
    cfnGateway.addPropertyOverride('AuthorizerConfiguration.CustomJWTAuthorizer.AllowedClients', [
      this.infra.userPoolClient.userPoolClientId,
    ]);

    // The Runtime reaches the Gateway as the agent itself, over Cognito client_credentials
    // (ADR-0004). The client secret is injected at deploy time (ADR-0014). The construct also
    // sets AGENTCORE_GATEWAY_RECEIPTSGATEWAY_URL; config.py reads either name.
    runtime.addEnvironmentVariable('AGENTCORE_GATEWAY_URL', gateway.gatewayUrl);
    runtime.addEnvironmentVariable('AGENTCORE_GATEWAY_TOKEN_ENDPOINT', this.infra.cognitoTokenEndpoint);
    runtime.addEnvironmentVariable('AGENTCORE_GATEWAY_CLIENT_ID', this.infra.userPoolClient.userPoolClientId);
    runtime.addEnvironmentVariable(
      'AGENTCORE_GATEWAY_CLIENT_SECRET',
      this.infra.userPoolClient.userPoolClientSecret.unsafeUnwrap()
    );
    runtime.addEnvironmentVariable('AGENTCORE_GATEWAY_OAUTH_SCOPES', 'agentcore/invoke');
    runtime.addEnvironmentVariable('IDENTITY_KEY_ID', this.infra.identityKey.keyId);
    runtime.addEnvironmentVariable('APPCONFIG_APPLICATION', this.infra.appConfigApplicationId);
    runtime.addEnvironmentVariable('APPCONFIG_ENVIRONMENT', this.infra.appConfigEnvironmentId);
    runtime.addEnvironmentVariable('APPCONFIG_PROFILE', this.infra.appConfigProfileId);
    runtime.addEnvironmentVariable('DEFER_QUEUE_URL', this.infra.deferQueue.queueUrl);
    runtime.addEnvironmentVariable('RUN_EVENT_BUS', this.infra.runBus.eventBusName);
    // Lets the live step-down test inject a simulated 503 through the payload.
    runtime.addEnvironmentVariable('ALLOW_FAULT_INJECTION', 'true');

    // The construct's default role already allows bedrock:InvokeModel on foundation models
    // and this account's inference profiles; these are the sample's own calls.
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'VerifyChatIdentity',
        actions: ['kms:VerifyMac'],
        resources: [this.infra.identityKey.keyArn],
      })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({ sid: 'TextractOcr', actions: ['textract:AnalyzeExpense'], resources: ['*'] })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ReadInbox',
        actions: ['s3:GetObject'],
        resources: [this.infra.inbox.arnForObjects('*')],
      })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ReadLadder',
        actions: ['appconfig:StartConfigurationSession', 'appconfig:GetLatestConfiguration'],
        resources: [
          `arn:${this.partition}:appconfig:${this.region}:${this.account}:application/${this.infra.appConfigApplicationId}/*`,
        ],
      })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'LadderMetrics',
        actions: ['cloudwatch:PutMetricData'],
        resources: ['*'],
        conditions: { StringEquals: { 'cloudwatch:namespace': 'ReceiptsAgent/Ladder' } },
      })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'RunLedger',
        actions: ['events:PutEvents'],
        resources: [this.infra.runBus.eventBusArn],
      })
    );
    runtime.addToPolicy(
      new iam.PolicyStatement({
        sid: 'DeferQueue',
        actions: ['sqs:SendMessage'],
        resources: [this.infra.deferQueue.queueArn],
      })
    );

    // ─── Step 4: front door and drain invoke the Runtime ───────────────────
    for (const fn of [this.infra.triggerFn, this.infra.drainFn]) {
      // The service authorizes the runtime AND its endpoint.
      fn.addToRolePolicy(
        new iam.PolicyStatement({
          actions: ['bedrock-agentcore:InvokeAgentRuntime'],
          resources: [runtime.runtimeArn, `${runtime.runtimeArn}/runtime-endpoint/*`],
        })
      );
    }
    this.infra.triggerFn.addEnvironment('AGENTCORE_RUNTIME_ARN', runtime.runtimeArn);
    this.infra.drainFn.addEnvironment('RUNTIME_ARN', runtime.runtimeArn);

    // ─── Outputs read by scripts and live tests (matched by prefix) ────────
    new CfnOutput(this, 'RuntimeArn', { description: 'Receipts Runtime ARN', value: runtime.runtimeArn });
    new CfnOutput(this, 'StackNameOutput', { description: 'CloudFormation stack name', value: this.stackName });
  }

  /** Replace the PLACEHOLDER_* Lambda ARNs with this stack's tool Lambdas, keyed by target name. */
  private patchSpec(spec: AgentCoreProjectSpec): AgentCoreProjectSpec {
    const patched = structuredClone(spec);
    for (const gateway of patched.agentCoreGateways ?? []) {
      for (const target of gateway.targets ?? []) {
        if (target.targetType === 'lambdaFunctionArn' && target.lambdaFunctionArn) {
          const realArn = this.infra.lambdaArnMap[target.name];
          if (!realArn) {
            throw new Error(`No Lambda for Gateway target "${target.name}"; add it to InfraConstruct`);
          }
          target.lambdaFunctionArn.lambdaArn = realArn;
        }
      }
    }
    return patched;
  }
}
