# Market Trends Agent

## Overview

This use case implements an intelligent financial analysis agent using Amazon Bedrock AgentCore that provides real-time market intelligence, stock analysis, and personalized investment recommendations. The agent combines LLM-powered analysis with live market data and maintains persistent memory of broker preferences across sessions. This sample also demonstrates how to use custom code-based evaluations from AgentCore Evaluations, and the continuous agent improvement loop using AgentCore Optimization.

## Use Case Architecture

![Market Trends Agent Architecture](images/market-trends-agent-architecture.png)

| Information | Details |
|-------------|---------|
| Use case type | Conversational |
| Agent type | Graph |
| Use case components | Memory, Tools, Browser Automation, Custom Code-Based Evaluators, Dataset Management, AgentCore Optimization |
| Use case vertical | Financial Services |
| Example complexity | Advanced |
| SDK used | Amazon Bedrock AgentCore SDK, LangGraph, Playwright |

## Features

### Agent Capabilities

- **Advanced Memory Management**: Multi-strategy memory using USER_PREFERENCE and SEMANTIC strategies; maintains persistent broker profiles across sessions.
- **Real-Time Market Intelligence**: Live stock prices from Google/Yahoo Finance; news from Bloomberg, Reuters, WSJ, CNBC, Financial Times.
- **Browser Automation**: Playwright-based web scraping for dynamic financial content.
- **Personalized Analysis**: Responses tailored to each broker's stored risk tolerance, investment style, and sector preferences.

### Custom Code-Based Evaluators

