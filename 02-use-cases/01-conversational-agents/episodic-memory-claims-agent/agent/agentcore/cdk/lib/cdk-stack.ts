import { AgentCoreApplication, type AgentCoreApplicationProps } from '@aws/agentcore-cdk';
import { Aws, Fn, Stack, type StackProps, aws_iam as iam, aws_ssm as ssm } from 'aws-cdk-lib';
import { Construct } from 'constructs';

export interface AgentCoreStackProps extends StackProps {
  /** Props for the AgentCore application, produced by transformAgentCoreJson from agentcore/agentcore.json. */
  application: AgentCoreApplicationProps;
}

/**
 * The stack the AgentCore CLI deploys. Everything declared in agentcore/agentcore.json is
 * created by the AgentCoreApplication construct. Add your own resources below it and wire
 * them to your runtimes and harnesses through the application's accessors.
 */
export class AgentCoreStack extends Stack {
  public readonly application: AgentCoreApplication;

  constructor(scope: Construct, id: string, props: AgentCoreStackProps) {
    super(scope, id, props);
    this.application = new AgentCoreApplication(this, 'Application', props.application);

    // Permissions the ClaimsAgent code needs beyond the defaults (Bedrock, logs, X-Ray).
    // The memory, the SSM parameters and the reviews API are created by setup/1_deploy_infra.sh
    // and setup/2_deploy_backends.sh, not by this stack, so deploy those first. The memory ID and
    // the reviews API URL are resolved from SSM at deploy time: after you recreate the memory
    // (agent/src/memory/recreate.py) or redeploy the reviews backend, redeploy this stack too.
    const claimsAgent = this.application.runtime('ClaimsAgent');
    const ssmPrefix = '/insurance-claims-demo';

    // memory/config.py reads these three parameters (memory_id and reviews_api_url at cold
    // start, decision_mode on every request). The runtime never writes SSM.
    claimsAgent.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ReadClaimsDemoSsmParameters',
        actions: ['ssm:GetParameter'],
        resources: ['memory_id', 'decision_mode', 'reviews_api_url'].map(
          (name) => `arn:${Aws.PARTITION}:ssm:${Aws.REGION}:${Aws.ACCOUNT_ID}:parameter${ssmPrefix}/${name}`
        ),
      })
    );

    const memoryId = ssm.StringParameter.valueForStringParameter(this, `${ssmPrefix}/memory_id`);
    const memoryArn = `arn:${Aws.PARTITION}:bedrock-agentcore:${Aws.REGION}:${Aws.ACCOUNT_ID}:memory/${memoryId}`;

    // Short-term memory: the Strands AgentCoreMemorySessionManager (agents/intake_agent.py) lists
    // and writes session events; claims_graph.py, agents/precedent.py and tools/signals.py write
    // trace and precedent events with create_event.
    claimsAgent.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ClaimsMemoryEvents',
        actions: ['bedrock-agentcore:CreateEvent', 'bedrock-agentcore:ListEvents'],
        resources: [memoryArn],
      })
    );

    // Long-term memory: agents/precedent.py calls retrieve_memories with namespace="claims/"
    // (reflections) and namespace_path="claims/<actorId>/" (episodes). The service sets a
    // different condition key for each parameter, so each gets its own statement.
    claimsAgent.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ClaimsMemoryRetrieveByNamespace',
        actions: ['bedrock-agentcore:RetrieveMemoryRecords'],
        resources: [memoryArn],
        conditions: { StringLike: { 'bedrock-agentcore:namespace': 'claims/*' } },
      })
    );
    claimsAgent.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ClaimsMemoryRetrieveByNamespacePath',
        actions: ['bedrock-agentcore:RetrieveMemoryRecords'],
        resources: [memoryArn],
        conditions: { StringLike: { 'bedrock-agentcore:namespacePath': 'claims/*' } },
      })
    );

    // claims_graph.py signs POST <reviews_api_url>/reviews with SigV4 (AWS_IAM auth in
    // backend/reviews/reviews-backend.yaml). The URL has the form
    // https://<api-id>.execute-api.<region>.amazonaws.com/<stage>, so take the API ID and the
    // stage from it and allow only that one method and path.
    const reviewsApiUrl = ssm.StringParameter.valueForStringParameter(this, `${ssmPrefix}/reviews_api_url`);
    const reviewsApiId = Fn.select(1, Fn.split('//', Fn.select(0, Fn.split('.', reviewsApiUrl))));
    const reviewsStage = Fn.select(3, Fn.split('/', reviewsApiUrl));
    claimsAgent.addToPolicy(
      new iam.PolicyStatement({
        sid: 'CreateReviewTask',
        actions: ['execute-api:Invoke'],
        resources: [
          `arn:${Aws.PARTITION}:execute-api:${Aws.REGION}:${Aws.ACCOUNT_ID}:${reviewsApiId}/${reviewsStage}/POST/reviews`,
        ],
      })
    );
  }
}
