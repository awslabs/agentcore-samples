import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as agentcore from 'aws-cdk-lib/aws-bedrockagentcore';
import * as bedrock from 'aws-cdk-lib/aws-bedrock';
import { createHash } from 'crypto';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as cr from 'aws-cdk-lib/custom-resources';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import * as path from 'path';
import { pythonArm64Bundling } from '../utils/python-arm64-bundling';
import { encryptedLogGroup } from '../utils/shared-resources';

/**
 * Strands span setting that redacts every message attribute: the latest
 * GenAI conventions, with an empty list of attributes left unredacted.
 * infrastructure/agent/tests/test_telemetry.py checks Strands honors it.
 */
export const TRACE_REDACTION_OPT_IN = 'gen_ai_latest_experimental,gen_ai_unredacted_attributes=';

/**
 * The agent's model when AGENTCORE_MODEL_ID isn't set: the US cross-Region
 * inference profile for Claude Sonnet 5.5. scripts/preflight.sh has the same
 * value, to check the model before deploying (a test checks they match).
 */
export const DEFAULT_MODEL_ID = 'us.anthropic.claude-sonnet-5-5';

/**
 * Prefixes of cross-Region inference profile IDs. A model ID with one of these
 * is a profile; scripts/preflight.sh uses the same list (a test checks).
 */
export const INFERENCE_PROFILE_PREFIXES = [
  'us',
  'eu',
  'apac',
  'global',
  'us-gov',
  'jp',
  'au',
  'ca',
];

/** The runtime's name; AgentCore starts its ID, log groups and workload identity with it. */
export const RUNTIME_NAME = 'knowledge_base_rag_agent';

export interface AgentCoreRuntimeStackProps extends cdk.StackProps {
  userPool: cognito.IUserPool;
  userPoolClient: cognito.IUserPoolClient;
  modelId?: string;
  /**
   * Send X-Ray traces to CloudWatch. Needs CloudWatch Transaction Search,
   * enabled once per account and Region. Default: true
   */
  tracingEnabled?: boolean;
}

export class AgentCoreRuntimeStack extends cdk.Stack {
  public readonly runtime: agentcore.Runtime;

  constructor(scope: Construct, id: string, props: AgentCoreRuntimeStackProps) {
    super(scope, id, props);

    const paramPrefix = '/AgentCoreTemplate';

    // US cross-Region inference profile for Claude Sonnet 5.5
    const modelId = props.modelId || DEFAULT_MODEL_ID;

    // Get Memory ID for agent memory integration
    const memoryId = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/AgentCore/MemoryId`
    );

    const memoryArn = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/AgentCore/MemoryArn`
    );

