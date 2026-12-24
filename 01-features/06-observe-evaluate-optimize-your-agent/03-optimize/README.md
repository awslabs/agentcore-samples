# Optimize an agent with Failure Insights and Continuous Insights

This sample demonstrates two independent optimization workflows for an HR
Assistant on Amazon Bedrock AgentCore.

| Workflow | Best for | Optimization path |
| --- | --- | --- |
| Batch Failure Insights evaluator | Bounded historical analysis and controlled experiments | Batch Evaluation -> recommendations -> configuration bundles -> A/B test |
| Continuous Insights | Always-on discovery of recurring failures in completed sessions | Versioned managed dataset -> Online Evaluation -> durable Insights -> evidence export -> coding assistant -> fixed Runtime -> replay |

The batch recommendation workflow uses configuration bundles and A/B testing
to compare optimized configurations. Continuous Insights is a separate
workflow that exports recurring failure evidence for a coding assistant to
review and remediate; it does not use Harness Recommendation, configuration
bundles, or A/B testing.

### What You Will Learn

| Stage | Concepts Covered |
|-------|-----------------|
| **Insights** | `Builtin.FailureAnalysis` insight evaluator: failures grouped into insights with root causes, suggested fixes, and span-level findings |
| **Managed datasets** | Published, immutable scenario versions used for reproducible baseline and fixed-runtime replays |
| **Baseline evaluation** | Batch evaluations on agent sessions |
| **Recommendations** | System prompt optimization, tool description optimization from production traces |
| **Configuration Bundles** | Versioned config containers, runtime config hooks, baggage-based injection |
| **A/B Test: Config-Bundle Routing** | Prompt-level A/B testing without redeployment, online evaluation, statistical analysis |
| **A/B Test: Target-Based Routing** | Code-level A/B testing, phased rollout (90/10 canary), multi-runtime comparison |

![AgentCore optimization](images/observe-eval-improve.png)

### Key Components

| Component | Service | Purpose |
|-----------|---------|---------|
| AgentCore runtime | `bedrock-agentcore-control` | Hosts the HR Assistant container |
| Managed dataset | `bedrock-agentcore-control` | Stores and versions Continuous Insights replay scenarios |
| Configuration Bundle | `bedrock-agentcore-control` | Versioned system prompt and tool description storage |
| Batch evaluation | `bedrock-agentcore` (DP) | Off-line scoring of historical sessions |
| Batch insights | `bedrock-agentcore` (DP) | `Builtin.FailureAnalysis` in a batch evaluation: failure insights, root causes, suggested fixes |
| Recommendation | `bedrock-agentcore` (DP) | AI-generated prompt/tool improvements |
| gateway + Targets | `bedrock-agentcore-control` | Traffic routing for A/B tests |
| Online Eval Config | `bedrock-agentcore-control` | Continuous automatic session scoring |
| A/B Test | `bedrock-agentcore` (DP) | Traffic split + statistical comparison |

## Prerequisites

