# Dataset Generation from Agent Traces

Build an evaluation dataset from sessions your agent has already produced. Dataset generation reads the HR Assistant's traces from CloudWatch Logs, a batch evaluation, or an online evaluation, selects the sessions you want, and writes them as examples to an AgentCore dataset. The examples land in the dataset's DRAFT, ready to review, publish, and evaluate against (see [`../dataset-management/`](../dataset-management/)).

> [!NOTE]
> This is sample code, for non-production usage. You should work with your security and legal teams to meet your organizational security, regulatory and compliance requirements before deployment.

## What You'll Learn

| Concept | Description |
|---|---|
| **Trace sources** | Generate from CloudWatch Logs, a completed batch evaluation, or an online evaluation config |
| **Session selection** | Pick sessions by ID, by span attributes, by number of turns, or by evaluation scores |
| **FIXED and DYNAMIC scenarios** | Keep the recorded turns, or write a simulated scenario with an actor profile |
| **Copied ground truth** | Copy the agent's response and tool calls into `expected_response` and `expected_trajectory`, optionally only from sessions that scored well |
| **Redaction** | Mask email addresses, account numbers, and other sensitive values before examples are written |
| **Provenance** | Trace every example back to the session it came from through `metadata.source.session_id` |

## Why Generate from Traces?

Writing examples by hand takes time, and real users ask things you did not plan for. Generating from traces lets you:

- **Start from real behavior**: turn production conversations into test cases without copying them by hand
- **Target failures**: select the sessions an evaluator scored as failures and fix them first
- **Keep up with traffic**: generate again from new sessions after each release
- **Trace every example**: each example records the session it came from

There are three ways to build a dataset in this folder:

| Folder | How the dataset is built |
|---|---|
| [`dataset-management/`](../dataset-management/) | Write the examples yourself |
| [`dataset-construction/`](../dataset-construction/) | Simulate conversations with an LLM actor |
| `dataset-generation/` (this sample) | Generate examples from sessions the agent already produced |

## How Dataset Generation Works

```
HR Assistant sessions ──► CloudWatch Logs (aws/spans + runtime log group)
                                  │
          ┌───────────────────────┼─────────────────────────┐
          │                       │                         │
  cloudWatchLogs          batchEvaluation           onlineEvaluation
  (spans, time window)    (sessions + scores)       (sessions + scores, time window)
          │                       │                         │
          └───────────────────────┼─────────────────────────┘
                                  ▼
                StartDatasetGeneration (selection, sampling,
                ground truth, redaction)
                                  │
                                  ▼
                   dataset DRAFT ──► publish ──► version 1 (immutable)
```

`StartDatasetGeneration` is asynchronous: it returns a `generationId`, and `GetDatasetGeneration` reports the status and counters. Each generation reads one source:

| Source | What it reads | Selection options |
|---|---|---|
| `cloudWatchLogs` | The agent's spans for one service name and a time window (default: the last 7 days) | Session or trace IDs, span attributes, turn count |
| `batchEvaluation` | The sessions a completed batch evaluation scored | The same, plus evaluator scores |
| `onlineEvaluation` | The sessions an online evaluation config scored in a time window | The same, plus evaluator scores |

Every generation also makes these choices:

| Option | What it does |
|---|---|
| `selection.identifiers` | Up to 25 `sessionIds` or `traceIds`. Cannot be combined with `filters` |
| `selection.filters.attributeFilters` | Match span attributes. Keys start with `attributes.` or `resource.attributes.`, for example `attributes.gen_ai.tool.name` |
| `selection.filters.turnCount` | Keep sessions with `min` to `max` user turns (1–100) |
| `selection.filters.evaluatorFilters` | Match evaluation scores, for example `Builtin.GoalSuccessRate` Equals `No` (evaluation sources only) |
| `sampling.maxScenarios` | The most examples one generation writes (1–1,000, default 100) |
| `scenarioType` | `FIXED` keeps the recorded turns. `DYNAMIC` (the default) writes the first input and an actor profile |
| `groundTruth.fields` | Copy `expected_response` and `expected_trajectory` from the session (`FIXED` only) |
| `groundTruth.qualityFilters` | Copy ground truth only from sessions whose scores match (evaluation sources only) |
| `redactionConfiguration` | Mask managed identifiers (such as `EMAIL_ADDRESS`) and up to 10 custom regular expressions. Set it on every generation: it applies only to the examples that generation writes |

## Setup

### 1. Deploy the HR Assistant Agent

The HR Assistant is shared across all evaluation tutorials. Deploy it once from `../../utils/`:

```bash
cd ../../utils
pip install -r requirements.txt
python deploy.py
```

This writes `../../utils/agent_config.json`, which `generate_datasets.py` reads automatically.

### 2. Prerequisites

- Python 3.12+
- [CloudWatch Transaction Search](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html) enabled in the account and region, so spans are written to `aws/spans`
- Permissions for: `bedrock-agentcore:*`, `bedrock-agentcore-control:*`, `logs:StartQuery`, `logs:GetQueryResults`, `logs:FilterLogEvents`, and, for Part D, `iam:CreateRole`, `iam:PutRolePolicy`, `iam:PassRole`, `iam:DeleteRolePolicy`, `iam:DeleteRole`