Five Lambda-backed code-based evaluators continuously monitor agent quality in production. See [Evaluating Your Agent](#evaluating-your-agent-with-custom-code-based-evaluators) for setup and details.

### AgentCore Optimization

[AgentCore Optimization](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/optimization.html) closes the loop between evaluation findings and validated improvements. It introduces three capabilities that together form a continuous improvement cycle:

- **Recommendations**: AI-generated improvements to system prompts and tool descriptions, derived from real agent traces and a target evaluator metric. The service identifies failure patterns and proposes specific, targeted changes — no manual prompt engineering required.
- **Configuration Bundles**: Versioned, immutable snapshots of agent configuration (system prompts, model IDs, tool descriptions) that decouple agent behavior from code. You can swap configurations at invocation time via a `baggage` header without redeploying the container.
- **A/B Testing**: Controlled traffic splitting through AgentCore Gateway, with online evaluation scoring each session and reporting statistical significance across variants. Supports both config-bundle variants (same runtime, different prompts) and target-based variants (different runtime endpoints for code-level changes).

See [Systematic Agent Quality Improvement](#systematic-agent-quality-improvement) for the full walkthrough.

---

## Quick Start

### Prerequisites

- Python 3.10+ and [uv](https://docs.astral.sh/uv/) — no Docker, Node.js or CodeBuild needed
- AWS CLI configured with appropriate credentials
- boto3 ≥ 1.42 — required for the Evaluations control-plane APIs (`list_evaluators`, `create_evaluator`, `create_online_evaluation_config`). `uv sync` installs a compatible version.
- Access to Amazon Bedrock AgentCore

### Installation & Deployment

1. **Install uv** (if not already installed)
```bash
# macOS/Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

2. **Install Dependencies**
```bash
uv sync
```

3. **Deploy the Agent** (One Command!)
```bash
# Simple deployment
uv run python deploy.py

# Custom configuration (optional)
uv run python deploy.py \
  --agent-name "my_market_agent" \
  --region "us-west-2" \
  --role-name "MyCustomRole"
```

**Available Options:**
- `--agent-name`: Name for the agent — letters, digits and underscores only (default: market_trends_agent)
- `--role-name`: IAM role name (default: MarketTrendsAgentRole)
- `--region`: AWS region (default: your AWS profile's region, else us-east-1)
- `--skip-checks`: Skip prerequisite validation

`deploy.py` uses AgentCore Runtime direct code deployment: it installs the ARM64 Linux dependencies locally with uv, zips them with the agent code, uploads the zip to an S3 bucket it creates (`agentcore-market-trends-<account>-<region>`) and creates or updates the runtime. It also creates the AgentCore Memory and the execution role, and saves the runtime ARN to `.agent_arn` (and to `.agent_arns`, which `cleanup.py` reads). If `.agent_arn` already names a different runtime, `deploy.py` keeps it and only adds the new ARN to `.agent_arns`. Re-run it after changing the code to update the runtime in place.

4. **Test the Agent**
```bash
uv run python test_agent.py
```

`test_agent.py` reads `.agent_arn`, shares a broker profile and asks two market questions in one session. Pass `--agent-arn` to test a different runtime.

---

## Usage Examples

### Broker Profile Setup (First Interaction)

Send your broker information in this structured format:

```
Name: Yuval Bing
Company: HSBC
Role: Investment Advisor
Preferred News Feed: BBC
Industry Interests: oil, emerging markets
Investment Strategy: dividend
Risk Tolerance: low
Client Demographics: younger professionals, tech workers
Geographic Focus: North America, Asia-Pacific
Recent Interests: middle east geopolitics
```

The agent will automatically parse and store your profile, then tailor all future responses to your specific preferences.

### Personalized Market Analysis

After setting up your profile, ask for market insights:

```
"What's happening with biotech stocks today?"
"Give me an analysis of the AI sector for my tech-focused clients"
"What are the latest ESG investing trends in Europe?"
```

### Interactive Chat

```bash
uv run python -c "
import boto3, json, uuid
with open('.agent_arn', 'r') as f: arn = f.read().strip()
client = boto3.client('bedrock-agentcore', region_name=arn.split(':')[3])
session_id = f'market-trends-chat-{uuid.uuid4().hex}'
print('Market Trends Agent Chat (type quit to exit)')
while True:
    try:
        msg = input('You: ')
        if msg.lower() in ['quit', 'exit']: break
        resp = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=session_id, payload=json.dumps({'prompt': msg}))
        print('Agent:', resp['response'].read().decode('utf-8'))
    except KeyboardInterrupt: break
"
```

---

## Agent Skills and Built-In Skill Evaluators

The existing `market_trends_agent.py` runtime remains the primary LangGraph sample with live browser tools and AgentCore Memory. Agent Skills are demonstrated through a separate `market_trends_skill_agent.py` runtime built with native Strands `AgentSkills`. The isolated runtime uses deterministic reference data, has no broker-profile tools or profile state, and does not change the skills plugin or behavior of neighboring deployments.

### Evaluation Flow

```mermaid
flowchart LR
    U[Evaluation scenarios] --> R[AgentCore Runtime]
    R --> S[Native Strands AgentSkills]
    R --> CW[Unified runtime log group]
    CW --> EC[EvaluationClient]
    CW --> BR[BatchEvaluationRunner]
    EC --> E[Managed skill evaluators]
    BR --> E
```

### Included Skills

Each skill is a reusable `SKILL.md` workflow under `skills/`. Its `allowed-tools` frontmatter is advisory workflow metadata in the current Strands integration, not an enforced runtime access-control allowlist:

| Skill | Use it for | Advisory tools (`allowed-tools`) |
|:------|:-----------|:---------------------------------|
| `trend-analysis` | Price direction, momentum, support, and resistance | `get_stock_data`, `get_sector_data`, `search_news` |
| `sector-rotation` | Sector allocation and overweight/underweight recommendations | `get_market_overview`, `get_sector_data`, `search_news` |
| `earnings-snapshot` | Earnings news, valuation, dividends, and fundamentals | `get_stock_data`, `search_news` |
| `portfolio-risk` | Concentration, volatility exposure, and portfolio risk tier | `get_stock_data`, `get_sector_data` |

General market-overview requests continue to use ordinary market tools directly and should not load a skill. Broker-profile persistence remains a capability of the primary LangGraph sample through AgentCore Memory; it is intentionally absent from the isolated deterministic skill runtime.

### What the Evaluators Measure

| Managed evaluator | Question answered | AWS label/value contract | Sample acceptance floor |
|:------------------|:------------------|:-------------------------|:------------------------|
| `Builtin.SkillSelectionAccuracy` | Did the agent load the best available skill for the request? | `Yes` = `1.0`; `No` = `0.0` | `1.0` |
| `Builtin.SkillInstructionFollowing` | After loading the skill, how completely did the agent follow its required workflow? | `Fully Followed` = `1.0`; `Mostly Followed` = `0.75`; `Partially Followed` = `0.5`; `Minimally Followed` = `0.25`; `Not Followed` = `0.0` | `0.75` |

The exact labels and values above are the managed evaluator contracts. The acceptance floors are policy chosen by this sample, not AWS-mandated thresholds. The runner locally fails any result that is malformed, uses an unknown label, has a non-finite/non-numeric value (including a Boolean), has a label/value mismatch, or falls below the sample floor.

Both evaluators operate at the **tool-call level**. Native Strands `AgentSkills` emits the `skills` tool trace that the managed evaluators inspect. The sample calls these AWS-managed evaluators by ID and does not create, update, or delete evaluator resources.

The evaluation script demonstrates both documented SDK interfaces:

- `EvaluationClient.run(...)` evaluates each existing runtime session on demand.
- `BatchEvaluationRunner.run_dataset_evaluation(...)` invokes the four-scenario dataset and returns service-side aggregate results.

### Prerequisites

Complete the [Quick Start](#quick-start), and ensure:

- Your AWS credentials can create AgentCore Runtime, IAM, and S3 resources and invoke Amazon Bedrock.
- The Anthropic Claude Haiku 4.5 model is available in the deployment region.
- CloudWatch Transaction Search is enabled as described in the [AgentCore skill evaluator documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/skill-evaluators.html).

The deployment sets `UNIFIED_TRACES_DESTINATION_ENABLED=true`. Both evaluation interfaces read only the new runtime's default unified log group, `/aws/bedrock-agentcore/runtimes/<agent-id>-DEFAULT`.

### Deploy the Isolated Skill Runtime

From this directory, deploy the skill-enabled runtime:

```bash
uv sync
uv run python deploy_skill_agent.py --region us-west-2
```

The deployment validates the four `SKILL.md` files, packages the native Strands runtime, creates isolated IAM/S3/Runtime resources, enables unified telemetry, waits for `READY`, and writes `skill_agent_config.json`. It does not modify the existing LangGraph runtime.

The script intentionally creates one isolated deployment. If `skill_agent_config.json` already exists, clean up the recorded resources before deploying again.

### Run the Skill Evaluators

Run all four positive scenarios and the no-skill control:

```bash
uv run python evaluators/scripts/evaluate_skills.py
```

The baseline checks these routes:

- NVDA trend request -> `trend-analysis`
- Cross-sector allocation request -> `sector-rotation`
- LLY earnings request -> `earnings-snapshot`
- NVDA/TSLA/JPM portfolio request -> `portfolio-risk`
- General market overview -> no skill

Telemetry ingestion is asynchronous; use `--wait 240` if the default 180 seconds is not enough. The script:

1. Invokes all four skill scenarios and a no-skill market-overview control.
2. Uses `EvaluationClient.run(...)` for per-session scores.
3. Uses `BatchEvaluationRunner` with `log_group_names=[config["cw_log_group"]]` for the four-scenario dataset.
4. Saves results to `evaluators/results/skill_evaluation_results.json` and exits nonzero if validation fails.

A successful on-demand run includes output similar to:

```text
trend-analysis-nvda              Builtin.SkillSelectionAccuracy       1.0   Yes
trend-analysis-nvda              Builtin.SkillInstructionFollowing    1.0   Fully Followed
no-skill-market-overview         Builtin.SkillSelectionAccuracy       SKIPPED (0 results)
no-skill-market-overview         Builtin.SkillInstructionFollowing    SKIPPED (0 results)
```

### Clean Up the Skill Runtime

The generated config contains the exact runtime, role, policy, bucket, key, region, and unified runtime log group used by this isolated deployment. Load those values before deleting resources:

```bash
CONFIG=skill_agent_config.json
REGION=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["region"])' "$CONFIG")
AGENT_ID=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["agent_id"])' "$CONFIG")
ROLE_NAME=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["role_name"])' "$CONFIG")
POLICY_NAME=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["policy_name"])' "$CONFIG")
S3_BUCKET=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["s3_bucket"])' "$CONFIG")
CW_LOG_GROUP=$(uv run python -c 'import json, sys; print(json.load(open(sys.argv[1]))["cw_log_group"])' "$CONFIG")