- AWS account with Bedrock AgentCore access enabled
- AWS CLI configured: `aws configure` (or set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`)
- IAM caller permissions (see [optimization prerequisites](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/optimization-prereqs.html)):
  - `bedrock-agentcore:GetConfigurationBundle*`, `ListConfigurationBundleVersions`, `CreateConfigurationBundle`, `UpdateConfigurationBundle`, `DeleteConfigurationBundle`
  - `bedrock-agentcore:StartRecommendation`, `GetRecommendation`
  - `bedrock-agentcore:StartABTest`, `StopABTest`, `GetABTest`, `DeleteABTest`, `ListABTests`
  - `bedrock-agentcore:CreateDataset`, `GetDataset`, `CreateDatasetVersion`, `DeleteDataset`
  - `logs:GetLogEvents`, `FilterLogEvents`, `StartQuery`, `GetQueryResults` on `runtimes/*` log groups
  - `iam:CreateRole`, `AttachRolePolicy`, `PassRole` to create the execution role for the A/B test
  - `bedrock:InvokeModel`, `s3:*`, `ecr:*`, `xray:*`
- Python 3.10+
- Node.js 20.12+ and AgentCore CLI v1, version 1.3.0 or a later 1.x release (`npm install -g @aws/agentcore@^1.3.0`)
- Access to Amazon Bedrock models (Nova Lite) in your region

> **Timing note:** CloudWatch ingestion takes 2-3 minutes after invoking the agent. Batch evaluations take 1-5 minutes. Recommendations take 2-5 minutes. Budget ~45 minutes for the full workflow.

### Running This in Workshop Studio

- **Region is fixed by the event, not by you.** `deploy.py`, `invoke.py`, `optimize.py`, `cleanup.py`, and `failure_insights_evaluator.py` all resolve their region from `$AWS_DEFAULT_REGION` (falling back to `us-east-1` if unset) the first time they create a runtime, and from the runtime's own recorded region on every call after that -- so once `deploy.py` has run once for a given `--name`, every other script follows it automatically. Confirm Amazon Bedrock Optimization is available in the event's region before starting.
- **Pre-provisioned lab roles** may not include `iam:CreateRole`/`PassRole` (needed by `deploy.py` to create the per-agent execution role) or the permissions listed above for ConfigurationBundles, Recommendations, and ABTesting. If any script fails with `AccessDenied`, check the lab role's attached policies before assuming it's a code issue.
- **Transaction Search must be enabled** for the agent's OTel spans to land in the `aws/spans` log group that Insights and Recommendations read from. If a workshop account doesn't have it pre-enabled, see [Enable transaction search](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html) in the CloudWatch User Guide.
- **Amazon Nova Lite** is used by the built-in evaluators and recommendations; confirm it's enabled for the account/region before running `optimize.py`.

### Further Reading

- [Manage AgentCore evaluation datasets](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/datasets-manage.html)
- [Optimizing production agents with Amazon Bedrock AgentCore Observability](https://aws.amazon.com/blogs/machine-learning/optimizing-production-agents-with-amazon-bedrock-agentcore-observability/)
- [Introducing Agent Quality Optimization in AgentCore (preview)](https://aws.amazon.com/blogs/machine-learning/introducing-agent-quality-optimization-in-agentcore-now-in-preview/)
- [Optimizing agent system prompts with Amazon Bedrock AgentCore](https://aws.amazon.com/blogs/machine-learning/optimizing-agent-system-prompts-with-amazon-bedrock-agentcore/)

## Quick Start

```bash
pip install -r requirements.txt

# Deploy v1 HR Assistant to AgentCore runtime
python deploy.py --name HRAssistV1

# Invoke the deployed agent
python invoke.py --name HRAssistV1

# [Optional] Run the batch Failure Insights evaluator
python failure_insights_evaluator.py --name HRAssistV1 --generate-traces

# Run the full optimization workflow
python optimize.py --name HRAssistV1

# [Optional] Chain insights into the system prompt recommendation
# (failure_insights_evaluator.py prints this command, with the ARN filled in)
python optimize.py --name HRAssistV1 --skip-deploy --insights-eval-arn <batch-evaluation-arn>

# Clean up all resources
python cleanup.py --name HRAssistV1
```

## Sample Prompts

Prompts you can send through `invoke.py --name HRAssistV1 --prompt "..."` (or via `agentcore invoke`, Step 2 below) to exercise the HR Assistant that the rest of this workflow evaluates and optimizes:

**Prompt**: `Employee ID: EMP-001. What is my current PTO balance?`
**Expected Behavior**: Agent calls `get_pto_balance` and reports the exact remaining days.

**Prompt**: `Employee ID: EMP-001. Please submit a PTO request from 2026-06-01 to 2026-06-05 for a family vacation.`
**Expected Behavior**: Agent calls `submit_pto_request` and confirms the request with a ticket/reference.

**Prompt**: `Employee ID: EMP-042. Tell me about the 401k plan -- how much does the company match?`
**Expected Behavior**: Agent calls `get_benefits_summary` and states the match percentage.

**Prompt**: `Employee ID: EMP-002. What is the parental leave policy for primary caregivers?`
**Expected Behavior**: Agent calls `lookup_hr_policy` and summarizes the policy.

**Prompt**: `Employee ID: EMP-999. What is my current PTO balance?`
**Expected Behavior**: Agent calls `get_pto_balance`, gets an "employee not found" tool error, and reports it clearly -- this is one of the failure modes `failure_insights_evaluator.py --generate-traces` sends deliberately so `FailureAnalysis` has something to cluster.

## AgentCore CLI Examples

The following commands demonstrate the batch recommendation, configuration
bundle, and A/B testing workflow with **AgentCore CLI v1, version 1.3.0 or a
later 1.x release**. The Python scripts provide the complete end-to-end
workflow used by this sample.

Install the AgentCore CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Resource names must match `^[a-zA-Z][a-zA-Z0-9_]{0,47}$` (letters, numbers,
underscores; no hyphens).

### Step 1: Deploy the HR Assistant

```bash
# Scaffold a project from the Strands template (run from this sample directory).
# The template's Runtime is named "agent"; its code is in app/agent/.
agentcore create --name HRAssistant --template agent-python-strands
cd HRAssistant

# The HR assistant doesn't use AgentCore Memory, so drop the template's memory
agentcore remove memory --name agentMemory

# Replace the template's agent code with the HR assistant implementation
cp ../utils/hr_assistant_agent.py app/agent/main.py

# Test locally before deploying
agentcore dev

# Deploy to AWS (packages the code, creates the AgentCore Runtime and its IAM role)
agentcore deploy
```

> **Don't commit deployed state.** `agentcore create` writes a `.gitignore`
> that re-includes `agentcore/.cli/deployed-state.json`, which records your
> stack and credential ARNs (including your AWS account ID). Delete the
> `!agentcore/.cli/deployed-state.json` line before you commit the project
> anywhere.

The commands below look up deployed IDs with this helper (the ID is the last
part of each resource's ARN in `agentcore status --json`):

```bash
resource_id() {  # usage: resource_id <resourceType> <name>
  agentcore status --json | python3 -c '
import json, sys
kind, name = sys.argv[1], sys.argv[2]
for r in json.load(sys.stdin)["resources"]:
    if r["resourceType"] == kind and r["name"] == name and "arn" in r:
        print(r["arn"].rsplit("/", 1)[-1])
' "$1" "$2"
}
export RUNTIME_ID=$(resource_id runtime agent)
```

### Step 2: Run Baseline evaluation

```bash
# Invoke the agent to generate traffic
agentcore invoke \
  --runtime agent \
  --payload '{"prompt": "Employee ID: EMP-001. What is my PTO balance?"}' \
  --session-id $(python3 -c "import uuid; print(uuid.uuid4())")

# Run batch evaluation across the agent's sessions
agentcore eval batch-evaluation evaluate \
  --name hr_baseline_eval \
  --agent "$RUNTIME_ID" \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness Builtin.Correctness
# Note the batch evaluation ID and ARN from the output.
agentcore eval batch-evaluation get --id <batch-evaluation-id>
```

### Step 3: Run Batch Failure Insights

After generating traffic, run insights to understand which sessions are failing and why before optimizing. Insights come from the `Builtin.FailureAnalysis` insight evaluator, which runs in a standard batch evaluation alongside other evaluators such as `Builtin.GoalSuccessRate`.

```bash
# Run FailureAnalysis together with GoalSuccessRate over the agent's sessions:
agentcore eval batch-evaluation evaluate \
  --name hr_failure_insights \
  --agent "$RUNTIME_ID" \
  --evaluators Builtin.FailureAnalysis Builtin.GoalSuccessRate
# Note the batch evaluation ID from the output.

# View the FailureAnalysis insights for the job:
agentcore eval insight list --batch-evaluation-id <batch-evaluation-id>
agentcore eval insight get --help   # root causes and sample sessions for one insight
```

Notes:
- This section uses `Builtin.FailureAnalysis` as a batch evaluator. The
  Continuous Insights workflow below uses the same evaluator in an Online
  Evaluation to create durable Agent Insights.

### Step 4: Get Recommendations

Recommendations read the traces of a completed batch evaluation (Step 2). The
configuration is JSON, inline or `file://<path>`:

```bash
export BATCH_EVALUATION_ARN="<batch-evaluation-arn>"

# System prompt recommendation (optimize for GoalSuccessRate)
cat > sp-recommendation.json <<JSON
{"systemPromptRecommendationConfig": {
  "systemPrompt": {"text": "You are an HR assistant for Acme Corp. Help employees with PTO, policies, benefits, and pay stubs."},
  "agentTraces": {"batchEvaluation": {"batchEvaluationArn": "$BATCH_EVALUATION_ARN"}},
  "evaluationConfig": {"evaluators": [{"evaluatorArn": "arn:aws:bedrock-agentcore:::evaluator/Builtin.GoalSuccessRate"}]}}}
JSON
agentcore eval recommendation start \
  --name hr_sp_recommendation \
  --type SYSTEM_PROMPT_RECOMMENDATION \
  --recommendation-config file://sp-recommendation.json

# Tool description recommendation
cat > td-recommendation.json <<JSON
{"toolDescriptionRecommendationConfig": {
  "toolDescription": {"toolDescriptionText": {"tools": [
    {"toolName": "get_pto_balance", "toolDescription": {"text": "Get the PTO balance for an employee"}},
    {"toolName": "lookup_hr_policy", "toolDescription": {"text": "Look up an HR policy by name"}}]}},
  "agentTraces": {"batchEvaluation": {"batchEvaluationArn": "$BATCH_EVALUATION_ARN"}}}}
JSON
agentcore eval recommendation start \
  --name hr_td_recommendation \
  --type TOOL_DESCRIPTION_RECOMMENDATION \
  --recommendation-config file://td-recommendation.json

# Poll for the results
agentcore eval recommendation get --id <recommendation-id>
```

### Step 5: Create Configuration Bundles

Save the original prompt to `original_prompt.txt` and the recommended prompt
to `recommended_prompt.txt`, then build each bundle's components with
`python3`, so the prompt text is JSON-escaped:

```bash
bundle_components() {  # usage: bundle_components <prompt-file>
  python3 -c 'import json, sys; print(json.dumps({"{{runtime:agent}}": {"configuration": {"system_prompt": open(sys.argv[1]).read()}}}))' "$1"
}

# Create control bundle (original prompt)
agentcore add config-bundle --name HRControl --components "$(bundle_components original_prompt.txt)"

# Create treatment bundle (recommended prompt)
agentcore add config-bundle --name HRTreatment --components "$(bundle_components recommended_prompt.txt)"
agentcore deploy

# View version IDs (needed for the A/B test below)
export CONTROL_BUNDLE_ID=$(resource_id config-bundle HRControl)
export TREATMENT_BUNDLE_ID=$(resource_id config-bundle HRTreatment)
agentcore eval config-bundle version list --id "$CONTROL_BUNDLE_ID" --json
agentcore eval config-bundle version list --id "$TREATMENT_BUNDLE_ID" --json
```

### Step 6a: A/B Test -- Config-Bundle Routing

```bash
# Create gateway and a target that routes to the Runtime
agentcore add gateway --name HRGateway --authorizer-type AWS_IAM
agentcore add gateway-target \
  --gateway HRGateway \
  --name HRAgentV1 \
  --runtime agent

# Create online evaluation config
agentcore add online-eval \
  --name HROnlineEval \
  --agent agent \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness \
  --sampling-rate 100
agentcore deploy

export GATEWAY_ID=$(resource_id gateway HRGateway)
export ONLINE_EVAL_ID=$(resource_id online-eval HROnlineEval)

# Create A/B test with config-bundle routing (50/50 split); note the A/B test ID from the output
agentcore eval ab-test config-based run \
  --name HRBundleABTest \
  --gateway "$GATEWAY_ID" \
  --control "{\"config-bundle\": \"$CONTROL_BUNDLE_ID\", \"bundle-version\": \"<control-version-id>\"}" \
  --treatment "{\"config-bundle\": \"$TREATMENT_BUNDLE_ID\", \"bundle-version\": \"<treatment-version-id>\"}" \
  --online-eval "$ONLINE_EVAL_ID" \
  --treatment-weight 50

# Monitor results, then stop the test: a gateway allows only one RUNNING or PAUSED A/B test,
# so Step 6b's test can't start on this gateway until this one is stopped
agentcore eval ab-test get --id <bundle-ab-test-id>
agentcore eval ab-test stop --id <bundle-ab-test-id>
```

> **Warning:** Without `--role-arn`, each `ab-test ... run` auto-creates a broad IAM role
> (`AgentCoreABTest-<test-name>-<hash>`) that can create, update, and delete Gateway rules on any
> AgentCore resource in the account and Region. `ab-test delete` does not remove it, so Step 7 deletes
> it. To avoid it, pass `--role-arn` with your own least-privilege role.

### Step 6b: A/B Test -- Target-Based Routing (Phased Rollout)

```bash
# Add v2 of the agent to the same project (run from the HRAssistant project directory).
# add runtime writes only docs, so copy in the code and its pyproject.toml.
agentcore add runtime --name HRAssistantV2 --language python
cp app/agent/main.py app/agent/pyproject.toml app/HRAssistantV2/
# (Apply v2 code changes to app/HRAssistantV2/main.py -- e.g. add escalate_to_hr_manager tool)

# Add v2 gateway target
agentcore add gateway-target \
  --gateway HRGateway \
  --name HRAgentV2 \
  --runtime HRAssistantV2

# Create online eval config for v2
agentcore add online-eval \
  --name HROnlineEvalV2 \
  --agent HRAssistantV2 \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness \
  --sampling-rate 100
agentcore deploy

export ONLINE_EVAL_V2_ID=$(resource_id online-eval HROnlineEvalV2)

# Create A/B test with target-based routing (90/10 canary); note the A/B test ID from the output
agentcore eval ab-test target-based run \
  --name HRTargetABTest \
  --gateway "$GATEWAY_ID" \
  --control "{\"gateway-target\": \"HRAgentV1\", \"online-eval\": \"$ONLINE_EVAL_ID\"}" \
  --treatment "{\"gateway-target\": \"HRAgentV2\", \"online-eval\": \"$ONLINE_EVAL_V2_ID\"}" \
  --treatment-weight 10

# Monitor canary results; stop and promote when v2 wins
agentcore eval ab-test get --id <target-ab-test-id>
agentcore eval ab-test stop --id <target-ab-test-id>
```

### Step 7: Cleanup

A/B tests aren't part of the project, so delete them first (Steps 6a and 6b
already stopped them; `delete` accepts only a stopped test, so if you skipped a
stop, run `agentcore eval ab-test stop --id <ab-test-id>` for that test first).
Then empty the project and deploy it, which deletes its CloudFormation stack.

```bash
agentcore eval ab-test delete --id <bundle-ab-test-id>
agentcore eval ab-test delete --id <target-ab-test-id>
agentcore remove all --yes
agentcore deploy --yes

# ab-test delete keeps the execution roles the CLI auto-created; the names are derived from the test names
for role in AgentCoreABTest-HRBundleABTest-68fff743 AgentCoreABTest-HRTargetABTest-0d2b01d2; do
  aws iam delete-role-policy --role-name "$role" --policy-name ABTestExecutionPolicy
  aws iam delete-role --role-name "$role"
done
```

## Continuous Insights workflow

Use this workflow to continuously discover recurring failures, export the
service evidence and suggested fixes, implement a reviewed source change, and
replay the same prompts against a separate fixed Runtime.

Continuous Insights is asynchronous. Sessions must become idle, telemetry must
be ingested, Failure Analysis must run, and repeated evidence must form a stable
group. Budget up to 90 minutes for the first Insight in a new account.

### 1. Verify the AgentCore CLI

```bash
agentcore --version
```

The following commands require AgentCore CLI 1.3.0 or a later 1.x release. These
examples put global options before the command group, as in `agentcore --region us-west-2 --json eval ...`.

Set the common values:

```bash
export AWS_REGION=us-west-2
export AWS_PROFILE=default
export RUNTIME_NAME=HRAssistContinuous
```

Deploy and smoke-test the baseline:

```bash
python deploy.py --name "$RUNTIME_NAME" --region "$AWS_REGION"
python invoke.py --name "$RUNTIME_NAME" --region "$AWS_REGION"
```

Confirm that CloudWatch Transaction Search is active:

```bash
aws xray get-trace-segment-destination \
  --profile "$AWS_PROFILE" \
  --region "$AWS_REGION"
```

The response must report `Destination=CloudWatchLogs` and `Status=ACTIVE`.
If it does not, follow
[Enable transaction search](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html)
before creating the Online Evaluation.

Read the generated Runtime identity:

```bash
export RUNTIME_ID=$(
  python -c 'import json,sys; print(json.load(open(f"agent_state_{sys.argv[1]}.json"))["runtime_id"])' \
    "$RUNTIME_NAME"
)
export APPLICATION_NAME=$(
  python -c 'import json,sys; print(json.load(open(f"agent_state_{sys.argv[1]}.json"))["service_name"])' \
    "$RUNTIME_NAME"
)
```

### 2. Enable the Agent Insight Store

List and inspect the account- and Region-scoped Store:

```bash
agentcore --region "$AWS_REGION" --json eval insight-store list

agentcore --region "$AWS_REGION" --json eval insight-store get \
  --id default-insight-store
```

If it is disabled, enable it and wait for `ACTIVE` and `ENABLED`:

```bash
agentcore --region "$AWS_REGION" --json eval insight-store update \
  --id default-insight-store \
  --enablement-status ENABLED
```

Do not disable the Store during ordinary cleanup. Disabling it removes its
stored Insights.

### 3. Create the Online Evaluation

```bash
export ONLINE_EVALUATION_CONFIG_NAME="continuous_insights_${RUNTIME_NAME}"

agentcore --region "$AWS_REGION" --json eval online-eval create \
  --name "$ONLINE_EVALUATION_CONFIG_NAME" \
  --description "Continuous failure analysis for the HR Assistant sample" \
  --agent "$RUNTIME_ID" \
  --endpoint DEFAULT \
  --evaluators Builtin.FailureAnalysis \
  --sampling-rate 100 \
  --session-timeout-minutes 2 \
  --enable-on-create true
```

The CLI derives the telemetry source from the Runtime ID and auto-provisions
the Online Evaluation execution role, `AgentCoreOnlineEval-<config-name>`.
That role is broad (for example, it can invoke any Lambda function in the
account and Region), and `online-eval delete` does not remove it, so step 9
deletes it. To avoid it, pass `--role-arn` with your own least-privilege role.
Save the returned ID:

```bash
export ONLINE_EVALUATION_CONFIG_ID="<online-evaluation-config-id>"

agentcore --region "$AWS_REGION" --json eval online-eval get \
  --id "$ONLINE_EVALUATION_CONFIG_ID"
```

Continue when the configuration is `ACTIVE` and `ENABLED`.

### 4. Create and publish the scenario dataset

The committed JSONL file uses the AgentCore predefined dataset schema. Create
the managed dataset once, then publish its Draft as an immutable version:

```bash
export CONTINUOUS_INSIGHTS_DATASET_NAME="hr_assist_continuous_insights"

agentcore --region "$AWS_REGION" --json eval dataset create \
  --name "$CONTINUOUS_INSIGHTS_DATASET_NAME" \
  --description "Versioned HR Assistant scenarios for Continuous Insights" \
  --source file://datasets/continuous_insights_scenarios.jsonl

export CONTINUOUS_INSIGHTS_DATASET_ID="<dataset-id-from-create>"

agentcore --region "$AWS_REGION" --json eval dataset publish \
  --id "$CONTINUOUS_INSIGHTS_DATASET_ID"

export CONTINUOUS_INSIGHTS_DATASET_VERSION="<dataset-version-from-publish>"

agentcore --region "$AWS_REGION" --json eval dataset get \
  --id "$CONTINUOUS_INSIGHTS_DATASET_ID" \
  --version "$CONTINUOUS_INSIGHTS_DATASET_VERSION"
```

The Draft remains mutable, while the published version is immutable. Pin both
the baseline and fixed Runtime replays to this exact dataset ID and version so
the comparison uses the same scenarios.

### 5. Generate baseline failure evidence

```bash
python continuous_insights.py \
  --name "$RUNTIME_NAME" \
  --region "$AWS_REGION" \
  generate \
  --dataset-id "$CONTINUOUS_INSIGHTS_DATASET_ID" \
  --dataset-version "$CONTINUOUS_INSIGHTS_DATASET_VERSION" \
  --preset insights \
  --output continuous-insights-output/baseline-sessions.jsonl
```

The published dataset contains five deterministic scenarios. Its `insights`
session-count metadata creates 54 independent sessions: four successful PTO
lookups and repeated unknown-employee, missing-pay-stub, unsupported-policy,
and unsupported-benefit scenarios.

Inspect evaluation activity and list active Insights:

```bash
agentcore --region "$AWS_REGION" eval online-eval logs \
  --id "$ONLINE_EVALUATION_CONFIG_ID" \
  --since 2h

agentcore --region "$AWS_REGION" --json eval insight list \
  --application-name "$APPLICATION_NAME" \
  --archive-status ACTIVE \
  --max-results 50
```

An empty list is normal while the service accumulates repeated evidence.

### 6. Inspect, archive, and restore an Insight

```bash
export AGENT_INSIGHT_ID="<id-from-the-list>"

agentcore --region "$AWS_REGION" --json eval insight get \
  --application-name "$APPLICATION_NAME" \
  --id "$AGENT_INSIGHT_ID"

agentcore --region "$AWS_REGION" --json eval insight update \
  --application-name "$APPLICATION_NAME" \
  --id "$AGENT_INSIGHT_ID" \
  --archive-status ARCHIVED

agentcore --region "$AWS_REGION" --json eval insight update \
  --application-name "$APPLICATION_NAME" \
  --id "$AGENT_INSIGHT_ID" \
  --archive-status ACTIVE
```

Archiving hides the Insight from the active list without deleting its generated
content.

### 7. Export evidence for a coding assistant

```bash
python continuous_insights.py \
  --name "$RUNTIME_NAME" \
  --region "$AWS_REGION" \
  export \
  --insight-id "$AGENT_INSIGHT_ID"
```

The command writes the complete service response and a vendor-neutral task:

```text
continuous-insights-output/
├── insight_<INSIGHT_ID>.json
└── coding-assistant-task.md
```

Review the Insight classification, root causes, suggested fixes, and findings.
Treat each suggested fix as an evidence-backed hypothesis rather than an
instruction to apply blindly.

Ask a coding assistant to validate the evidence against the implementation,
make the smallest supported change, add regression tests, and leave deployment
to the user.

### 8. Deploy and replay a separate fixed Runtime

This repository includes an example prompt remediation. It preserves the
original agent and tool code and changes only the system prompt:

```bash
export FIXED_RUNTIME_NAME=HRAssistContinuousFixed

python deploy.py \
  --name "$FIXED_RUNTIME_NAME" \
  --region "$AWS_REGION" \
  --system-prompt-file utils/continuous_insights_fixed_prompt.txt
```

Create a separate Online Evaluation for the fixed Runtime:

```bash
export FIXED_RUNTIME_ID=$(
  python -c 'import json,sys; print(json.load(open(f"agent_state_{sys.argv[1]}.json"))["runtime_id"])' \
    "$FIXED_RUNTIME_NAME"
)
export FIXED_APPLICATION_NAME=$(
  python -c 'import json,sys; print(json.load(open(f"agent_state_{sys.argv[1]}.json"))["service_name"])' \
    "$FIXED_RUNTIME_NAME"
)

agentcore --region "$AWS_REGION" --json eval online-eval create \
  --name "continuous_insights_${FIXED_RUNTIME_NAME}" \
  --description "Continuous failure analysis for the fixed HR Assistant" \
  --agent "$FIXED_RUNTIME_ID" \
  --endpoint DEFAULT \
  --evaluators Builtin.FailureAnalysis \
  --sampling-rate 100 \
  --session-timeout-minutes 2 \
  --enable-on-create true

export FIXED_ONLINE_EVALUATION_CONFIG_ID="<fixed-online-evaluation-config-id>"
```

Replay the same workload:

```bash
python continuous_insights.py \
  --name "$FIXED_RUNTIME_NAME" \
  --region "$AWS_REGION" \
  generate \
  --dataset-id "$CONTINUOUS_INSIGHTS_DATASET_ID" \
  --dataset-version "$CONTINUOUS_INSIGHTS_DATASET_VERSION" \
  --preset insights \
  --output continuous-insights-output/fixed-sessions.jsonl
```

Run the local gate only for scenarios represented by the exported Insight:

```bash
python quality_gate.py \
  continuous-insights-output/fixed-sessions.jsonl \
  --scenario unknown_employee \
  --scenario unknown_pay_stub
```

Finally, list Insights for the fixed Runtime's distinct application identity:

```bash
agentcore --region "$AWS_REGION" --json eval insight list \
  --application-name "$FIXED_APPLICATION_NAME" \
  --archive-status ACTIVE \
  --max-results 50
```

Other deliberate failure groups can remain; success means the selected failure
mode no longer recurs in responses or in a new stable Insight.

### 9. Continuous Insights cleanup

Pause and delete each Continuous Insights Online Evaluation:

```bash
agentcore --region "$AWS_REGION" eval online-eval pause \
  --id "$ONLINE_EVALUATION_CONFIG_ID"

agentcore --region "$AWS_REGION" eval online-eval delete \
  --id "$ONLINE_EVALUATION_CONFIG_ID"

agentcore --region "$AWS_REGION" eval online-eval pause \
  --id "$FIXED_ONLINE_EVALUATION_CONFIG_ID"

agentcore --region "$AWS_REGION" eval online-eval delete \
  --id "$FIXED_ONLINE_EVALUATION_CONFIG_ID"

# online-eval delete keeps the auto-created execution roles; delete their inline policies, then the roles
for role in "AgentCoreOnlineEval-continuous_insights_${RUNTIME_NAME}" \
            "AgentCoreOnlineEval-continuous_insights_${FIXED_RUNTIME_NAME}"; do
  for policy in $(aws iam list-role-policies --role-name "$role" --query PolicyNames --output text); do
    aws iam delete-role-policy --role-name "$role" --policy-name "$policy"
  done
  aws iam delete-role --role-name "$role"
done
```

Then run `cleanup.py` once for each Runtime name. Preserve the account-level
Agent Insight Store.

The managed dataset can be reused for later comparisons. If it is no longer
needed, delete it after both replays are complete:

```bash
agentcore --region "$AWS_REGION" eval dataset delete \
  --id "$CONTINUOUS_INSIGHTS_DATASET_ID"
```

## How It Works

### Step 1: Deploy HR Assistant v1 (`deploy.py`)

Creates an IAM execution role, packages `utils/hr_assistant_agent.py` with ARM64 dependencies, uploads to S3, and creates an AgentCore runtime. The agent code is written to `main.py` inside the deployment zip with entry point `["opentelemetry-instrument", "main.py"]` for OTel tracing.

State is saved to `agent_state_{name}.json` for use by subsequent scripts.

The `--version v2` flag builds an enhanced version that adds an `escalate_to_hr_manager` tool and a more detailed system prompt baked into the code. This is the version used in the target-based A/B test.

### Step 2: Batch Failure Insights evaluator (`failure_insights_evaluator.py`)

Sends a set of failure-mode and successful sessions to the agent, waits for traces to propagate to CloudWatch, then calls `start_batch_evaluation` with the `Builtin.FailureAnalysis` insight evaluator and `Builtin.GoalSuccessRate`. Polls until the job completes and prints the evaluator scores and the failure insights, each with its root causes, suggested fixes, and span-level findings.

```python
dp.start_batch_evaluation(
    batchEvaluationName="HRInsights",
    evaluators=[
        {"evaluatorId": "Builtin.FailureAnalysis"},
        {"evaluatorId": "Builtin.GoalSuccessRate"},
    ],
    dataSourceConfig={
        "cloudWatchLogs": {
            "serviceNames": ["<runtime-name>.DEFAULT"],
            "logGroupNames": ["aws/spans", "/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT"],
            "filterConfig": {"timeRange": {"startTime": "...", "endTime": "..."}},
        }
    },
)
```

`Builtin.FailureAnalysis` is an insight evaluator: like any session-level evaluator it scores each session, and it also groups the failures it finds across sessions into insights, each with root causes, suggested fixes, and the spans where the failures occurred. It is currently the only insight evaluator.

`Builtin.FailureAnalysis` works in three steps:

1. **Detect:** analyzes every span in each session and records a finding for each span where a failure occurred.
2. **Find the cause:** analyzes the full session (system prompt, tool definitions, tool inputs and outputs) to determine why each failure occurred. The cause can be in an earlier span than the failure.
3. **Group:** groups similar failures from all sessions into insights, and similar causes within each insight into root causes.

Results come back in the `insightResults` field of `get_batch_evaluation`:

| Field | What it contains |
|---|---|
| `insightResults[]` | One entry per failure insight: `type` (`FAILURE`), `name`, `description`, `affectedSessionCount`, `rootCauses[]` |
| `rootCauses[]` | `name`, `explanation` (what fails, why, and the impact), `suggestedFix` (what to change, usually the system prompt or tool descriptions), `affectedSessionCount`, `sampleSessions[]` |
| `sampleSessions[]` | `sessionId` and `findings[]` that show the root cause |
| `findings[]` | `targetId` (span ID), `targetType` (`SPAN_ID`), `category`, `description`, `confidence` (0–1) |

Each finding is assigned to one of the following failure category groups (or `other`):

| Category group | What it means |
|---|---|
| Execution errors | Authentication errors, resource not found, service errors, rate limiting, timeouts, resource exhaustion, tool schema or formatting errors |
| Task and instruction errors | The agent does not follow its instructions or does not identify the problem correctly |
| Incorrect actions | The agent chooses the wrong tool, retrieves poor information, or asks for information it does not need |
| Context handling errors | The agent loses or misuses the context of the conversation |
| Hallucination | The agent invents capabilities, parameters, history, or tool outputs, or misunderstands how to use a tool |
| Repetitive behavior | The agent repeats tool calls, requests, or steps without making progress |
| Orchestration and reasoning errors | The agent's reasoning and actions do not match, it deviates from the goal, or it ends the task too early |
| Nonsensical model output | The model returns malformed or meaningless output |
| Configuration mismatch | A tool definition does not match the behavior of the tool |
| Coding-specific failures | Unhandled edge cases and dependency issues in coding tasks |

Each session also receives a score: `1.0` (`Failures Found`) or `0.0` (`No Failures Found`). A higher average FailureAnalysis score is worse: `0.2` means 20% of the sessions had failures. Compare it with `Builtin.GoalSuccessRate` (higher is better) to separate sessions that missed the goal because of a failure from sessions that reached the goal despite one.

A job ends with status `COMPLETED_WITH_ERRORS` when some sessions fail to evaluate (`errorDetails` reports, for example, `1 of 27 sessions failed during batch evaluation.`) or when the service cannot generate the insights. In the second case `insightResults` is not present and `errorDetails` contains `Insight generation failed for the Builtin.FailureAnalysis evaluator.` In both cases the session scores and the other evaluators' results are still returned.

### Data Source

Insights pull from the `aws/spans` CloudWatch log group, which receives OTel span documents from AgentCore Runtime via the `opentelemetry-instrument` entry point. Each session's tool calls, model calls, and errors are captured as spans and correlated by session ID.

The runtime log group (`/aws/bedrock-agentcore/runtimes/...`) must also be included. Without it, the evaluator cannot resolve the log events that spans reference, which produces incomplete results.


The `--generate-traces` flag sends sessions across several failure categories:
- **Unknown employee IDs** (`EMP-999`, `EMP-003`) -> tool returns "not found" errors
- **Unsupported policy topics** (`sabbatical`, `floating_holiday`, `relocation`) -> tool returns error
- **Unknown benefit types** (`gym`, `commuter`, `wellness`) -> tool returns error
- **Unavailable pay periods** (`2019-12`, `2020-03`) -> tool returns "not found" error
- **Invalid date formats** in PTO requests -> agent confusion / multi-turn failure
- **Normal successful sessions** -> a baseline for comparing GoalSuccessRate with FailureAnalysis

### Reading the FailureAnalysis Output

Example output from `python failure_insights_evaluator.py --generate-traces`
(trimmed). The service generates insight names and grouping, so they can vary
between runs over the same sessions.

```
--- Evaluator scores (2 evaluators) ---
  Builtin.GoalSuccessRate   : 0.65  (evaluated: 26)
  Builtin.FailureAnalysis   : 0.7  (evaluated: 27)

--- FailureAnalysis (11 insights) ---

  Insight: Employee Not Found Errors  (3 sessions)
  Description  : Tool errors indicating that a requested employee resource (identified by employee ID)
                 does not exist in the system...

    Root cause   : Invalid Employee ID Backend Lookup Failure  (2 sessions)
    Explanation  : The agent fails when attempting to retrieve employee data using an employee identifier
                   that does not exist in the backend system...
    Suggested fix: Implement upstream validation of employee identifiers before tool invocation to verify
                   the ID exists in the system, and provide users with clear feedback to correct invalid inputs...
      [47f54af1] span 81923a2d5fe1689d  execution-error-resource-not-found (0.9): Tool returned error payload: 'Employee EMP-999 not found.'...

  Insight: Unfounded Tool Constraint Claims  (2 sessions)
  Description  : Agent makes specific claims about tool limitations (e.g., restricted date ranges,
                 unsupported parameters) without any factual basis...

    Root cause   : Hallucinated Tool Constraints Without Invocation  (2 sessions)
    Explanation  : The agent systematically fabricates tool capability boundaries and parameter restrictions
                   without ever invoking the tool to verify actual constraints...
    Suggested fix: Enhance the system prompt with explicit guardrails that prohibit the agent from inferring,
                   assuming, or asserting tool constraints without first invoking the tool...
      [223d8292] span 85f5f89ab3735a65  hallucination-hall-capabilities (0.9): Agent fabricated a specific limitation about the get_pay_stub tool ('only supports pay periods for 2025-12 and 2026-01') without invoking it...
  ...
```

### Chaining Insights into Recommendations

Pass the insights batch evaluation ARN to a recommendation to generate a system prompt that targets the identified failures.

With the Python scripts, run `failure_insights_evaluator.py` first. It ends by printing the `optimize.py` command with its batch evaluation ARN. Passing `--insights-eval-arn` makes Step 5a read that batch evaluation instead of the last 7 days of raw CloudWatch traces. The rest of the workflow (tool description recommendation, bundles, A/B tests) is unchanged.

```bash
python failure_insights_evaluator.py --name HRAssistV1 --generate-traces
python optimize.py --name HRAssistV1 --skip-deploy --insights-eval-arn <batch-evaluation-arn>
```

The ARN must be in the same account and region as the run; `optimize.py` checks this before creating any resources.

```bash
# CLI:
agentcore --json eval recommendation start \
  --name HRSpRecFromInsights \
  --type SYSTEM_PROMPT_RECOMMENDATION \
  --recommendation-config '{"systemPromptRecommendationConfig": {"systemPrompt": {"text": "You are a helpful HR Assistant for Acme Corp..."}, "agentTraces": {"batchEvaluation": {"batchEvaluationArn": "<batch-evaluation-arn>"}}}}'

# Python (DP client):
dp.start_recommendation(
    name="HRSpRecFromInsights",
    type="SYSTEM_PROMPT_RECOMMENDATION",
    recommendationConfig={
        "systemPromptRecommendationConfig": {
            "systemPrompt": {"text": CURRENT_SYSTEM_PROMPT},
            "agentTraces": {"batchEvaluation": {"batchEvaluationArn": INSIGHTS_EVAL_ARN}},
            "evaluationConfig": {
                "evaluators": [{"evaluatorArn": "arn:aws:bedrock-agentcore:::evaluator/Builtin.GoalSuccessRate"}]
            },
        }
    },
)
```

### Step 3: Configuration Bundles (`optimize.py`)

A **Configuration Bundle** is a versioned container for agent configuration keyed by runtime ARN. The agent reads the bundle at invocation time via `BedrockAgentCoreContext.get_config_bundle()`. Changing the system prompt or tool descriptions does not require redeployment.

Each bundle call returns a `bundleId` (stable) and a `versionId` (immutable snapshot). Pass `parentVersionIds` on updates to track lineage and prevent accidental overwrites. Use `commitMessage` on every create and update to document the change.

#### Bundle lifecycle

| Operation | API | When to use |
|-----------|-----|-------------|
| Create | `create_configuration_bundle` | First time; establishes `bundleId` |
| Update | `update_configuration_bundle` | After evaluation; pass `parentVersionIds` to record lineage |
| Read | `get_configuration_bundle` | Verify current config (always returns latest version) |
| Compare | `get_configuration_bundle_version` | Diff two versions; useful for audits and rollback decisions |

**What we create:**
- **Control (C)** -- original system prompt + original tool descriptions
- **Treatment (T1)** -- recommended system prompt + recommended tool descriptions

### Step 4: Batch evaluation

Baseline batch evaluation discovers sessions from CloudWatch, runs them through built-in LLM evaluators, and returns aggregate scores:

| Evaluator | What it measures |
|-----------|------------------|
| **GoalSuccessRate** | Did the agent complete the user's goal? |
| **Helpfulness** | Was the response useful and actionable? |
| **Correctness** | Did the agent give accurate information? |

### Step 5: Optimization Recommendations

AgentCore analyzes production traces and generates:
- **System Prompt Recommendation**: rewrites your system prompt to improve a target metric
- **Tool Description Recommendation**: improves tool descriptions so the agent selects tools more reliably

Recommendations are returned as text and can be applied immediately via configuration bundles. No code changes needed.

### Step 6: Config-Bundle A/B Test

Use configuration bundle routing when the change is purely configuration: a different system prompt, model ID, or tool descriptions. Both variants run on the same runtime with different bundle versions.

**Architecture:**
```
User Request
     |
     v
[gateway] --50%--> [Control Bundle C]   --|
     |                                    |--> [HR runtime v1] --> CloudWatch
     +--50%--> [Treatment Bundle T1] -----|                            |
                                                [Online Eval Config] <-+
                                                        |
                                                [A/B Test Results]
```

The gateway injects the correct bundle reference into each request via W3C baggage headers. The agent reads it at runtime via `BedrockAgentCoreContext.get_config_bundle()`.

**Session stickiness:** Once a session ID is assigned to a variant, all requests with that session ID go to the same variant. New sessions are distributed across variants by weight.

An **online evaluation config** scores sessions automatically as they close. It watches the agent's CloudWatch log group, detects session close (after `sessionTimeoutMinutes` of inactivity), and runs the configured evaluators.

**Results timeline:** Budget 10-15 minutes from your last request: session timeout (2 min) -> evaluation (2-3 min) -> aggregation (~5 min cycle). Poll until `analysisTimestamp` is populated.

### Step 7: Target-Based A/B Test

When the change involves code (new tools, framework upgrade, different agent implementation), use target-based routing. Traffic splits between two separate runtimes, each registered as a gateway target. Each variant needs its own online evaluation config because they have different log groups.

**Architecture:**
```
User --> [gateway] --90%--> [Target HRAgentV1 -> HR runtime v1 (stable)]  --> CloudWatch
               |                                                                    |
               +--10%--> [Target HRAgentV2 -> HR runtime v2 (canary)]   --> CloudWatch
                                                                              |
                                                         [Online Eval v1 + Online Eval v2]
                                                                              |
                                                                    [A/B Test Results]
```

**Phased rollout:** 10% canary -> validate no regressions -> 50% ramp -> gather statistical significance -> 100% cutover -> decommission old runtime.

**`gatewayFilter.targetPaths`** restricts the A/B routing rule to requests matching the control target's path, so only traffic for this test is affected. For the same reason, `optimize.py` sends all canary traffic to `/HRAgentV1/invocations` and lets the gateway split it. Requests sent straight to `/HRAgentV2/invocations` would bypass the split.

`optimize.py` sends 20 sessions to keep the step short. At 90/10 that is about 18 sessions on v1 and 2 on v2: enough to see the routing in the per-variant `n=` counts, not enough for statistical significance. Each variant uses an online evaluation config created for this test instead of the config from the Step 7 test. When the Step 7 config was reused, this step reported the Step 7 results unchanged as its own.

Both A/B steps ignore any analysis whose `analysisTimestamp` is earlier than the last request plus the session timeout, because an analysis computed that early cannot include this run's sessions. The first analysis after that point can still be partial. Online evaluation keeps scoring sessions and the service republishes the analysis, so the console may later show larger `n` values and different percentages than the script printed. Compare the printed `n=` values with the number of sessions sent to see whether the analysis covers all of them. Promotion follows the [Decision Framework](#decision-framework): the treatment bundle is promoted only when at least one evaluator is significantly better and none is significantly worse. An inconclusive result keeps the control unchanged.

## Key Concepts

### From Triage to Optimization

![Recommendations, Configuration Bundles, A/B Testing, Deploy Winner loop](images/ac-optimization.png)

After insights identifies failure patterns, you can feed those findings into the Recommendations API to generate an improved system prompt:

1. Run `Builtin.FailureAnalysis` to identify recurring failure insights and their root causes.
2. Call `start_recommendation` with your current system prompt, pointing it at the same agent traces (or pass the insights batch evaluation ARN directly).
3. Use A/B testing to compare the original and recommended configurations with live traffic.

`agentcore eval recommendation start` implements this flow when `--recommendation-config` sets `agentTraces.batchEvaluation.batchEvaluationArn` to the insights batch evaluation ARN.

### Config-Bundle vs. Target-Based A/B Testing

| | Config-Bundle Routing | Target-Based Routing |
|---|---|---|
| **What changes** | System prompt or config (no code change) | Agent code, tools, model, or framework |
| **Redeployment needed** | No -- config applied at request time | Yes -- new runtime required |
| **Runtimes needed** | One shared runtime | Two separate runtimes |
| **Eval configs needed** | One shared online eval config | One per variant (different log groups) |
| **Best for** | Prompt tuning, config experiments | Code releases, version upgrades |
| **Traffic split** | Typically 50/50 | Typically 90/10 canary |
| **Rollback** | Instant -- update bundle version | runtime still running; shift weights back |
| **Risk** | Very low | Higher -- binary change |

### Phased Rollout (Target-Based)

```
10% canary  ->  validate no regressions (errors, latency, quality drop)
      |
50% ramp    ->  gather statistical significance
      |
100% promote ->  complete cutover; decommission old runtime
```

### Configuration Bundle Hook

The agent reads its system prompt and tool descriptions from the bundle on every model call. This supports live prompt updates and A/B testing without redeployment:

```python
from bedrock_agentcore.runtime import BedrockAgentCoreContext
from strands.hooks.events import BeforeModelCallEvent


def _config_bundle_hook(event: BeforeModelCallEvent) -> None:
    bundle = BedrockAgentCoreContext.get_config_bundle()
    system_prompt = DEFAULT_SYSTEM_PROMPT
    tool_descs = {}
    if bundle:
        system_prompt = bundle.get("system_prompt", DEFAULT_SYSTEM_PROMPT)
        tool_descs = bundle.get("tool_descriptions", {})

    event.agent.system_prompt = system_prompt
    if tool_descs:
        for t in event.agent.tools:
            if t.tool_name in tool_descs:
                t.tool_spec["description"] = tool_descs[t.tool_name]


agent.hooks.add_callback(BeforeModelCallEvent, _config_bundle_hook)
```

This supports testing both prompt changes and tool description improvements in the same A/B experiment.

## Next Steps

- **Add custom evaluators**: Lambda-based evaluators for deterministic policy checks
- **Automate the loop**: Run batch evaluations in CI/CD to catch regressions before deployment
- **Use recommendations iteratively**: Re-run after each traffic batch to compound improvements
- **Multi-metric optimization**: Run separate recommendation jobs for different evaluators, then pick the best result
- **Increase canary exposure**: Use `update_ab_test` to gradually raise treatment weight (10% -> 25% -> 50% -> 100%)
- **Continuous monitoring**: Leave online eval configs enabled in production


## Decision Framework

| A/B Test Result | Action |
|-----------------|--------|
| **Config-bundle T1 wins** | Promote treatment bundle (`update_configuration_bundle`) as new default -- no code deployment |
| **Target-based v2 wins** | Ramp to 50%, then 100% cutover; delete v1 runtime |
| **Regression detected** | Stop A/B test immediately (`update_ab_test(executionStatus="STOPPED")`), investigate |
| **Inconclusive** | Continue sending traffic to accumulate sample size (p < 0.05 threshold) |

## Clean Up

```bash
python cleanup.py --name HRAssistV1
```

Deletes, in order, any A/B tests, online evaluation configs, configuration bundles, gateway tracing delivery, gateway targets and gateway, AgentCore runtime(s), and IAM execution role(s) recorded in `optimize_state_{name}.json` (or `agent_state_{name}.json` if that's the only state file present, covering just the runtime and role). Each deletion is wrapped so a resource that's already gone or was never created is skipped rather than aborting the run -- safe to run after a partial or interrupted `optimize.py`. It does not delete the S3 deployment package or bucket that `deploy.py` creates.

If you ran the [AgentCore CLI Examples](#agentcore-cli-examples) instead, use Step 7's `agentcore eval ab-test`, `agentcore remove all`, and `agentcore deploy` commands in that section -- `cleanup.py` only tears down resources created by the Python scripts.