> **Note:** Dataset generation queries CloudWatch Logs with your credentials. Without `logs:StartQuery` and `logs:GetQueryResults` on the agent's log groups, `StartDatasetGeneration` is rejected with an access error.

### 3. Run Dataset Generation

```bash
pip install -r requirements.txt
python generate_datasets.py
```

The full run takes about 25–40 minutes, most of it in Part D waiting for online evaluation scores. With `--skip-online` it takes about 10 minutes.

Optional flags:

```bash
# Skip Part D (online evaluation source), which waits 15-30 minutes for online scores
python generate_datasets.py --skip-online

# Keep the datasets, batch evaluation, and online evaluation config
python generate_datasets.py --keep

# Use a specific region
python generate_datasets.py --region us-west-2

# Point to a custom agent config
python generate_datasets.py --config /path/to/agent_config.json
```

## What the Script Does

| Part | Steps | What it demonstrates |
|---|---|---|
| **A — Sessions and datasets** | 1–3 | Create eight HR Assistant sessions, wait for their spans, and create two empty datasets |
| **B — CloudWatch Logs source** | 4–6 | Listed session IDs with copied ground truth and redaction; attribute and turn-count filters; DYNAMIC scenarios |
| **C — Batch evaluation source** | 7–9 | Score the sessions with `Builtin.GoalSuccessRate`, generate from the failures, and copy ground truth only from the passes |
| **D — Online evaluation source** | 10–12 | Create an online evaluation config, wait for it to score two new sessions, and generate from the sessions it scored |
| **E — Inspect and publish** | 13–14 | List each example with the session it came from, and publish each DRAFT as version 1 |
| **F — Cleanup** | 15 | Delete the datasets, batch evaluation, online evaluation config, and its IAM role |

### Sessions

| Scenario | Turns | Why it's there |
|---|---|---|
| `pto-balance` | 1 | A request the agent handles with one tool call |
| `pay-stub` | 1 | Includes an email address for the redaction step |
| `remote-work-policy` | 1 | A policy lookup |
| `dental-benefits` | 1 | A benefits lookup |
| `pay-raise` | 1 | An action the agent has no tool for. `Builtin.GoalSuccessRate` scores it `No`, so Part C has a failure to select |
| `direct-deposit-change` | 1 | Includes an account and routing number for the redaction step |
| `pto-planning` | 3 | Checks the balance and submits a PTO request |
| `new-employee-onboarding` | 2 | Two policy and benefits questions |

### Part B — CloudWatch Logs source

Step 4 lists the single-turn sessions by ID, keeps their recorded turns, copies ground truth, and masks the email address and account number:

```python
data.start_dataset_generation(
    datasetId=dataset_id,
    name="listed_sessions",
    scenarioType="FIXED",
    source={
        "traceGeneration": {
            "sourceConfig": {
                "cloudWatchLogs": {
                    "serviceNames": ["hr_assistant_<suffix>.DEFAULT"],
                    "logGroupNames": ["aws/spans", "/aws/bedrock-agentcore/runtimes/<agent-id>-DEFAULT"],
                    "startTime": run_started_at,
                    "endTime": now,
                }
            },
            "selection": {"identifiers": {"sessionIds": [...]}},
            "groundTruth": {"fields": ["expected_response", "expected_trajectory"]},
            "redactionConfiguration": {
                "identifiers": ["EMAIL_ADDRESS"],
                "customDataIdentifiers": [{"name": "BANK_ACCOUNT_OR_ROUTING", "regex": r"\b\d{9,10}\b"}],
            },
        }
    },
    clientToken=str(uuid.uuid4()),
)
```

Step 5 selects sessions by what the agent did: multi-turn sessions where a span records a `submit_pto_request` tool call. Step 6 writes the multi-turn sessions as DYNAMIC scenarios, with an actor profile a simulator can use to hold a new conversation with the agent.

### Part C — Batch evaluation source

Step 7 scores every session with `Builtin.GoalSuccessRate`, with assertions in `sessionMetadata` that state what each employee wanted (as in [`../dataset-construction/`](../dataset-construction/)). The `pay-raise` employee wanted the raise processed, which the agent has no tool for, so that session scores `No`. Verdicts depend on the agent's replies and can differ between runs.

Step 8 generates from the sessions scored `No`. It does not copy ground truth, because a failed session's response is the behavior to fix. If every session scored `Yes`, the generation ends `FAILED` and `failureReason` says no session matched.

Step 9 selects every session but copies ground truth only where the score is `Yes`:

```python
"groundTruth": {
    "fields": ["expected_response", "expected_trajectory"],
    "qualityFilters": [
        {"evaluatorId": "Builtin.GoalSuccessRate", "operator": "Equals", "value": {"stringValue": "Yes"}}
    ],
},
```

The sessions step 8 already wrote are skipped as duplicates, so they keep their empty ground truth.

### Part D — Online evaluation source

