# Deployment

One command deploys everything — the AgentCore resources (Runtime, Gateway, Policy, Evaluations) and the supplementary AWS infra (DynamoDB, S3, Cognito, SQS, AppConfig, alarms, EventBridge, the Lambdas) — as a single CloudFormation stack ([ADR-0001](decisions/0001-agentcore-cli-plus-cdk.md)).

## Prerequisites

- **Node.js 20.12+** and the **AgentCore CLI 1.3.0 or later (1.x)**. The install and version check is in the [README](../README.md#deploy). `deploy.sh` runs the same check and stops on an older CLI.
- Python 3.12 + `uv`, and the AWS CLI.
- No local container engine for `deploy.sh`: the Runtime is a `Container` build ([ADR-0005](decisions/0005-container-build-over-codezip.md)) that CodeBuild builds and pushes to ECR in the cloud. Only `agentcore dev` (see [Local inner loop](#local-inner-loop)) needs Docker, Podman or Finch.
- The **four ladder global inference profiles** enabled in the account: `aws bedrock list-inference-profiles` should list `global.anthropic.claude-opus-4-8`, `...-opus-4-7`, `...-opus-4-6-v1`, `...-sonnet-4-6`. Copy the ids verbatim — the suffix convention is not uniform.
- AWS credentials for the target account (a dev account; the sample provisions real resources).

## Deploy

```bash
./deploy.sh us-west-2
```

This writes `agentcore/aws-targets.json` (target `dev`, your account and Region; the file is gitignored), runs `agentcore build` (schema check and CDK synth, no AWS calls), then `agentcore deploy --target dev`: CDK synth + deploy of the combined stack `AgentCore-ReceiptsAgent-dev`, then seeds a sample user. `agentcore deploy` creates the CDK bootstrap stack in the account and Region if it is missing, and enables CloudWatch **Transaction Search** best-effort (needed once per account for span search; takes ~10 min to become active). The slowest stage is the container build (a few minutes).

The `agentcore/cdk/lib/` directory holds the sample's own stack code (`cdk-stack.ts`, `infra-construct.ts`). The repository `.gitignore` ignores `lib/` directories in general, and has an exception for this one.

Confirm:

```bash
app/receiptsagent/.venv/bin/python scripts/test_invoke.py --region us-west-2 \
    --s3-uri s3://receipts-inbox-<account>-us-west-2/receipts/sample-receipt.png
```

Or with the CLI (the payload is sent to the Runtime as is):

```bash
agentcore status --target dev --json     # resources[].resourceType / name / arn
agentcore invoke --runtime receiptsagent --target dev \
  --payload '{"s3_uri": "s3://receipts-inbox-<account>-us-west-2/receipts/sample-receipt.png", "user_id": "user-001"}'
agentcore logs runtime --name receiptsagent --target dev --since 15m
```

## Tear down

```bash
./destroy.sh us-west-2     # aws cloudformation delete-stack, with DELETE_FAILED recovery; leaves nothing billable
```

> The v1 CLI has no `destroy` command. Its teardown is `agentcore remove all` followed by `agentcore deploy --yes`, which also empties `agentcore.json`. `destroy.sh` leaves the project files alone and uses `aws cloudformation delete-stack`; a later `./deploy.sh` creates a new stack. A failed policy **create** can leave a `ROLLBACK_COMPLETE` stack that blocks the next deploy — delete it manually first (`aws cloudformation delete-stack`).

### Teardown & DELETE_FAILED recovery

The AgentCore control-plane resources (Runtime, Gateway, GatewayTarget, PolicyEngine, Evaluator) occasionally fail to delete on the first pass because of control-plane resource ordering, leaving the stack in `DELETE_FAILED`. `destroy.sh` handles this for you:

1. **Retry once.** Most ordering orphans are transient — a second `delete-stack` clears them. The script polls for the terminal status and retries automatically.
2. **Retain the stuck ones.** If specific resources are still stuck, the script re-issues the delete with `--retain-resources <LogicalId ...>` (valid only for a stack already in `DELETE_FAILED`). CloudFormation then deletes the stack and everything else — so nothing billable is left running — and keeps just those few resources.
3. **Report for manual cleanup.** The script prints each retained resource as `ResourceType → PhysicalResourceId` so you can remove the handful by hand.

Delete a retained resource with the matching control-plane call, for example:

```bash
# The physical id printed by destroy.sh is the resource's ARN/id.
aws bedrock-agentcore-control delete-gateway        --gateway-identifier <id>       --region us-west-2
aws bedrock-agentcore-control delete-gateway-target --gateway-identifier <gw> --target-id <id> --region us-west-2
aws bedrock-agentcore-control delete-agent-runtime  --agent-runtime-id <id>         --region us-west-2
```

If teardown still can't complete automatically, inspect the failure reasons and remove what's left:

```bash
aws cloudformation describe-stack-events --stack-name AgentCore-ReceiptsAgent-dev --region us-west-2 \
  --query "StackEvents[?ResourceStatus=='DELETE_FAILED'].[LogicalResourceId,ResourceStatusReason]" --output table
```

## Local inner loop

No deploy needed, but `agentcore dev` runs the agent from `app/receiptsagent/Dockerfile` on your machine, so it needs Docker, Podman or Finch, and AWS credentials for the model call:

```bash
agentcore dev --agent receiptsagent       # headless; add --mode browser for the Agent Inspector
agentcore invoke --runtime receiptsagent --local \
  --payload '{"s3_uri": "s3://<bucket>/receipts/user-001/r.png", "user_id": "user-001"}'
```

With AppConfig/Gateway env unset, the agent runs on the L0 default model with all features on — the ladder is a deployed-stack concern. Copy `.env.example` → `.env` and fill from the stack outputs to point local dev at deployed Gateway/Memory/AppConfig.

## Automated end-to-end

`make e2e` (or `scripts/e2e.sh`) is a one-shot **real** deploy → assert-on-live → destroy that exits with the test result. It's how every phase of this sample was verified — no mocks. `make unit` runs the pure-function tests (no AWS); `make synth` runs `agentcore build` (schema check and CDK synth) and the offline CDK wiring test `tests/test_cdk_wiring.cjs`, without creating resources or calling AWS.

## What gets created

The stack `AgentCore-ReceiptsAgent-dev` contains: an AgentCore Runtime + Gateway (5 Lambda targets) + PolicyEngine (2 Cedar policies) + Evaluator + OnlineEvaluationConfig; DynamoDB `ReceiptsAgent-Users`/`-Expenses`/`-Merchants`; an S3 inbox bucket (`receipts-inbox-<account>-<region>`, EventBridge-enabled); a Cognito M2M pool; SQS (`-L4Defer` + the trigger DLQ); AppConfig (app/env/profile + the ladder config); a `ModelStepDowns` alarm + EventBridge rules; and the trigger / controller / drain / tool Lambdas. All on-demand or serverless — `destroy.sh` removes it cleanly.
