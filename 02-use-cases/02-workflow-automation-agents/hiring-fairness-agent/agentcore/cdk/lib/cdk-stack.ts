import * as path from "path";
import {
  AgentCoreApplication,
  type AgentCoreApplicationProps,
} from "@aws/agentcore-cdk";
import { CfnOutput, Duration, Stack, type StackProps } from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";

export interface AgentCoreStackProps extends StackProps {
  /** Props for the AgentCore application, produced by transformAgentCoreJson from agentcore/agentcore.json. */
  application: AgentCoreApplicationProps;
}

/** Names declared in agentcore/agentcore.json. */
const RUNTIME = "hiringagent";
const CLARIFY_EVALUATOR = "ClarifyBiasChecks";
const JUDGE_EVALUATOR = "HiringFairnessJudge";

/**
 * The stack the AgentCore CLI deploys. Everything declared in agentcore/agentcore.json (the
 * hiringagent runtime, both evaluators and the online evaluation config) is created by the
 * AgentCoreApplication construct.
 *
 * The one addition is the ClarifyBiasChecks evaluator Lambda. It needs smclarify (pandas, scipy,
 * scikit-learn), which is too large for the CLI's managed CodeZip evaluator, so it is built here
 * as a container image and its ARN replaces the placeholder in the evaluator spec before the
 * construct runs.
 */
export class AgentCoreStack extends Stack {
  public readonly application: AgentCoreApplication;

  constructor(scope: Construct, id: string, props: AgentCoreStackProps) {
    super(scope, id, props);

    const clarifyFn = new lambda.DockerImageFunction(
      this,
      "ClarifyBiasChecksFunction",
      {
        description:
          "AgentCore code-based evaluator: SageMaker Clarify bias metrics and fairness gate",
        code: lambda.DockerImageCode.fromImageAsset(
          path.join(
            props.application.projectRoot,
            "lambdas",
            "clarify_bias_checks",
          ),
        ),
        architecture: lambda.Architecture.ARM_64,
        timeout: Duration.seconds(120),
        memorySize: 1024,
        logGroup: new logs.LogGroup(this, "ClarifyBiasChecksLogs", {
          retention: logs.RetentionDays.ONE_WEEK,
        }),
      },
    );
    // The evaluator construct imports external Lambdas by ARN, so grant AgentCore invoke here.
    clarifyFn.addPermission("AgentCoreEvaluationsInvoke", {
      principal: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
      action: "lambda:InvokeFunction",
      sourceAccount: this.account,
    });

    const clarify = (props.application.spec.evaluators ?? []).find(
      (e) => e.name === CLARIFY_EVALUATOR,
    );
    const external = clarify?.config.codeBased?.external;
    if (!external) {
      throw new Error(
        `agentcore.json must declare ${CLARIFY_EVALUATOR} as an external code-based evaluator`,
      );
    }
    external.lambdaArn = clarifyFn.functionArn;

    this.application = new AgentCoreApplication(
      this,
      "Application",
      props.application,
    );
    this.application.node.addDependency(clarifyFn);

    new CfnOutput(this, "RuntimeArn", {
      value: this.application.runtime(RUNTIME).runtimeArn,
    });
    new CfnOutput(this, "ClarifyEvaluatorId", {
      value: this.application.evaluator(CLARIFY_EVALUATOR).evaluatorId,
    });
    new CfnOutput(this, "FairnessJudgeId", {
      value: this.application.evaluator(JUDGE_EVALUATOR).evaluatorId,
    });
    new CfnOutput(this, "ClarifyFunctionName", {
      value: clarifyFn.functionName,
    });
  }
}