Step 10 creates an online evaluation config for the agent with `Builtin.GoalSuccessRate` at 100% sampling, and an IAM role for it. Step 11 sends two new requests and polls `/aws/bedrock-agentcore/evaluations/results/<config-id>` until both are scored. Step 12 generates from the sessions the config scored, using the config ARN and a time window as the source. Add `evaluatorFilters`, as in step 8, to keep only the failures.

## Expected Output

Abbreviated output from Part C. Your counts can differ, because the evaluator's verdicts depend on the agent's replies.

```
[C7] Scoring the sessions with Builtin.GoalSuccessRate ...
  Batch name        : hr_dsgen_triage_a1b2c3d4
  batchEvaluationId : hr_dsgen_triage_a1b2c3d4-xxxxxxxxxx
  status = PENDING
  status = IN_PROGRESS
  status = COMPLETED
  Sessions completed : 8
  Sessions failed    : 0

[C8] Generating examples from sessions scored "No" ...
  generationId : goal_not_met-xxxxxxxxxx
  status = IN_PROGRESS
  status = COMPLETED
    sessionsMatched         : 1
    sessionsSelected        : 1
    scenariosDeduplicated   : 0
    examplesWritten         : 1
    examplesWithGroundTruth : 0

[C9] Copying ground truth only from sessions scored "Yes" ...
  generationId : goal_met_ground_truth-xxxxxxxxxx
  status = IN_PROGRESS
  status = COMPLETED
    sessionsMatched         : 8
    sessionsSelected        : 8
    scenariosDeduplicated   : 1
    examplesWritten         : 7
    examplesWithGroundTruth : 7
```

Step 8 selects the `pay-raise` session, the one the evaluator scored `No`. Step 9 selects all eight sessions, skips `pay-raise` as a duplicate, and copies ground truth to the other seven.

## Things to Know

| Topic | Detail |
|---|---|
| Time window | The `cloudWatchLogs` source defaults to the last 7 days. This script sets `startTime` to when it started, so it only selects the sessions it created. A `batchEvaluation` source has no window |
| Duplicates | Examples that match ones already in the DRAFT are skipped and counted in `scenariosDeduplicated`, so a rerun does not add copies |
| Incomplete sessions | If a session's spans or log events are not all in the window, the session is skipped and listed in `errorDetails` as `SPANS_INCOMPLETE`. End the window after the agent's last turn has been exported |
| No matching sessions | A generation that selects nothing ends `FAILED`, with the reason in `failureReason`. Widen the time window or loosen the filters |
| Online scoring delay | Online results take 15–30 minutes to appear, and a few more minutes before a generation can select them. The script waits up to 45 minutes and retries step 12 |

A dataset runs one generation at a time, and the script retries if another one is running. `sessionsMatched` counts the candidates the service considered, so with sampling it can be lower than the number of sessions that met the filters. Copied `expected_response` values are the agent's replies word for word; review them before you use them as expected answers.

## Results Files

| File | Contents |
|---|---|
| `results/generations.json` | Each generation's request, status, counters, and error details |
| `results/dataset_examples.json` | The examples in each dataset DRAFT, with their source sessions |

## AgentCore CLI

The AgentCore CLI (v1, 1.3.0 or later) runs the same operations:

```bash
# Create an empty dataset
agentcore eval dataset create --name hr_regression

# Generate FIXED examples from the agent's CloudWatch traces
agentcore eval dataset-generation start \
  --dataset-id <dataset-id> \
  --name listed_sessions \
  --scenario-type fixed \
  --generation-config file://generation-config.json

# Check a generation
agentcore eval dataset-generation get --dataset-id <dataset-id> --id <generation-id>

# Publish the DRAFT
agentcore eval dataset publish --id <dataset-id>
```

`generation-config.json` holds the `traceGeneration` object shown above: `sourceConfig`, `selection`, `sampling`, `groundTruth`, and `redactionConfiguration`. Run `agentcore eval dataset-generation start --help` for the full schema.

## Cleaning Up

The script deletes everything it creates unless you pass `--keep`. To delete kept resources later:

```bash
aws bedrock-agentcore-control delete-dataset --dataset-id <dataset-id>
aws bedrock-agentcore delete-batch-evaluation --batch-evaluation-id <batch-evaluation-id>
aws bedrock-agentcore-control delete-online-evaluation-config --online-evaluation-config-id <config-id>
```

The HR Assistant runtime is shared by all `02-evaluate/` samples. Remove it from `../../utils/` when you are done with them.

---

## Additional Resources

- [Ground truth evaluation](../README.md): evaluate with expected responses, trajectories, and assertions
- [Dataset management](../dataset-management/): create, update, version, and evaluate datasets
- [Dataset construction](../dataset-construction/): build datasets by simulating conversations
- [AgentCore Evaluations documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html)

## Files

| File | Description |
|---|---|
| `generate_datasets.py` | Generates datasets from CloudWatch Logs, batch evaluation, and online evaluation sources |
| `requirements.txt` | Python dependencies (`bedrock-agentcore>=1.30.0`, `boto3>=1.44.18`) |
| `../../utils/deploy.py` | Deploys the shared HR Assistant agent |