    // Get Knowledge Base ID for RAG
    const knowledgeBaseId = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/KnowledgeBaseId`
    );
    const knowledgeBaseArn = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/KnowledgeBaseArn`
    );

    // Customer managed key that encrypts the knowledge base's vector store
    const encryptionKeyArn = ssm.StringParameter.valueForStringParameter(
      this,
      `${paramPrefix}/EncryptionKeyArn`
    );

    // Direct code deployment: the agent ships as a zip of its code and its
    // Linux arm64 dependencies, built on the host with uv. No container image,
    // no Docker, and AgentCore patches the Python runtime itself.
    const agentDir = path.join(__dirname, '../../agent');
    const agentRuntimeArtifact = agentcore.AgentRuntimeArtifact.fromCodeAsset({
      path: agentDir,
      runtime: agentcore.AgentCoreRuntime.PYTHON_3_13,
      // opentelemetry-instrument comes from aws-opentelemetry-distro (ADOT)
      entrypoint: ['opentelemetry-instrument', 'main.py'],
      bundling: pythonArm64Bundling({
        sourceDir: agentDir,
        pythonVersion: '3.13',
        include: ['main.py', 'src'],
      }),
    });

    // Bedrock Guardrail on every model call: blocks prompt attacks, harmful
    // content and profanity, and masks or blocks sensitive data. The agent
    // guards the user's message on input (agent/src/agent.py) and the
    // model's reply on output; Bedrock's prompt attack filter never
    // evaluates tool results, so knowledge base passages are not its input.
    const blocked = "Sorry, I can't help with that request.";
    const filter = (type: string, inputStrength = 'HIGH', outputStrength = 'HIGH') => ({
      type,
      inputStrength,
      outputStrength,
    });
    const guardrailPolicies = {
      blockedInputMessaging: blocked,
      blockedOutputsMessaging: blocked,
      contentPolicyConfig: {
        filtersConfig: [
          filter('SEXUAL'),
          filter('VIOLENCE'),
          filter('HATE'),
          filter('INSULTS'),
          filter('MISCONDUCT'),
          // Prompt attack filtering applies to input only
          filter('PROMPT_ATTACK', 'HIGH', 'NONE'),
        ],
      },
      wordPolicyConfig: { managedWordListsConfig: [{ type: 'PROFANITY' }] },
      // Mask contact details and block credentials and payment data in
      // either direction
      sensitiveInformationPolicyConfig: {
        piiEntitiesConfig: [
          { type: 'EMAIL', action: 'ANONYMIZE' },
          { type: 'PHONE', action: 'ANONYMIZE' },
          { type: 'US_SOCIAL_SECURITY_NUMBER', action: 'BLOCK' },
          { type: 'CREDIT_DEBIT_CARD_NUMBER', action: 'BLOCK' },
          { type: 'AWS_ACCESS_KEY', action: 'BLOCK' },
          { type: 'AWS_SECRET_KEY', action: 'BLOCK' },
          { type: 'PASSWORD', action: 'BLOCK' },
        ],
      },
    };
    const guardrail = new bedrock.CfnGuardrail(this, 'Guardrail', {
      name: 'knowledge-base-rag-agent',
      description: 'Content, prompt attack and profanity filters for the RAG agent',
      kmsKeyArn: encryptionKeyArn,
      ...guardrailPolicies,
    });
    // The description carries a hash of the policies, so changing them
    // publishes a new version and the agent moves to it.
    const policiesHash = createHash('sha256')
      .update(JSON.stringify(guardrailPolicies))
      .digest('hex')
      .slice(0, 12);
    const guardrailVersion = new bedrock.CfnGuardrailVersion(this, 'GuardrailVersion', {
      guardrailIdentifier: guardrail.attrGuardrailId,
      description: `Policies ${policiesHash}`,
    });

    // Runtime usage logs (session resource use). A /aws/vendedlogs/ log group
    // in the same account needs no delivery resource policy.
    const runtimeLogGroup = new logs.LogGroup(this, 'RuntimeLogGroup', {
      logGroupName: '/aws/vendedlogs/bedrock-agentcore/knowledge_base_rag_agent',
      retention: logs.RetentionDays.ONE_WEEK,
      encryptionKey: kms.Key.fromKeyArn(this, 'ImportedLogKey', encryptionKeyArn),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // Create the AgentCore Runtime
    this.runtime = new agentcore.Runtime(this, 'AgentRuntime', {
      runtimeName: RUNTIME_NAME,
      description: 'Knowledge Base RAG Agent - Conversational AI with RAG',
      agentRuntimeArtifact: agentRuntimeArtifact,
      authorizerConfiguration: agentcore.RuntimeAuthorizerConfiguration.usingCognito(
        props.userPool,
        [props.userPoolClient]
      ),
      // Forward the validated access token so the agent can take the user from
      // its sub claim instead of trusting a user ID in the request payload.
      requestHeaderConfiguration: { allowlistedHeaders: ['Authorization'] },
      // Environment variables for the agent
      environmentVariables: {
        MODEL_ID: modelId,
        KNOWLEDGE_BASE_ID: knowledgeBaseId,
        MEMORY_ID: memoryId,
        AWS_REGION: this.region,
        // The agent verifies the forwarded access token against this pool
        COGNITO_USER_POOL_ID: props.userPool.userPoolId,
        COGNITO_CLIENT_ID: props.userPoolClient.userPoolClientId,
        GUARDRAIL_ID: guardrail.attrGuardrailId,
        GUARDRAIL_VERSION: guardrailVersion.attrVersion,
        // Keep chat text out of traces: ADOT turns message capture on by
        // default, and Strands records prompts, passages and replies on its
        // spans unless redaction is opted into with an empty allow list.
        // Spans keep timing, token counts and tool names.
        OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT: 'false',
        OTEL_SEMCONV_STABILITY_OPT_IN: TRACE_REDACTION_OPT_IN,
      },
      // Observability: traces from opentelemetry-instrument, plus logs
      tracingEnabled: props.tracingEnabled ?? true,
      // Usage logs only. Application logs record each request's prompt; add an
      // APPLICATION_LOGS entry to debug with them in a non-production account.
      loggingConfigs: [
        {
          logType: agentcore.LogType.USAGE_LOGS,
          destination: agentcore.LoggingDestination.cloudWatchLogs(runtimeLogGroup),
        },
      ],
      manageDeliveryResourcePolicy: false,
      // Lifecycle configuration
      lifecycleConfiguration: {
        idleRuntimeSessionTimeout: cdk.Duration.minutes(15),
        maxLifetime: cdk.Duration.hours(8),
      },
    });

    // The Runtime construct lets its role get workload access tokens for every
    // agent identity in the account, and write to every runtime's log groups.
    // Deny both outside this runtime's own: its workload identity and log
    // groups start with its name.
    const identityDirectory = `arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:workload-identity-directory/default`;
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'OnlyThisAgentsWorkloadIdentity',
        effect: iam.Effect.DENY,
        actions: [
          'bedrock-agentcore:GetWorkloadAccessToken',
          'bedrock-agentcore:GetWorkloadAccessTokenForJWT',
          'bedrock-agentcore:GetWorkloadAccessTokenForUserId',
        ],
        notResources: [
          identityDirectory,
          `${identityDirectory}/workload-identity/${RUNTIME_NAME}-*`,
        ],
      })
    );
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'OnlyThisRuntimesLogGroups',
        effect: iam.Effect.DENY,
        actions: [
          'logs:CreateLogGroup',
          'logs:CreateLogStream',
          'logs:PutLogEvents',
          'logs:DescribeLogStreams',
        ],
        notResources: [
          `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/bedrock-agentcore/runtimes/${RUNTIME_NAME}-*`,
        ],
      })
    );

    // Grant permission to invoke only the configured model. A cross-Region
    // inference profile (us., eu., apac., global., ...) routes to the
    // foundation model in any of its Regions, so that ARN uses a "*" Region.
    const profileMatch = new RegExp(`^(${INFERENCE_PROFILE_PREFIXES.join('|')})\\.(.+)$`).exec(
      modelId
    );
    const modelResources = profileMatch
      ? [
          `arn:${this.partition}:bedrock:${this.region}:${this.account}:inference-profile/${modelId}`,
          `arn:${this.partition}:bedrock:*::foundation-model/${profileMatch[2]}`,
        ]
      : [`arn:${this.partition}:bedrock:${this.region}::foundation-model/${modelId}`];
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
        resources: modelResources,
      })
    );

    // Apply this template's guardrail, and only it
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['bedrock:ApplyGuardrail'],
        resources: [guardrail.attrGuardrailArn],
      })
    );

    // Grant permission to search this template's knowledge base, and only it
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['bedrock:Retrieve'],
        resources: [knowledgeBaseArn],
      })
    );

    // Retrieve on a knowledge base encrypted with a customer managed key needs
    // kms:Decrypt on that key for the caller. Allow it through Bedrock only.
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['kms:Decrypt'],
        resources: [encryptionKeyArn],
        conditions: {
          StringEquals: { 'kms:ViaService': `bedrock.${this.region}.amazonaws.com` },
        },
      })
    );

    // Grant permissions to use AgentCore Memory: record turns, read a session's
    // turns back, and search long-term records (src/memory.py). The role is
    // shared by every user, so per-user isolation is in the agent, which takes
    // the actor from the verified token; the condition below keeps long-term
    // search inside the per-actor namespaces the memory stack defines.
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['bedrock-agentcore:CreateEvent', 'bedrock-agentcore:ListEvents'],
        resources: [memoryArn],
      })
    );
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['bedrock-agentcore:RetrieveMemoryRecords'],
        resources: [memoryArn],
        conditions: {
          StringLike: {
            'bedrock-agentcore:namespace': ['/actors/*/facts', '/actors/*/preferences'],
          },
        },
      })
    );

    // Grant KMS permissions for Memory encryption. RetrieveMemoryRecords
    // also describes the key, and fails without kms:DescribeKey.
    this.runtime.addToRolePolicy(
      new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ['kms:Encrypt', 'kms:Decrypt', 'kms:GenerateDataKey', 'kms:DescribeKey'],
        resources: [encryptionKeyArn],
        conditions: {
          StringEquals: {
            'kms:ViaService': `bedrock-agentcore.${this.region}.amazonaws.com`,
          },
        },
      })
    );

    // The chat Lambda invokes the runtime without a qualifier, so every call
    // goes to the DEFAULT endpoint AgentCore manages; the stack adds no other.
    // AgentCore writes the endpoint's stdout to
    // /aws/bedrock-agentcore/runtimes/<runtime id>-DEFAULT, and creates the
    // DEFAULT group itself while the runtime starts: unencrypted and kept
    // forever. A LogGroup resource would race it and fail with AlreadyExists
    // on a fresh deploy, so after the runtime exists, create each group if
    // missing and set the template key and a one-week retention either way.
    const runtimeKey = kms.Key.fromKeyArn(this, 'ImportedRuntimeLogKey', encryptionKeyArn);
    const logSetupLogGroup = encryptedLogGroup(this, 'EndpointLogSetupLogGroup', runtimeKey);
    for (const endpoint of ['DEFAULT']) {
      const logGroupName = `/aws/bedrock-agentcore/runtimes/${this.runtime.agentRuntimeId}-${endpoint}`;
      const logGroupArn = this.formatArn({
        service: 'logs',
        resource: 'log-group',
        resourceName: `${logGroupName}:*`,
        arnFormat: cdk.ArnFormat.COLON_RESOURCE_NAME,
      });
      const policy = cr.AwsCustomResourcePolicy.fromStatements([
        new iam.PolicyStatement({
          actions: [
            'logs:CreateLogGroup',
            'logs:AssociateKmsKey',
            'logs:PutRetentionPolicy',
            'logs:DeleteLogGroup',
          ],
          resources: [logGroupArn],
        }),
        // AssociateKmsKey checks the key with the caller's own credentials
        new iam.PolicyStatement({
          actions: ['kms:DescribeKey'],
          resources: [encryptionKeyArn],
        }),
      ]);
      const step = (id: string, call: cr.AwsSdkCall, onDelete?: cr.AwsSdkCall) => {
        const resource = new cr.AwsCustomResource(this, `EndpointLogGroup${endpoint}${id}`, {
          onCreate: call,
          onUpdate: call,
          onDelete,
          policy,
          logGroup: logSetupLogGroup,
          installLatestAwsSdk: false,
        });
        resource.node.addDependency(this.runtime);
        return resource;
      };
      const physicalResourceId = cr.PhysicalResourceId.of(logGroupName);
      const create = step(
        'Create',
        {
          service: 'CloudWatchLogs',
          action: 'createLogGroup',
          parameters: { logGroupName, kmsKeyId: encryptionKeyArn },
          physicalResourceId,
          ignoreErrorCodesMatching: 'ResourceAlreadyExistsException',
        },
        {
          service: 'CloudWatchLogs',
          action: 'deleteLogGroup',
          parameters: { logGroupName },
          ignoreErrorCodesMatching: 'ResourceNotFoundException',
        }
      );
      step('Key', {
        service: 'CloudWatchLogs',
        action: 'associateKmsKey',
        parameters: { logGroupName, kmsKeyId: encryptionKeyArn },
        physicalResourceId,
      }).node.addDependency(create);
      step('Retention', {
        service: 'CloudWatchLogs',
        action: 'putRetentionPolicy',
        parameters: { logGroupName, retentionInDays: 7 },
        physicalResourceId,
      }).node.addDependency(create);
    }

    // Store runtime ARN for invocation
    new ssm.StringParameter(this, 'RuntimeArnParameter', {
      parameterName: `${paramPrefix}/AgentCore/RuntimeArn`,
      description: 'AgentCore Runtime ARN for Knowledge Base RAG Agent',
      stringValue: this.runtime.agentRuntimeArn,
    });

    // Outputs
    new cdk.CfnOutput(this, 'RuntimeId', {
      value: this.runtime.agentRuntimeId,
      description: 'AgentCore Runtime ID',
      exportName: `${this.stackName}-RuntimeId`,
    });

    new cdk.CfnOutput(this, 'RuntimeArn', {
      value: this.runtime.agentRuntimeArn,
      description: 'AgentCore Runtime ARN',
      exportName: `${this.stackName}-RuntimeArn`,
    });

    new cdk.CfnOutput(this, 'ModelId', {
      value: modelId,
      description: 'Bedrock Model ID',
      exportName: `${this.stackName}-ModelId`,
    });
  }
}