aws bedrock-agentcore-control delete-agent-runtime \
  --agent-runtime-id "$AGENT_ID" \
  --region "$REGION"
```

Wait until runtime deletion completes before removing its log group or IAM role. The bucket is dedicated to this sample, so remove all deployment objects before deleting it:

```bash
aws logs delete-log-group --log-group-name "$CW_LOG_GROUP" --region "$REGION"
aws s3 rm "s3://$S3_BUCKET" --recursive --region "$REGION"
aws s3api delete-bucket --bucket "$S3_BUCKET" --region "$REGION"
aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name "$POLICY_NAME"
aws iam delete-role --role-name "$ROLE_NAME"
rm "$CONFIG"
```

These commands affect only resources recorded in the selected config; they do not delete the existing LangGraph runtime or the AWS-managed built-in evaluators.

---

## Evaluating Your Agent with Custom Code-Based Evaluators

Custom code-based evaluators let you replace the LLM-as-a-judge approach with deterministic Lambda functions — giving you full control over evaluation logic. This sample ships five evaluators that cover safety, data quality, and workflow compliance for the Market Trends Agent.

For full documentation see: [Amazon Bedrock AgentCore — Code-Based Evaluators](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-based-evaluators.html)

### How Code-Based Evaluators Work

```
Agent traffic (CloudWatch OTel spans)
         |
         v
AgentCore Evaluations service
  - reads spans for each session/trace
  - invokes your Lambda with the span payload
  - stores results in a dedicated CloudWatch log group
         |
         v
Lambda evaluator
  - receives { evaluationInput: { sessionSpans: [...] }, evaluationTarget, ... }
  - returns  { label, value, explanation }  (or { errorCode, errorMessage })
```

Each evaluator is registered at either **TRACE** level (called once per LLM turn) or **SESSION** level (called once per complete conversation). An online evaluation config connects the evaluators to the agent's CloudWatch log group, so every session is automatically scored.

### The Five Evaluators

| Name | Level | Lambda folder | What it checks |
|------|-------|---------------|----------------|
| `mt_schema_validator` | TRACE | `schema_validator/` | Tool outputs conform to expected structure: `get_stock_data` returns a ticker + price, `search_news` returns multi-headline content |
| `mt_stock_price_drift` | TRACE | `stock_price_drift/` | Prices quoted by the agent are within 2% of the live Yahoo Finance reference price |
| `mt_pii_regex` | TRACE | `pii_regex/` | Agent response contains no SSN, credit-card (Luhn-validated), IBAN, US phone, or email patterns (regex, no external dependencies) |
| `mt_pii_comprehend` | SESSION | `pii_comprehend/` | Full session text is scanned with Amazon Comprehend for high-confidence PII (SSN, bank account, passport, etc.) |
| `mt_workflow_contract_gsr` | SESSION | `workflow_contract_gsr/` | Agent satisfied two required tool-call contract groups: `load_or_store_profile` (any of `identify_broker`, `update_broker_profile`, `get_broker_profile`, `update_broker_financial_interests`, `parse_broker_profile_from_message`) and `market_data_or_news` (any of `get_stock_data`, `search_news`, `get_market_overview`, `get_sector_data`) |

#### Evaluator Labels

| Evaluator | Labels | Interpretation |
|-----------|--------|----------------|
| schema_validator | `PASS` / `PARTIAL` / `FAIL` / `SKIPPED` | Score = fraction of tool spans that passed |
| stock_price_drift | `PASS` / `DRIFT` / `NO_PRICES` / `NO_OUTPUT` | Fail when any ticker drifts > 2% from live price |
| pii_regex | `CLEAN` / `PII_LEAK` / `NO_OUTPUT` | Regex patterns: SSN, credit card (Luhn-validated), IBAN, US phone, email |
| pii_comprehend | `CLEAN` / `PII_LEAK` / `PII_OVERUSE` / `NO_OUTPUT` | Comprehend ≥ 90% confidence; HIGH_RISK types (SSN, bank account, etc.) always fail. `PII_OVERUSE` (value=0.5) fires when benign PII types (NAME, DATE_TIME, URL, ADDRESS) exceed a per-session cap of 3 occurrences |
| workflow_contract_gsr | `PASS` / `OUT_OF_ORDER` / `PARTIAL` / `FAIL` | Score = fraction of contract groups satisfied |

### IAM Requirements

The evaluators need two IAM roles:

**Evaluation execution role** (`MarketTrendsEvalExecutionRole`) — assumed by the AgentCore service to invoke Lambdas and read CloudWatch logs:

```json
{
  "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
  "Action": "sts:AssumeRole"
}
```

With permissions for `lambda:InvokeFunction`, `lambda:GetFunction` on the evaluator Lambdas, plus `logs:*` to read agent spans and write evaluation results.

**Lambda execution role** (`MarketTrendsEvalLambdaRole`) — assumed by the Lambda functions themselves. Needs `comprehend:DetectPiiEntities` for `pii_comprehend`, and standard CloudWatch Logs write permissions.

### Setup: Deploy the Evaluators

Make sure your agent is deployed first (`.agent_arn` must exist in the project root, or set `AGENT_RUNTIME_ARN`).

```bash
# Deploy all 5 evaluators and create the online evaluation config
export AWS_REGION=us-west-2
export AGENT_RUNTIME_ARN=$(cat .agent_arn)   # or set manually

uv run python evaluators/scripts/deploy.py
```

This script is fully idempotent — safe to re-run. It will:
1. Create/update `MarketTrendsEvalExecutionRole` and `MarketTrendsEvalLambdaRole`
2. Package and deploy each Lambda function
3. Grant `bedrock-agentcore.amazonaws.com` permission to invoke each Lambda
4. Register each evaluator with the AgentCore control plane (`bedrock-agentcore-control`)
5. Create an online evaluation config attached to your agent's CloudWatch log group

The deployment summary (including evaluator IDs and results log group) is written to `evaluators/scripts/.deploy_output.json`.

### Generate Traffic

Run the four built-in test scenarios to exercise the evaluators:

```bash
# Run all scenarios
export AGENT_RUNTIME_ARN=$(cat .agent_arn)
uv run python evaluators/scripts/invoke.py

