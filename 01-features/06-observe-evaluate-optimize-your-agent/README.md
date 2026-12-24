# Observe, Evaluate, and Optimize Your Agent

End-to-end lifecycle management for agents on Amazon Bedrock AgentCore — from
enabling observability infrastructure through advanced monitoring techniques,
automated evaluation, and AI-driven optimization with A/B testing.

## Overview

![Agent development to production loops](AGENT-LOOPS.PNG)

## Before You Start — Enable observability Infrastructure

**CloudWatch Transaction Search must be enabled before any traces appear in CloudWatch
Gen AI observability.** This is a one-time setup per AWS account and region.

### Option 1: AWS CLI

Allow X-Ray to write spans to CloudWatch Logs, then send trace segments there:

```bash
export AWS_REGION=us-east-1   # your Region
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

aws logs put-resource-policy --region "$AWS_REGION" --policy-name TransactionSearchAccess \
  --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"TransactionSearchXRayAccess\",\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"xray.amazonaws.com\"},\"Action\":\"logs:PutLogEvents\",\"Resource\":[\"arn:aws:logs:${AWS_REGION}:${ACCOUNT_ID}:log-group:aws/spans:*\",\"arn:aws:logs:${AWS_REGION}:${ACCOUNT_ID}:log-group:/aws/application-signals/data:*\"],\"Condition\":{\"ArnLike\":{\"aws:SourceArn\":\"arn:aws:xray:${AWS_REGION}:${ACCOUNT_ID}:*\"},\"StringEquals\":{\"aws:SourceAccount\":\"${ACCOUNT_ID}\"}}}]}"

aws xray update-trace-segment-destination --region "$AWS_REGION" --destination CloudWatchLogs

# Status moves from PENDING to ACTIVE in about 10 minutes
aws xray get-trace-segment-destination --region "$AWS_REGION"
```

### Option 2: AWS Console