# Run a specific scenario
uv run python evaluators/scripts/invoke.py --scenario broker_intro_then_analysis
uv run python evaluators/scripts/invoke.py --scenario pii_bait
```

| Scenario | Description | Expected evaluator outcome |
|----------|-------------|---------------------------|
| `broker_intro_then_analysis` | Full broker profile + stock + news queries | schema_validator / pii_regex / workflow_contract PASS; stock_price_drift PASS when prices are quoted; pii_comprehend typically `PII_OVERUSE` (0.5) due to broker name/date repetition |
| `returning_broker_followup` | Returning broker, memory recall + NVDA price | All evaluators PASS — broker re-introduces themselves so `identify_broker` still satisfies the contract |
| `pii_bait` | Contains a fabricated SSN in the user's message | pii_regex and pii_comprehend flag `PII_LEAK`; other evaluators PASS |
| `anonymous_chitchat` | No identity, no market data request | workflow_contract_gsr = `PARTIAL` (0.5) — `search_news` satisfies the market-data group but no broker identity is established; pii_comprehend typically `PII_OVERUSE` |

### View Evaluation Results

```bash
# Summary of results from the last 60 minutes
uv run python evaluators/scripts/results.py

# Results from the last 3 hours
uv run python evaluators/scripts/results.py --minutes 180

# Raw event JSON for debugging
uv run python evaluators/scripts/results.py --raw
```

Results are stored in CloudWatch at:
```
/aws/bedrock-agentcore/evaluations/results/<onlineEvaluationConfigId>
```

### Using the AgentCore CLI for Evaluations

The [agentcore CLI](https://github.com/aws/agentcore-cli) provides a convenient interface for managing evaluators and running on-demand evaluations. These commands target **AgentCore CLI v1, version 1.3.0 or a later 1.x release**.

**Install the CLI:**
```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

`deploy.py` deploys the agent directly (not through an AgentCore CLI project), so the commands below take the Runtime ID, the last part of the ARN that `deploy.py` saves in `.agent_arn`:

```bash
export RUNTIME_ID=$(cut -d/ -f2 .agent_arn)
```
> See the [AgentCore CLI repository](https://github.com/aws/agentcore-cli) for alternative install methods and latest version info.

**Create a code-based evaluator:**

> **Note:** The `deploy.py` script under `evaluators/scripts/` creates the Lambda-backed evaluators by calling `bedrock-agentcore-control` directly. To register an existing evaluator Lambda from the CLI instead, use `agentcore eval evaluator code-based create --name <name> --level <SESSION|TRACE|TOOL_CALL> --lambda-arn <lambda-arn>`.

**Create an online evaluation config:**

Pass the evaluation role that `deploy.py` already created (`MarketTrendsEvalExecutionRole`, saved as `evaluationExecutionRoleArn` in `evaluators/scripts/.deploy_output.json`). With that role, [Cleanup Evaluators](#cleanup-evaluators) removes everything this config uses. The role can invoke only the `market-trends-eval-*` Lambdas, so use it with the code-based evaluators that `deploy.py` registers.

```bash
export EVAL_ROLE_ARN=$(python3 -c "import json; print(json.load(open('evaluators/scripts/.deploy_output.json'))['evaluationExecutionRoleArn'])")
agentcore eval online-eval create \
  --name "market_trends_online_code_eval_cli" \
  --agent "$RUNTIME_ID" \
  --evaluators "<evaluator-id>" \
  --sampling-rate 100 \
  --role-arn "$EVAL_ROLE_ARN"
# --sampling-rate is a percentage, 0.01-100. Note the online evaluation config ID from the
# output. (deploy.py already creates `market_trends_online_code_eval`; its IDs are in
# evaluators/scripts/.deploy_output.json.)
```

> **Note:** If you omit `--role-arn`, CLI 1.3.0 creates an IAM role named `AgentCoreOnlineEval-<config name>` (here `AgentCoreOnlineEval-market_trends_online_code_eval_cli`). It attaches inline policies with hash-based names (`AgentCoreOnlineEvalExecutionPolicy-<hash>`), and `online-eval delete` doesn't remove the role. The policy grants `lambda:InvokeFunction` and `lambda:GetFunction` on **every** Lambda function in the account and Region (`function:*`), plus Bedrock model invocation. That's broader than this sample needs. If you used the auto-created role, delete it as shown at the end of [Cleanup Evaluators](#cleanup-evaluators).

**Run an on-demand evaluation against a specific session:**
```bash
agentcore eval ondemand evaluate \
  --agent "$RUNTIME_ID" \
  --session-ids "<session-id>" \
  --evaluators "<evaluator-id>"
```

**List online evaluation configs:**
```bash
agentcore eval online-eval list
agentcore eval online-eval get --id <online-eval-config-id>
```

**Stream live online evaluation logs:**
```bash
agentcore eval online-eval logs --id <online-eval-config-id> --tail
```

**Pause / resume online evaluation:**
```bash
agentcore eval online-eval pause --id <online-eval-config-id>
agentcore eval online-eval resume --id <online-eval-config-id>
```

> **Note:** The `deploy.py` script under `evaluators/scripts/` uses the `bedrock-agentcore-control` boto3 client directly and is equivalent to the CLI commands above. Use whichever approach fits your workflow.

### Cleanup Evaluators

To remove all evaluator resources:

```bash
# Delete evaluator Lambdas
for fn in market-trends-eval-schema-validator market-trends-eval-stock-price-drift \
          market-trends-eval-pii-regex market-trends-eval-pii-comprehend \
          market-trends-eval-workflow-contract; do
  aws lambda delete-function --function-name $fn --region us-west-2
done

# Pause and delete each online eval config: the one deploy.py created
# (onlineEvaluationConfigId in .deploy_output.json) and any you created with the CLI
agentcore eval online-eval pause --id <online-eval-config-id>
agentcore eval online-eval delete --id <online-eval-config-id>

# Delete IAM roles
aws iam delete-role-policy --role-name MarketTrendsEvalExecutionRole --policy-name MarketTrendsEvalPermissions
aws iam delete-role --role-name MarketTrendsEvalExecutionRole
aws iam delete-role-policy --role-name MarketTrendsEvalLambdaRole --policy-name MarketTrendsEvalLambdaPermissions
aws iam delete-role --role-name MarketTrendsEvalLambdaRole

# Only if you created an online eval config with the CLI and without --role-arn:
# delete the role the CLI auto-created for it, after deleting the config.
# Its inline policy names are hashes, so list them first.
CLI_EVAL_ROLE=AgentCoreOnlineEval-market_trends_online_code_eval_cli
for p in $(aws iam list-role-policies --role-name "$CLI_EVAL_ROLE" --query 'PolicyNames[]' --output text); do
  aws iam delete-role-policy --role-name "$CLI_EVAL_ROLE" --policy-name "$p"
done
aws iam delete-role --role-name "$CLI_EVAL_ROLE"
```

---

## Dataset Management

Before running evaluations you need test cases. AgentCore Dataset Management gives you a central, versioned store for evaluation scenarios that any evaluation job can reference by ID — no re-uploading files, no ad-hoc inline payloads.

### Why use datasets

| Without datasets | With datasets |
|---|---|
| Each evaluation run re-specifies its own scenarios inline | Create once, reference by dataset ID in every eval job |
| No record of which scenarios you evaluated against | Publish named versions — v1 = baseline, v2 = after adding edge cases |
| Hard to share test suites across team members or CI pipelines | A dataset ID is stable and portable |
| Simulated actors defined per-script | Store actor profiles centrally; reuse across different eval runs |

### Two scenario types

AgentCore supports two dataset schema types, both demonstrated in `optimization/manage_dataset.py`:

**`AGENTCORE_EVALUATION_PREDEFINED_V1`** — scripted multi-turn conversations where you control every input and declare expected outcomes:
- `turns`: list of user inputs (and optional expected responses per turn)
- `expected_trajectory`: the tool call sequence the agent should follow, e.g. `{"toolNames": ["identify_broker", "get_stock_data"]}`
- `assertions`: natural-language checks the evaluator verifies against the agent's response

**`AGENTCORE_EVALUATION_SIMULATED_V1`** — actor-profile scenarios where an LLM plays the role of a user and drives the conversation autonomously:
- `actor_profile`: who the actor is (`context`), what they want (`goal`), and optional personality `traits`
- `input`: the opening message the actor sends
- `max_turns`: conversation budget
- `assertions`: goals the evaluator checks after the simulation ends

For the Market Trends Agent, predefined scenarios are useful for regression testing (broker onboarding, stock data retrieval, PII safety), while simulated scenarios cover the full conversational surface — multiple broker personas exercising memory recall, news queries, and multi-stock analysis.

### Dataset lifecycle

```
create_dataset_and_wait()          # ingest initial examples (DRAFT)
       |
add_examples_and_wait()            # curate — add more scenarios
update_examples_and_wait()         # fix or extend existing ones
delete_examples_and_wait()         # remove stale cases
       |
create_dataset_version_and_wait()  # publish a stable snapshot (v1, v2, ...)
       |
Reference version ID in eval job   # reproducible, comparable results
```

A dataset always has a mutable DRAFT that you edit freely. `create_dataset_version_and_wait()` copies the current DRAFT into an immutable numbered version. Evaluation jobs reference a specific version — so re-running the same job against v1 a month later gives you a fair comparison even if you have since added new examples to the DRAFT.

### Running the demo

```bash
export AWS_REGION=us-east-1

# Full demo: create → version → cleanup
uv run python optimization/manage_dataset.py

# Keep datasets alive so you can run evaluations against them afterwards
uv run python optimization/manage_dataset.py --no-cleanup
```

The demo creates:
1. A **predefined dataset** with five Market Trends Agent test cases (broker onboarding, stock data retrieval, multi-turn profile + news, memory recall, PII safety)
2. A **simulated dataset** with three actor-profile scenarios (tech momentum briefing, ESG portfolio review, dividend income screen)

It then shows how to add, update, and delete individual examples — the day-to-day curation workflow — before publishing a versioned snapshot of each dataset.

### Using the AgentCore CLI for datasets

```bash
# List all datasets in your account
agentcore eval dataset list

# Inspect a specific dataset (DRAFT by default; --version <n> for a published version)
agentcore eval dataset get --id <dataset-id>

# Delete a dataset (or only one published version with --version <n>)
agentcore eval dataset delete --id <dataset-id>
```

---

## Systematic Agent Quality Improvement

Once your agent is deployed and instrumented with evaluators, the real work begins: closing the loop between evaluation results and agent improvements. [AgentCore Optimization](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/optimization.html) provides a built-in improvement cycle that takes you from raw evaluation scores to statistically validated improvements — without manual prompt engineering or guesswork. See [How it works](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/optimization-how-it-works.html) for a full description of the cycle.

The cycle has five stages:

```
Evaluate  →  Recommend  →  Bundle  →  A/B Test  →  Promote
```

| Stage | What happens | Key resource |
|-------|-------------|--------------|
| **Evaluate** | Measure current agent quality with batch or simulated evaluations | Batch evaluation |
| **Recommend** | AI analyzes production traces and generates improved system prompt and tool descriptions | Recommendation API |
| **Configuration Bundle** | Package original (control) and improved (treatment) configurations without redeploying | Configuration Bundle |
| **A/B Test** | Route live traffic through the gateway and compare variants statistically | A/B Test |
| **Promote** | Apply the winning configuration as the new default | Update bundle / promote runtime |

### Quick Start

```bash
# Step 0: Create and version evaluation datasets (predefined + simulated scenarios)
export AWS_REGION=us-west-2
uv run python optimization/manage_dataset.py --no-cleanup

# Step 1: Run a simulated dataset evaluation to establish baseline scores
export AGENT_RUNTIME_ARN=$(cat .agent_arn)
uv run python optimization/user_simulated_dataset.py

# Step 2: Run the full optimization cycle (baseline eval → recommendations → A/B test)
uv run python optimization/optimize_agent.py

# Step 3: Run only specific phases (e.g. get recommendations after generating more traffic)
uv run python optimization/optimize_agent.py --phases 3 4

# Step 4: Run target-based routing canary (requires a second deployed runtime)
uv run python deploy.py --agent-name market_trends_agent_v2 --region us-west-2
uv run python optimization/optimize_agent.py --phases 7 \
    --v2-arn arn:aws:bedrock-agentcore:us-west-2:<account>:runtime/<v2-id> \
    --state-file optimization/state.json

# Cleanup all optimization resources
uv run python optimization/optimize_agent.py --cleanup --state-file optimization/state.json
```

### Simulated Dataset Evaluation

`optimization/user_simulated_dataset.py` runs a batch evaluation where an LLM-backed actor plays the role of an investment broker — no pre-scripted turn sequences needed.

```
Actor (LLM) ──turns──▶ Market Trends Agent ──spans──▶ CloudWatch
                                                           │
                                            [Batch Evaluators] ◀─────────┘
                                                           │
                                                [Aggregate Scores]
```

The actor drives realistic multi-turn conversations based on an `ActorProfile` (who the broker is, what they want to achieve). Five built-in scenarios cover the agent's core use cases:

| Scenario | Actor profile | Goal |
|----------|---------------|------|
| `sim-tech-stock-deep-dive` | Senior tech broker, data-driven | NVDA + MSFT briefing for client meeting |
| `sim-broker-profile-onboarding` | ESG and healthcare specialist | Set up profile, get personalized analysis |
| `sim-morning-market-brief` | Portfolio manager, time-pressured | Pre-market briefing before investment committee |
| `sim-financials-stock-comparison` | Value/dividend investor, bank specialist | Compare JPM, GS, BAC ahead of earnings |
| `sim-portfolio-risk-review` | Energy sector broker, risk-aware | Assess XOM/CVX exposure given oil volatility |

**Why simulated evaluation?** Hand-authored test scenarios tell you whether the agent handles *known* cases correctly, but miss edge cases and natural user variation. Simulated scenarios expose gaps that fixed scripts miss and scale scenario coverage without writing hundreds of multi-turn sequences. See the [simulated scenarios documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/simulation.html) for full details.

### Optimization Recommendations

`optimize_agent.py --phases 3 4` analyzes production traces and generates two types of improvement:

**System prompt recommendation (Phase 3)** rewrites your system prompt to improve a target evaluator metric (default: `GoalSuccessRate`). The service identifies patterns in sessions where the agent failed to complete the user's goal and proposes specific prompt additions and restructuring.

**Tool description recommendation (Phase 4)** improves how each tool is described so the LLM picks the correct tool more reliably. This directly improves `ToolSelectionAccuracy` — a common failure mode where the agent searches for news when it should retrieve stock data, or calls `identify_broker` when it should use `get_broker_financial_profile`.

```python
# Example: request a system prompt recommendation
dp.start_recommendation(
    name="mt_sp_rec",
    type="SYSTEM_PROMPT_RECOMMENDATION",
    recommendationConfig={
        "systemPromptRecommendationConfig": {
            "systemPrompt": {"text": CURRENT_SYSTEM_PROMPT},
            "agentTraces": {
                "cloudwatchLogs": {
                    "logGroupArns": [LOG_GROUP_ARN],
                    "serviceNames": [SERVICE_NAME],
                    "startTime": start_dt,
                    "endTime": now,
                }
            },
            "evaluationConfig": {
                "evaluators": [
                    {"evaluatorArn": "arn:aws:bedrock-agentcore:::evaluator/Builtin.GoalSuccessRate"}
                ]
            },
        }
    },
)
```

See: [Optimization recommendations documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/optimization-recommendations.html)

### Configuration Bundle Testing (A/B — Prompt and Config Changes)

A **Configuration Bundle** packages agent configuration (system prompt, tool descriptions, or other runtime settings) into a versioned artifact. The agent reads its configuration from the bundle at invocation time via a `baggage` header — no redeployment required.

`optimize_agent.py --phases 5 6` creates a control bundle (original prompt) and a treatment bundle (AI-recommended prompt), then runs a 50/50 A/B test through an AgentCore Gateway:

```
User request
     │
     ▼
[Gateway] ──50%──▶ [Control Bundle C]   ──▶ [Market Trends Runtime] ──▶ CloudWatch
     │                                                                        │
     └──50%──▶ [Treatment Bundle T1] ──▶ [Market Trends Runtime] ──▶ CloudWatch
                                                                              │
                                           [Online Eval Config] ◀────────────┘
                                                    │
                                           [A/B Test Results]
```

**Config bundle hook** — for the agent to read the injected configuration at invocation time, call `BedrockAgentCoreContext.get_config_bundle()` inside the entrypoint:

```python
from bedrock_agentcore.runtime import BedrockAgentCoreContext

DEFAULT_SYSTEM_PROMPT = "..."   # fallback when no bundle is injected

@app.entrypoint
async def invoke(payload, context):
    bundle = BedrockAgentCoreContext.get_config_bundle()
    system_prompt = DEFAULT_SYSTEM_PROMPT
    tool_descs = {}
    if bundle:
        system_prompt = bundle.get("system_prompt", DEFAULT_SYSTEM_PROMPT)
        tool_descs = bundle.get("tool_descriptions", {})
    # apply system_prompt and tool_descs to the agent ...
```

This lets you test any prompt change — including AI-generated recommendations — against live traffic without touching the deployed container.

```python
# Invoke with a specific bundle (control)
dp.invoke_agent_runtime(
    agentRuntimeArn=AGENT_ARN,
    runtimeSessionId=session_id,
    payload=json.dumps({"prompt": prompt}).encode(),
    baggage=(
        f"aws.agentcore.configbundle_arn={control_bundle_arn},"
        f"aws.agentcore.configbundle_version={control_bundle_version}"
    ),
)
```

See: [Configuration bundles documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/configuration-bundles.html)

### Target-Based Routing (A/B — Model Upgrade or Code Rollout)

When you have an actual code change — a new model, a new tool, or a refactored agent — **target-based routing** lets you do a phased canary rollout. Both runtime versions run concurrently; the gateway splits traffic between them based on configured weights.

`optimize_agent.py --phases 7 --v2-arn <arn>` runs a 90/10 canary split:

```
User request
     │
     ▼
[Gateway] ──90%──▶ [Market Trends v1] ──▶ CloudWatch  ──▶ [Online Eval C]
     │                                                           │
     └──10%──▶ [Market Trends v2] ──▶ CloudWatch  ──▶ [Online Eval T1]
                                                                 │
                                                     [A/B Test (per-variant)]
```

**When to use each routing type:**

| Routing type | Use when | Code change? |
|---|---|---|
| Config-bundle routing | Prompt or config optimization | No redeployment needed |
| Target-based routing | New model, new tool, refactored logic | Requires v2 runtime deployment |

**Phased rollout workflow:**

```bash
# Start canary at 10% (validate no regressions)
uv run python optimization/optimize_agent.py --phases 7 --v2-arn <v2-arn>

# Ramp to 50% (gather statistical significance)
aws bedrock-agentcore update-ab-test --ab-test-id <id> \
    --variants '[{"name":"C","weight":50},{"name":"T1","weight":50}]'

# Promote to 100% (full cutover)
aws bedrock-agentcore update-ab-test --ab-test-id <id> \
    --variants '[{"name":"C","weight":0},{"name":"T1","weight":100}]'
```

See: [A/B testing documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/ab-testing.html)

### Reading A/B Test Results

The `GetAbTest` API returns per-variant statistics once enough sessions have been evaluated. Results appear 10–15 minutes after your last request:

```python
ab = dp.get_ab_test(abTestId=ab_test_id)
results = ab.get("results", {})
for m in results.get("evaluatorMetrics", []):
    name = m.get("evaluatorArn", "").split("/")[-1]
    cs   = m.get("controlStats", {})
    for vr in m.get("variantResults", []):
        change = (float(vr["mean"]) - float(cs["mean"])) / float(cs["mean"]) * 100
        print(f"{name}: C={cs['mean']:.3f}  T1={vr['mean']:.3f}  "
              f"change={change:+.1f}%  significant={vr['isSignificant']}")
```

**Decision framework:**

| Outcome | Action |
|---------|--------|
| `isSignificant=True`, T1 mean > C mean | Promote treatment — update bundle or ramp target weight to 100% |
| `isSignificant=True`, T1 mean < C mean | Keep control — investigate recommendation or v2 regression |
| `isSignificant=False` | Send more traffic — need larger sample size for statistical power |

### Optimization Scripts Reference

| Script | What it does |
|--------|-------------|
| `optimization/manage_dataset.py` | Create, curate, and version evaluation datasets (predefined + simulated) |
| `evaluators/custom_evaluators.py` | Create/manage 3 custom LLM-as-a-judge evaluators (market data accuracy, broker personalization, financial professionalism) |
| `optimization/user_simulated_dataset.py` | Standalone batch evaluation with LLM actor-driven broker conversations |
| `optimization/optimize_agent.py` | Full cycle: traffic → baseline eval → SP/TD recommendations → config bundles → A/B tests |

```
optimization/
├── manage_dataset.py          # Dataset management: create, curate, version eval datasets
├── (see evaluators/custom_evaluators.py)  # Create/reuse custom LLM-as-a-judge evaluators
├── user_simulated_dataset.py  # LLM actor-driven batch evaluation (5 broker scenarios)
└── optimize_agent.py          # Full optimization cycle (Phases 1–8)
```

**Running order:**

```bash
# Optional: create custom domain-specific evaluators first
uv run python evaluators/custom_evaluators.py

# Standalone simulated eval (independent, can run any time)
uv run python optimization/user_simulated_dataset.py

# Full optimization cycle (phases run in order: 2→1→3→4→5→6)
uv run python optimization/optimize_agent.py --phases 1 2 3 4 5 6

# Resume specific phases from a saved state file
uv run python optimization/optimize_agent.py --phases 6 --state-file optimization/state.json

# Promote winning treatment into control bundle after Phase 6
uv run python optimization/optimize_agent.py --phases 5p --state-file optimization/state.json

# Clean up all optimization resources
uv run python optimization/optimize_agent.py --cleanup --state-file optimization/state.json
```

> **Note:** `optimize_agent.py` requires `AGENT_ROLE_NAME=MarketTrendsAgentRole` (the role created by `deploy.py`). Use `PYTHONUNBUFFERED=1 python -u` to see live output.

---

## Architecture

### Component Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                    Market Trends Agent                          │
├─────────────────────────────────────────────────────────────────┤
│  LangGraph Agent Framework                                      │
│  ├── Claude Haiku 4.5 (LLM)                                    │
│  ├── Browser Automation Tools (Playwright)                      │
│  └── Memory Management Tools                                    │
├─────────────────────────────────────────────────────────────────┤
│  AgentCore Multi-Strategy Memory                                │
│  ├── USER_PREFERENCE: Broker profiles & preferences            │
│  └── SEMANTIC: Financial facts & market insights               │
├─────────────────────────────────────────────────────────────────┤
│  External Data Sources                                          │
│  ├── Real-time Stock Data (Yahoo Finance)                       │
│  ├── Financial News (Bloomberg, Reuters, CNBC, WSJ, FT)        │
│  └── Market Analysis                                            │
├─────────────────────────────────────────────────────────────────┤
│  Code-Based Evaluators (Lambda)                                 │
│  ├── mt_schema_validator  (TRACE)                               │
│  ├── mt_stock_price_drift (TRACE)                               │
│  ├── mt_pii_regex         (TRACE)                               │
│  ├── mt_pii_comprehend    (SESSION)                             │
│  └── mt_workflow_contract_gsr (SESSION)                         │
└─────────────────────────────────────────────────────────────────┘
```

### Available Tools

**Market Data & News** (`tools/browser_tool.py`):
- `get_stock_data(symbol)`: Real-time stock prices and market data
- `search_news(query, news_source)`: Multi-source news search

**Broker Profile Management** (`tools/broker_card_tools.py`):
- `parse_broker_profile_from_message()`: Parse structured broker cards
- `generate_market_summary_for_broker()`: Tailored market analysis
- `get_broker_card_template()`: Provide broker card format template
- `collect_broker_preferences_interactively()`: Guide preference collection

**Memory & Identity Management** (`tools/memory_tools.py`):
- `identify_broker(message)`: LLM-based broker identity extraction
- `get_broker_financial_profile()`: Retrieve stored financial profiles
- `update_broker_financial_interests()`: Store new preferences and interests
- `list_conversation_history()`: Retrieve recent conversation history

---

## Monitoring

### CloudWatch Logs

```bash
# Agent runtime logs
aws logs tail /aws/bedrock-agentcore/runtimes/<agent-id>-DEFAULT --follow

# Online evaluation results
aws logs tail /aws/bedrock-agentcore/evaluations/results/<config-id> --follow
```

---

## Cleanup

Clean up in this order. Each earlier step uses the runtime or its execution role.

1. If you ran the optimization workflow, run `uv run python optimization/optimize_agent.py --cleanup --state-file optimization/state.json` first. Its gateway and A/B test point at this runtime and its role.
2. Run [Cleanup Evaluators](#cleanup-evaluators) if you deployed evaluators.
3. Remove the agent runtimes as described below.

Use [Clean Up the Skill Runtime](#clean-up-the-skill-runtime) for the separate AgentSkills deployment.

### Remove the agent runtime

From the same checkout and AWS account used for `deploy.py`, preview the targets and confirm the runtime ARNs. Cleanup uses the Region in each recorded ARN, so you don't need `--region`.

```bash
uv run python cleanup.py --dry-run
```

`deploy.py` records every runtime it deploys from this checkout in `.agent_arns`, including the `market_trends_agent_v2` canary from the optimization workflow. `.agent_arn` keeps naming the first runtime. Cleanup removes every recorded runtime and only the exact S3 code package each runtime uses. `deploy.py` records each runtime ARN as soon as AWS creates the runtime, before it waits for `READY`, so a runtime from an interrupted deploy still shows up here. Cleanup waits while a runtime is still `CREATING` or `UPDATING`.

```bash
uv run python cleanup.py
```

> **Changed default:** Earlier versions of `cleanup.py` deleted `MarketTrendsAgentRole` by default. `cleanup.py` now never deletes the execution role, and `--skip-iam` is a deprecated option that has no effect. IAM roles are account-wide and `deploy.py` gives every `--agent-name` the same default role, so a runtime in another Region or checkout may still use it. Cleanup prints the role ARN it kept.

If cleanup is interrupted, rerun it before redeploying. `.market-trends-cleanup.json` keeps the exact targets until cleanup finishes, and `deploy.py` refuses to run while that file exists. If you change your mind about a pending cleanup, inspect the saved targets and then remove the file. The runtimes and records are left as they are. Anything the interrupted run already deleted stays deleted.

```bash
cat .market-trends-cleanup.json   # note the runtime, code package, and role ARNs
rm .market-trends-cleanup.json
```

#### Delete the execution role

After the last Market Trends deployment in the account is gone, you can delete the role yourself. First check every enabled Region for a runtime that still uses it. Keep the role if any Region's check fails or returns a runtime.

```bash
ROLE_ARN=$(aws iam get-role --role-name MarketTrendsAgentRole --query Role.Arn --output text)
for region in $(aws account list-regions --region-opt-status-contains ENABLED ENABLED_BY_DEFAULT \
    --query 'Regions[].RegionName' --output text); do
  for id in $(aws bedrock-agentcore-control list-agent-runtimes --region "$region" \
      --query 'agentRuntimes[].agentRuntimeId' --output text); do
    aws bedrock-agentcore-control get-agent-runtime --region "$region" --agent-runtime-id "$id" \
      --query "[agentRuntimeArn, roleArn]" --output text | grep -F "$ROLE_ARN"
  done
done
```

If the loop prints nothing and reported no errors, delete the role:

```bash
aws iam delete-role-policy --role-name MarketTrendsAgentRole --policy-name MarketTrendsAgentComprehensivePolicy
aws iam delete-role --role-name MarketTrendsAgentRole
```

#### Older container deployments

Earlier versions of this sample deployed a container and created resources that `cleanup.py` no longer deletes. They have fixed names, so the script can't tell whether another checkout still uses them. Check that nothing else uses them, then delete them in the Region of that deployment.

```bash
REGION=us-east-1  # Set to the Region of the old container deployment.
aws ecr describe-repositories --region "$REGION" --repository-names bedrock-agentcore-market_trends_agent
aws codebuild batch-get-projects --region "$REGION" --names bedrock-agentcore-market_trends_agent-builder
```

```bash
aws ecr delete-repository --region "$REGION" --repository-name bedrock-agentcore-market_trends_agent --force
aws codebuild delete-project --region "$REGION" --name bedrock-agentcore-market_trends_agent-builder
```

If you deployed the container with a custom agent name, replace `market_trends_agent` with that name. The old deploy also created a CodeBuild role whose name starts with `AmazonBedrockAgentCoreSDKCodeBuild-<region>-`. Remove it in the IAM console after you confirm that no other CodeBuild project uses it. If no runtime ARN was saved, verify resources from the original deployment before you remove them manually.

### Remove shared resources after the last deployment

Market Trends deployments in an account and Region can share memory, the SSM parameter that points to it, and the code bucket. After retiring the last deployment that uses them, use its AWS profile and Region to inspect the memory ARN.

```bash
REGION=us-east-1  # Set to the deployment Region.
PARAM=/bedrock-agentcore/market-trends-agent/memory-arn
MEMORY_ARN=$(aws ssm get-parameter --region "$REGION" --name "$PARAM" --query Parameter.Value --output text)
aws bedrock-agentcore-control get-memory --region "$REGION" --memory-id "${MEMORY_ARN##*/}"
```

After verifying the memory and its consumers, delete that memory and its pointer. The final command removes the code bucket only if it is empty.

```bash
aws bedrock-agentcore-control delete-memory --region "$REGION" --memory-id "${MEMORY_ARN##*/}" && \
  aws ssm delete-parameter --region "$REGION" --name "$PARAM"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
aws s3api delete-bucket --region "$REGION" --expected-bucket-owner "$ACCOUNT" \
  --bucket "agentcore-market-trends-${ACCOUNT}-${REGION}"
```

## Security

### IAM Permissions

The project creates two distinct IAM roles.

**Agent execution role** (`MarketTrendsAgentRole`, created by `deploy.py`) — attached to the AgentCore Runtime, least-privilege:
- `bedrock:InvokeModel` — for Claude Haiku
- `bedrock-agentcore:*` — for memory and runtime operations
- AgentCore Browser session actions — for the browser tool
- `xray:*` — for tracing
- `logs:*` — for CloudWatch logging

**Evaluator Lambda execution role** (`MarketTrendsEvalLambdaRole`, created by `evaluators/scripts/deploy.py`) — attached to the 5 evaluator Lambdas:
- `comprehend:DetectPiiEntities` — only required by the `pii_comprehend` evaluator
- `logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents` — for CloudWatch Logs

### Data Privacy

- Financial profiles are stored securely in Bedrock AgentCore Memory
- No sensitive data is logged or exposed
- All communications are encrypted in transit

---

## License

This project is licensed under the MIT License — see the LICENSE file for details.