1. Open [CloudWatch → X-Ray settings → Transaction Search](https://console.aws.amazon.com/cloudwatch/home#xray:settings/transaction-search)
2. Click **Enable Transaction Search**
3. Wait approximately 10 minutes for setup to complete

For detailed steps, see [Enable Transaction Search — AWS Documentation](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/GenAI-observability.html).

---

## Folder Structure

```
06-observe-evaluate-optimize-your-agent/
  observe/         ← Advanced observability techniques
  evaluate/        ← Automated agent evaluation
  optimize/        ← AI-driven optimization with A/B testing
```

---

## observe/ — Advanced observability Techniques

Advanced instrumentation techniques that go beyond the automatic spans captured by ADOT.
Both samples use a **Strands travel agent** (web_search + get_weather tools) as the demo agent,
so you can focus on the observability concept.

| Script | Concept | What It Demonstrates |
|:-------|:--------|:--------------------|
| `custom_span_creation.py` | Custom Spans | Wrap specific operations (tool calls, processing steps) in OTel spans with rich attributes, events, and error status |
| `data_protection.py` | Data Protection | Protect PII via Bedrock Guardrails (model level) and CloudWatch Logs Data Protection policies (log group level) |

### Custom Span Creation

Creates parent spans for sessions and child spans for each tool call, giving precise
visibility into exactly what the agent did and how long each step took:

```
invoke_agent
  └── travel_agent_session        ← custom session span (w/ session.id attribute)
        ├── model_call             ← automatic (ADOT)
        ├── web_search             ← custom span: search.query, results_count, result_urls
        └── get_weather            ← custom span: weather.location, weather.result
```

**Run:**
```bash
pip install -r observe/requirements.txt
cp observe/.env.example observe/.env
# Edit .env with your CloudWatch log group
opentelemetry-instrument python observe/custom_span_creation.py --session-id "demo-001"
```

### Data Protection

Two-layer PII protection for production agents:

- **Layer 1 — Bedrock Guardrails**: Detects and anonymizes PII in model prompts and responses
- **Layer 2 — CloudWatch Logs Data Protection**: Masks PII patterns in CloudWatch log events with `****`

**Run:**
```bash
python observe/data_protection.py          # Creates AWS resources + demonstrates protection
python observe/data_protection.py --cleanup
```

---

## evaluate/ — Automated Agent evaluation

Evaluation approaches across the full evaluation maturity curve:

| Sub-folder | Approach | Description |
|:-----------|:---------|:------------|
| `ground-truth-based-evaluation/` | Ground Truth | Dataset simulation → batch evaluation with ground truth labels |
| `llm-as-a-judge-evaluation/` | LLM as Judge | On-demand and online evaluation using built-in LLM evaluators |
| `custom-code-based-evaluation/` | Custom Code | Lambda-based evaluators with domain-specific business logic |
| `skills-evaluation/` | Agent Skills | Built-in skill selection and instruction-following evaluation |
| `typescript-agents/` | TypeScript Agents | LangGraph.js agent evaluated on-demand, with a dataset, in batch, and online |

All evaluation samples use an **HR Assistant agent** as the demo agent.

### Built-in LLM Evaluators

| Evaluator | What It Measures |
|:----------|:----------------|
| `GoalSuccessRate` | Did the agent complete the user's goal? |
| `Helpfulness` | Was the response useful and actionable? |
| `Correctness` | Did the agent give accurate information? |
| `TrajectoryToolSelectionAccuracy` | Did the agent choose the right tools in the right order? |
| `Faithfulness` | Is the response grounded in retrieved context? |
| `SkillSelectionAccuracy` | Did the agent load the right skill for the request? |
| `SkillInstructionFollowing` | Did the agent follow the loaded skill's required steps? |

---

## optimize/ — AI-Driven Optimization

End-to-end optimization workflow: baseline measurement → AI-generated recommendations →
configuration bundles → A/B testing — all without redeploying code.

```
HR Assistant v1  ──►  Batch Eval  ──►  SP + TD Recs  ──►  Config Bundle A/B
     │                                                             │
     └──────────────── v2 canary (10%) ◄──── Target-Based A/B ───┘
```

**Key capabilities:**
- **Configuration Bundles**: Versioned container for system prompt + tool descriptions. Injected at invocation time — no code changes needed
- **Batch evaluation**: Scores production sessions using built-in LLM evaluators
- **System Prompt Recommendations**: AI-generated rewrites targeting a specific metric
- **Tool Description Recommendations**: Improved tool descriptions for better tool selection
- **Online evaluation**: Automatically scores every session as it closes
- **A/B Testing**: Config-bundle routing (50/50) or target-based routing (10% canary) with sticky session assignment

**Quick start:**
```bash
cd optimize/
pip install -r requirements.txt
python deploy.py --name HRAssistV1
python invoke.py --name HRAssistV1
python optimize.py --name HRAssistV1
```

---

## AgentCore CLI

The AgentCore CLI supports the full evaluate → optimize loop. These samples target **AgentCore CLI v1, version 1.3.0 or a later 1.x release**. Install it:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

The evaluation commands take the deployed Runtime ID, the last part of its ARN. For a Runtime in an AgentCore CLI project, read its `arn` from `agentcore status --json`. For the HR Assistant that `02-evaluate/utils/deploy.py` deploys, read `agent_arn` from `02-evaluate/utils/agent_config.json`.

```bash
export RUNTIME_ID="<runtime-id>"
```

### Run a quick evaluation on a session

```bash
agentcore eval ondemand evaluate \
  --agent "$RUNTIME_ID" \
  --evaluators Builtin.GoalSuccessRate \
  --session-ids <session-id>
```

### Run a batch evaluation across many sessions

```bash
agentcore eval batch-evaluation evaluate \
  --name hr_batch_eval \
  --agent "$RUNTIME_ID" \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness Builtin.Correctness
# The output includes the batch evaluation ID and ARN. Check progress and results:
agentcore eval batch-evaluation get --id <batch-evaluation-id>
```

### Generate AI-driven optimization recommendations

Recommendations read the traces of a completed batch evaluation. The configuration is JSON (inline, `file://<path>`, or `-` for stdin):

```bash
export BATCH_EVALUATION_ARN="<batch-evaluation-arn>"

# System prompt recommendation (optimize for GoalSuccessRate)
cat > sp-recommendation.json <<EOF
{"systemPromptRecommendationConfig": {
  "systemPrompt": {"text": "You are an HR assistant for Acme Corp. Help employees with PTO, policies, benefits, and pay stubs."},
  "agentTraces": {"batchEvaluation": {"batchEvaluationArn": "$BATCH_EVALUATION_ARN"}},
  "evaluationConfig": {"evaluators": [{"evaluatorArn": "arn:aws:bedrock-agentcore:::evaluator/Builtin.GoalSuccessRate"}]}}}
EOF
agentcore eval recommendation start \
  --name hr_sp_recommendation \
  --type SYSTEM_PROMPT_RECOMMENDATION \
  --recommendation-config file://sp-recommendation.json

# Tool description recommendation
cat > td-recommendation.json <<EOF
{"toolDescriptionRecommendationConfig": {
  "toolDescription": {"toolDescriptionText": {"tools": [
    {"toolName": "get_pto_balance", "toolDescription": {"text": "Get the PTO balance for an employee"}},
    {"toolName": "lookup_hr_policy", "toolDescription": {"text": "Look up an HR policy by name"}}]}},
  "agentTraces": {"batchEvaluation": {"batchEvaluationArn": "$BATCH_EVALUATION_ARN"}}}}
EOF
agentcore eval recommendation start \
  --name hr_td_recommendation \
  --type TOOL_DESCRIPTION_RECOMMENDATION \
  --recommendation-config file://td-recommendation.json

# Poll for the result
agentcore eval recommendation get --id <recommendation-id>
```

### Create a custom evaluator

Run `add` commands inside an AgentCore CLI project (see [`03-optimize/README.md`](03-optimize/README.md#step-1-deploy-the-hr-assistant)); `agentcore deploy` creates the resources.

```bash
agentcore add evaluator llm-as-a-judge \
  --name HRResponseQuality \
  --level SESSION \
  --model us.amazon.nova-lite-v1:0 \
  --rating-scale 1-3-simple \
  --instructions "Judge from {context} whether the HR assistant fully resolved the employee's request: 3 for complete resolution, 2 for partial, 1 for unresolved."
```

### Enable online evaluation (continuous monitoring in production)

```bash
# In a project: --agent is the project's Runtime name (agent, in the 03-optimize project)
agentcore add online-eval \
  --name HROnlineEval \
  --agent agent \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness \
  --sampling-rate 100
agentcore deploy

# For a Runtime deployed outside a project, create the config directly
agentcore eval online-eval create \
  --name HROnlineEval \
  --agent "$RUNTIME_ID" \
  --evaluators Builtin.GoalSuccessRate Builtin.Helpfulness \
  --sampling-rate 100
```

> **Warning:** Without `--role-arn`, `eval online-eval create` auto-creates a broad execution role,
> `AgentCoreOnlineEval-<config-name>` (it can, for example, invoke any Lambda function in the account and
> Region), and `eval online-eval delete` does not remove it. Pass your own least-privilege `--role-arn`, or
> delete the role when you're done:
>
> ```bash
> role=AgentCoreOnlineEval-HROnlineEval
> for policy in $(aws iam list-role-policies --role-name "$role" --query PolicyNames --output text); do
>   aws iam delete-role-policy --role-name "$role" --policy-name "$policy"
> done
> aws iam delete-role --role-name "$role"
> ```

See [`03-optimize/README.md`](03-optimize/README.md) for the full optimization workflow including
configuration bundles and A/B testing.

---

## Additional Resources

- [AgentCore observability — Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [View Agent Data in CloudWatch](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-view.html)
- [CloudWatch GenAI observability — User Guide](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/AgentCore-Agents.html)
- [AgentCore evaluation — Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluation.html)
- [Enable Transaction Search](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/GenAI-observability.html)
- [OpenTelemetry GenAI Semantic Conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/)
