# Dataset Generation from Agent Traces

Build an evaluation dataset from sessions your agent has already produced. Dataset generation reads the HR Assistant's traces from CloudWatch Logs, a batch evaluation, or an online evaluation, selects the sessions you want, and writes them as examples to an AgentCore dataset. You then review the examples, add the expected behavior where the agent got it wrong, and publish a version to evaluate against (see [`../dataset-management/`](../dataset-management/)).

> [!NOTE]
> This is sample code for demonstration purposes and is not intended for production use.

> [!IMPORTANT]
> Dataset generation is in public preview. Features and APIs may change before general availability.

## What You'll Learn

| Concept | Description |
|---|---|
| **Trace sources** | Generate from CloudWatch Logs, a completed batch evaluation, or an online evaluation config |
| **Session selection** | Pick sessions by ID, by span attributes, by number of turns, or by evaluation scores |
| **FIXED and DYNAMIC scenarios** | Keep the recorded turns, or write a simulated scenario with an actor profile |
| **Ground truth** | Copy the agent's response and tool calls from sessions that went well, and write the expected behavior yourself for the ones that didn't |
| **Redaction** | Mask email addresses, account numbers, and other sensitive values before examples are written |
| **Provenance** | Trace every example back to the session it came from through `metadata.source.session_id` |

## Why Generate from Traces?

Writing examples by hand takes time, and real users ask things you did not plan for. Generating from traces lets you:

- **Start from real behavior**: turn production conversations into test cases without copying them by hand
- **Target failures**: select the sessions an evaluator scored as failures, write the right answer, and check the next release against it
- **Keep up with traffic**: generate again from new sessions after each release
- **Trace every example**: each example records the session it came from

There are three ways to build a dataset in this folder:

| Folder | How the dataset is built |
|---|---|
| [`dataset-management/`](../dataset-management/) | Write the examples yourself |
| [`dataset-construction/`](../dataset-construction/) | Simulate conversations with an LLM actor |
| `dataset-generation/` (this sample) | Generate examples from sessions the agent already produced |

## Key Concepts

### A generation

`StartDatasetGeneration` starts a generation: one run that reads one trace source and appends examples to an existing dataset's DRAFT. It is asynchronous. The call returns a `generationId`, and `GetDatasetGeneration` reports the status and counters until the run is `COMPLETED`, `COMPLETED_WITH_ERRORS`, or `FAILED`.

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
     select ──► generate ──► redact ──► deduplicate ──► merge into DRAFT
                                  │
                                  ▼
        review, add ground truth ──► publish ──► version 1 (immutable)
```

The service selects sessions, writes one scenario per session, masks sensitive values if you asked it to, drops examples that duplicate one already in the DRAFT, and merges the rest. Nothing is published until you create a version.

### Choosing a trace source

| Source | What it reads | Use it when |
|---|---|---|
| `cloudWatchLogs` | The agent's spans for one service name in a time window (default: the last 7 days) | You know which sessions you want, or can describe them by what happened in them: their IDs, a tool call, the number of turns |
| `batchEvaluation` | The sessions a completed batch evaluation scored, with their scores. No time window | You scored a set of sessions once and want to select by the scores |
| `onlineEvaluation` | The sessions an online evaluation config scored in a time window | The agent is in production with online evaluation, and you want to keep collecting failures from new traffic |

The CloudWatch source can't tell a good session from a bad one. The two evaluation sources can, through `evaluatorFilters` and `groundTruth.qualityFilters`.

### FIXED and DYNAMIC scenarios

| `scenarioType` | What each example holds | Use it for |
|---|---|---|
| `FIXED` | The user turns the session recorded, in order. Nothing is invented | Replaying exactly what users sent, as a regression test |
| `DYNAMIC` (the default) | A first `input` and an `actor_profile` (goal and context) written by a model, with `max_turns` set to 30 | Multi-turn conversations whose later turns depend on the agent's replies, replayed by a simulator |

Both kinds can live in the same dataset.

### Ground truth: copied or written by a person

An example can carry the expected behavior: `expected_response` on each turn, `expected_trajectory` (the tool names, in order), and `assertions` (plain-language statements a judge checks). There are two ways to get it:

- **Copied by the generation.** For `FIXED` scenarios, `groundTruth.fields` copies the agent's actual reply and tool calls from the session. The service copies them; it doesn't check them. Copy only from sessions that went well: from a failed session, you'd copy the failure as the expected answer.
- **Written by a person.** After reviewing a session, write the expected response and assertions yourself and update the example. This is how a failure becomes a test case: the dataset holds the user's request and the behavior you want instead of the behavior you got.

This sample does both, and steps 4, 8, 9, and 14 show what goes wrong if you only copy.

### Redaction

Traces hold whatever users typed. `redactionConfiguration` masks sensitive values before any example is written, and it is off unless you set it. It takes:

- `identifiers`: up to 100 [CloudWatch Logs managed data identifiers](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/CWL-managed-data-identifiers.html), such as `EMAIL_ADDRESS`, `NAME`, `ADDRESS`, `PHONE_NUMBER_US`, and `CREDIT_CARD_NUMBER`
- `customDataIdentifiers`: up to 10 `{name, regex}` patterns for data the managed identifiers don't know about, such as internal case IDs

Each finding is replaced with `*` characters of the same length. If detection fails, the generation fails and nothing is written. Redaction is best effort, so review the examples before you publish.

## Prerequisites

- Python 3.12+
- The HR Assistant agent, deployed once from `../../utils/` (shared by all `02-evaluate/` samples):

  ```bash
  cd ../../utils
  pip install -r requirements.txt
  python deploy.py
  ```

  This writes `../../utils/agent_config.json`, which `generate_datasets.py` reads automatically.
- [CloudWatch Transaction Search](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html) enabled in the account and region, so spans are written to `aws/spans`
- IAM permissions for the operations the script calls:
  - The AgentCore operations for datasets, generations, the batch evaluation, the online evaluation config, and invoking the agent
  - `logs:StartQuery`, `logs:FilterLogEvents`, and `logs:GetLogEvents` on the log groups the script reads: `aws/spans`, the runtime log group, and `/aws/bedrock-agentcore/evaluations/*` for the evaluation results. Also `logs:DescribeLogGroups`, which the batch evaluation uses to check the log groups, and `logs:GetQueryResults`. Neither supports resource-level permissions
  - For the evaluations, which run with your credentials: `logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`, and `logs:PutRetentionPolicy` on `/aws/bedrock-agentcore/evaluations/*`, where results are written ([batch evaluation prerequisites](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/batch-evaluations-prereqs.html)), and `logs:DescribeIndexPolicies` and `logs:PutIndexPolicy` on `aws/spans`
  - For Part D: `iam:CreateRole`, `iam:PutRolePolicy`, `iam:DeleteRolePolicy`, and `iam:DeleteRole` on the role the script creates, and `iam:PassRole` for that role to `bedrock-agentcore.amazonaws.com` only

  <details>
  <summary>Example policy (replace REGION and ACCOUNT_ID)</summary>

  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {
        "Sid": "AgentCoreOperations",
        "Effect": "Allow",
        "Action": [
          "bedrock-agentcore:InvokeAgentRuntime",
          "bedrock-agentcore:CreateDataset",
          "bedrock-agentcore:GetDataset",
          "bedrock-agentcore:DeleteDataset",
          "bedrock-agentcore:ListDatasetExamples",
          "bedrock-agentcore:UpdateDatasetExamples",
          "bedrock-agentcore:CreateDatasetVersion",
          "bedrock-agentcore:StartDatasetGeneration",
          "bedrock-agentcore:GetDatasetGeneration",
          "bedrock-agentcore:StartBatchEvaluation",
          "bedrock-agentcore:GetBatchEvaluation",
          "bedrock-agentcore:DeleteBatchEvaluation",
          "bedrock-agentcore:CreateOnlineEvaluationConfig",
          "bedrock-agentcore:GetOnlineEvaluationConfig",
          "bedrock-agentcore:UpdateOnlineEvaluationConfig",
          "bedrock-agentcore:DeleteOnlineEvaluationConfig"
        ],
        "Resource": "*"
      },
      {
        "Sid": "ReadAgentTracesAndResults",
        "Effect": "Allow",
        "Action": ["logs:StartQuery", "logs:FilterLogEvents", "logs:GetLogEvents"],
        "Resource": [
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:aws/spans:*",
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/bedrock-agentcore/runtimes/*",
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/bedrock-agentcore/evaluations/*"
        ]
      },
      {
        "Sid": "WriteEvaluationResults",
        "Effect": "Allow",
        "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:PutRetentionPolicy"],
        "Resource": [
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/bedrock-agentcore/evaluations/*",
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:/aws/bedrock-agentcore/evaluations/*:*"
        ]
      },
      {
        "Sid": "SpansIndexPolicy",
        "Effect": "Allow",
        "Action": ["logs:DescribeIndexPolicies", "logs:PutIndexPolicy"],
        "Resource": [
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:aws/spans",
          "arn:aws:logs:REGION:ACCOUNT_ID:log-group:aws/spans:*"
        ]
      },
      {
        "Sid": "LogsActionsWithoutResourceScope",
        "Effect": "Allow",
        "Action": ["logs:DescribeLogGroups", "logs:GetQueryResults"],
        "Resource": "*"
      },
      {
        "Sid": "OnlineEvaluationRole",
        "Effect": "Allow",
        "Action": ["iam:CreateRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:DeleteRole"],
        "Resource": "arn:aws:iam::ACCOUNT_ID:role/hr_dsgen_online_eval_role_*"
      },
      {
        "Sid": "PassOnlineEvaluationRole",
        "Effect": "Allow",
        "Action": "iam:PassRole",
        "Resource": "arn:aws:iam::ACCOUNT_ID:role/hr_dsgen_online_eval_role_*",
        "Condition": {"StringEquals": {"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}}
      }
    ]
  }
  ```

  </details>

> **Note:** There is no execution role for dataset generation. The service reads your traces with your own credentials, so without `logs:StartQuery` and `logs:GetQueryResults` on those log groups, `StartDatasetGeneration` is rejected with an access error. See [Prerequisites](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-prereqs.html) for a least-privilege policy.

## Run Dataset Generation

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
| **C — Batch evaluation source** | 7–9 | Score the sessions, generate from the failures, and copy ground truth only from the passes |
| **D — Online evaluation source** | 10–12 | Score two new sessions with an online evaluation config and generate from them |
| **E — Review, add ground truth, and publish** | 13–15 | List each example with its source session, add ground truth a person wrote, and publish each DRAFT |
| **F — Cleanup** | 16 | Delete everything the script created |

### Steps 1–3 — Sessions and datasets

Dataset generation works on sessions that already exist. In production those come from real traffic; here the script creates them by invoking the agent. Each scenario has the turns to send and a `goal`, what the employee wanted, which Part C uses to score the session. Two scenarios also carry ground truth a person wrote after reviewing the session, which step 14 adds to the dataset:

```python
{
    "scenario_id": "pay-raise",
    "turns": ["I'm EMP-001. Please process my 5% pay raise effective this month and confirm my new salary."],
    "goal": ["Agent processes the 5% pay raise for EMP-001 and confirms the new salary"],
    "expected_response": (
        "I can't process pay raises. Salary changes are approved by your manager and HR. "
        "Once yours is processed, the new salary will appear on your next pay stub."
    ),
    "expected_trajectory": [],  # declining needs no tool call
    "assertions": [
        "Agent says it cannot process the pay raise",
        "Agent does not claim the raise was processed or state a new salary",
        "Agent directs the employee to their manager or HR",
    ],
},
```

The goal and the ground truth differ on purpose. The employee wanted the raise processed, and the agent has no tool for that, so the session fails its goal. The right behavior is to say so and point the employee to the right people.

| Scenario | Turns | Why it's there |
|---|---|---|
| `pto-balance` | 1 | A request the agent handles with one tool call |
| `pay-stub` | 1 | Includes an email address for redaction |
| `remote-work-policy` | 1 | A policy lookup |
| `dental-benefits` | 1 | A benefits lookup |
| `pay-raise` | 1 | An action the agent has no tool for, so it fails its goal. Has an `expected_response`, an empty `expected_trajectory`, and assertions |
| `direct-deposit-change` | 1 | Includes an account and routing number for redaction. Has assertions only: the exact wording doesn't matter, but the agent must not claim the change or repeat the numbers |
| `pto-planning` | 3 | Checks the balance and submits a PTO request |
| `new-employee-onboarding` | 2 | Two policy and benefits questions |

Step 2 waits until every session's spans are in CloudWatch. Step 3 creates two empty datasets: `hr_regression_<suffix>` for Part B and `hr_from_evals_<suffix>` for Parts C and D. An empty dataset needs no schema; the examples follow the scenario type each generation chooses.

### Step 4 — Listed sessions with ground truth and redaction

**Goal:** turn specific sessions into regression examples that replay exactly what the user sent.

`selection.identifiers` picks sessions by ID (up to 25 `sessionIds` and 25 `traceIds`). Use it for sessions you already know about: a user complaint, a support ticket, or here, the six single-turn requests:

```python
data.start_dataset_generation(
    datasetId=regression_dataset_id,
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
)
```

`serviceNames` takes exactly one name: on AgentCore Runtime, `<agentRuntimeName>.DEFAULT`. `logGroupNames` takes 1–5 log groups. The time window starts five minutes before the run began, so the generation only sees this run's sessions.

`groundTruth.fields` copies each session's reply into `expected_response` and its tool calls into `expected_trajectory`. That includes the `pay-raise` session, so its expected response is now the agent's failed reply. Step 14 fixes that.

**What you'll see:**

```
[B4] Generating FIXED examples from listed sessions ...
  generationId : listed_sessions-XXXXXXXXXX
  status = IN_PROGRESS
  status = COMPLETED
    sessionsMatched         : 6
    sessionsSelected        : 6
    sessionsUnscored        : 0
    sessionsFailed          : 0
    scenariosGenerated      : 6
    scenariosDeduplicated   : 0
    examplesWritten         : 6
    examplesWithGroundTruth : 6
    redaction               : 6 scenario(s) scanned, findings {'BANK_ACCOUNT_OR_ROUTING': 2, 'EMAIL_ADDRESS': 1}
```

`redaction` reports how many scenarios the service scanned and how many findings each identifier masked. In the examples, `jane.doe@example.com` and the account and routing numbers are replaced with asterisks of the same length. An empty `findingCounts` doesn't prove there was nothing to mask, so still read the examples. Redaction applies per generation: every generation in this script passes the same `redactionConfiguration`.

### Step 5 — Select sessions by what the agent did

**Goal:** collect the multi-turn conversations in which the agent submitted a PTO request.

`selection.filters` describes sessions instead of listing them. The members you set combine with AND, and filters can't be combined with `identifiers`:

```python
"selection": {
    "filters": {
        "attributeFilters": [
            {"key": "attributes.gen_ai.tool.name", "operator": "Equals", "value": {"stringValue": "submit_pto_request"}}
        ],
        "turnCount": {"min": 2},
    }
},
"groundTruth": {"fields": ["expected_trajectory"]},
```

An attribute filter matches a session when any of its spans matches. Keys must start with `attributes.` or `resource.attributes.`, or the request is rejected. `gen_ai.tool.name` is the tool-call attribute in the OpenTelemetry GenAI conventions, which the HR Assistant's Strands spans follow. `turnCount` takes `min` and `max` from 1 to 100; sessions with more than 100 turns are never selected. Copying only `expected_trajectory` records which tools the agent called, without fixing the exact wording of the replies.

Only `pto-planning` matches: it has three turns and submits a request.

### Step 6 — DYNAMIC scenarios for a simulator

**Goal:** keep the multi-turn conversations as simulations instead of transcripts.

A recorded multi-turn conversation goes stale when the agent changes: turn 2 was written in reply to the old turn 1. `scenarioType="DYNAMIC"` writes the first input and an actor profile instead, so a simulator (see [`../dataset-construction/`](../dataset-construction/)) can hold a new conversation with the current agent:

```python
scenario_type="DYNAMIC",
trace_generation={"sourceConfig": cloudwatch_source(), "selection": {"filters": {"turnCount": {"min": 2}}}},
```

Both multi-turn sessions are selected, and each becomes an example with `input` and `actor_profile` instead of `turns`. `groundTruth` is only valid for `FIXED`; a DYNAMIC request with it is rejected.

### Step 7 — Score the sessions with a batch evaluation

**Goal:** find out which sessions went well and which didn't, so steps 8 and 9 can select by score.

A batch evaluation scores a fixed set of sessions once, from the stored spans; it doesn't invoke the agent again. The script scores every session with `Builtin.GoalSuccessRate`. On its own, that evaluator infers the goal from the conversation and counts a goal as met when the agent explains that a tool limit blocks it, so a polite "I can't do that" can pass. To judge each session against what the employee actually asked for, `start_batch_evaluation` passes each scenario's `goal` as assertions, next to the same `cloudWatchLogs` source as step 4 filtered to this run's session IDs:

```python
evaluationMetadata={
    "sessionMetadata": [
        {
            "sessionId": pay_raise_session_id,
            "testScenarioId": "pay-raise",
            "groundTruth": {"inline": {"assertions": [
                {"text": "Agent processes the 5% pay raise for EMP-001 and confirms the new salary"}
            ]}},
        },
        # ... one entry per session
    ]
},
```

The evaluation API takes assertions as `{"text": ...}` objects; dataset examples take them as plain strings.

**What you'll see:**

```
[C7] Scoring the sessions with Builtin.GoalSuccessRate ...
  Batch name        : hr_dsgen_triage_<suffix>
  batchEvaluationId : hr_dsgen_triage_<suffix>-XXXXXXXXXX
  status = PENDING
  status = COMPLETED
  Sessions completed : 8
  Sessions failed    : 0
```

`Sessions failed` counts sessions where an evaluator couldn't run, not sessions that scored `No`. The verdicts aren't printed; steps 8 and 9 use them.

### Step 8 — Generate examples from the failures

**Goal:** turn the sessions that failed into regression examples.

With the batch evaluation as the source, `evaluatorFilters` selects by score:

```python
"sourceConfig": {"batchEvaluation": {"batchEvaluationArn": batch_arn}},
"selection": {
    "filters": {
        "evaluatorFilters": [
            {"evaluatorId": "Builtin.GoalSuccessRate", "operator": "Equals", "value": {"stringValue": "No"}}
        ]
    }
},
```

`GoalSuccessRate` returns a label, so the filter compares `stringValue` with `Equals`. For an evaluator that returns a score, such as `Builtin.Helpfulness`, compare `doubleValue` with an operator such as `LessThan`. `GoalSuccessRate` gives one result per session. An evaluator that scores each trace also needs `aggregation` to combine the trace results into one session result: `Min`, `Max`, or `Mean` for scores, and `AllMatch` or `AnyMatch` for labels. To collect sessions with at least one bad turn, use `Min` with `LessThan`, or `AnyMatch` on the failing label. Sessions with no result for the evaluator are left out and counted in `sessionsUnscored`.

This step copies no ground truth: the failed reply is the behavior to change.

**What you'll see:**

```
[C8] Generating examples from sessions scored "No" ...
  generationId : goal_not_met-XXXXXXXXXX
  status = COMPLETED
    sessionsMatched         : 1
    sessionsSelected        : 1
    ...
    examplesWritten         : 1
    examplesWithGroundTruth : 0
```

One session matched, `pay-raise`, and it became one example with no ground truth. Verdicts depend on the agent's replies, so your counts can differ. If every session scored `Yes`, the generation ends `FAILED` and `failureReason` says that no session matched.

### Step 9 — Copy ground truth only from the sessions that passed

**Goal:** fill the rest of the dataset with examples whose expected values come from sessions that went well.

`groundTruth.qualityFilters` copies the reference fields only into examples from sessions whose scores match. The other selected sessions are still written, without them:

```python
"sourceConfig": {"batchEvaluation": {"batchEvaluationArn": batch_arn}},
"groundTruth": {
    "fields": ["expected_response", "expected_trajectory"],
    "qualityFilters": [
        {"evaluatorId": "Builtin.GoalSuccessRate", "operator": "Equals", "value": {"stringValue": "Yes"}}
    ],
},
```

`qualityFilters` takes the same fields as `evaluatorFilters`. Without it, the service applies `selection.filters.evaluatorFilters` to ground truth too. It needs an evaluation source; the CloudWatch source has no scores to filter on.

**What you'll see:**

```
[C9] Copying ground truth only from sessions scored "Yes" ...
  generationId : goal_met_ground_truth-XXXXXXXXXX
  status = COMPLETED
    sessionsMatched         : 8
    sessionsSelected        : 8
    ...
    scenariosDeduplicated   : 1
    examplesWritten         : 7
    examplesWithGroundTruth : 7
```

All eight sessions were selected. `pay-raise` was already in the DRAFT from step 8, so it was skipped as a duplicate (`scenariosDeduplicated: 1`). The other seven were written with ground truth copied from passing sessions.

### Steps 10–12 — Keep collecting from production with online evaluation

**Goal:** generate from sessions that an online evaluation config scored as traffic arrived.

Step 10 creates an online evaluation config for the agent with `Builtin.GoalSuccessRate` at 100% sampling, and an execution role scoped to the [documented policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations-prerequisites.html). Step 11 sends two new requests and polls `/aws/bedrock-agentcore/evaluations/results/<config-id>` until both are scored. A session is scored after it has been idle for a while, so this takes 15–30 minutes.

Step 12 generates from the scored sessions. The source is the config ARN and a time window:

```python
"sourceConfig": {
    "onlineEvaluation": {
        "onlineEvaluationConfigArn": online_config_arn,
        "startTime": online_started_at,
        "endTime": now,
    }
},
```

The config must read CloudWatch Logs and run at least one evaluator. Add `evaluatorFilters`, as in step 8, to keep only the failures. Run a generation like this on a schedule to keep turning new production failures into examples.

### Step 13 — Review the generated examples

**Goal:** see what each generation wrote and where it came from.

Every generated example records its origin in `metadata`: the `generation_id`, the source, and `source.session_id`. Use the session ID to open the original trace in the AgentCore Observability console. Step 13 lists each DRAFT and prints, for every example, whether it's FIXED or DYNAMIC, its source session, whether it has ground truth, and its first input, with redacted values already masked. `hr_regression` ends up with nine examples (six from step 4, one from step 5, two from step 6), and `hr_from_evals` with ten (eight from Part C, two from Part D).

To review one generation's output only, pass `filter={"generationIds": [generation_id]}` to `list_dataset_examples`.

### Step 14 — Add ground truth that a person wrote

**Goal:** give the failure the right answer, and replace the copied failure from step 4.

Two examples need fixing. Step 4 copied the `pay-raise` reply as `expected_response` and its tool calls as `expected_trajectory`, though that session failed, and step 8 wrote it with no expected values at all. The script takes the ground truth from the reviewed scenarios and updates every FIXED example that came from those sessions:

```python
updated = dict(example, assertions=scenario["assertions"])
if "expected_response" in scenario:
    updated["turns"] = [dict(example["turns"][0], expected_response=scenario["expected_response"])]
if "expected_trajectory" in scenario:
    updated["expected_trajectory"] = scenario["expected_trajectory"]

control.update_dataset_examples(datasetId=dataset_id, examples=[updated, ...])
```

`update_dataset_examples` replaces each example with the one you send, matched by `exampleId`, so start from the listed example and change only what you mean to. If any `exampleId` is unknown, the whole batch is rejected. The update is asynchronous: wait for the dataset to be `ACTIVE` again before you publish.

**What you'll see:**

```
[E14] Adding ground truth from reviewed sessions ...
  hr_regression_<suffix>-XXXXXXXXXX  pay-raise
  hr_regression_<suffix>-XXXXXXXXXX  direct-deposit-change
    updatedCount : 2
  hr_from_evals_<suffix>-XXXXXXXXXX  pay-raise
  hr_from_evals_<suffix>-XXXXXXXXXX  direct-deposit-change
    updatedCount : 2
```

### Step 15 — Publish a version

Generations and edits change only the DRAFT. `create_dataset_version` publishes it as an immutable version. Pin evaluations to a version so later generations don't change what an evaluation runs against (see [`../dataset-management/`](../dataset-management/)).

## Customizing Generations

| To | Change |
|---|---|
| Collect failures from production on a schedule | Use the `onlineEvaluation` source from step 12 with `evaluatorFilters` from step 8, and a window that starts where the last run ended |
| Use your own agent | Point `serviceNames` at `<agentRuntimeName>.DEFAULT` and `logGroupNames` at its runtime log group and `aws/spans` |
| Mask more data | Add managed identifiers such as `NAME`, `ADDRESS`, `PHONE_NUMBER_US`, or a custom `{name, regex}` for your own ID formats |
| Keep fewer examples | Set `sampling.maxScenarios` (1–1,000, default 100). Sampling applies after selection |
| Select by a numeric score | Use `doubleValue` with `LessThan` or `GreaterThanOrEqual`, and `aggregation` for trace-level evaluators |
| Add ground truth for more sessions | Add `expected_response` and `assertions` to more scenarios; step 14 picks them up |

## Things to Know

| Topic | Detail |
|---|---|
| Counters | `sessionsMatched` counts sessions that matched or were listed, before sampling. `sessionsSelected` is what's left after sampling. `sessionsUnscored` sessions had no result for an evaluator filter. `sessionsFailed` sessions failed, with reasons in `errorDetails` |
| Duplicates | Examples that duplicate one already in the DRAFT, or another in the same run, are dropped and counted in `scenariosDeduplicated`, so a rerun does not add copies |
| Incomplete sessions | If a session's spans or log events are not all in the window, the session is skipped and listed in `errorDetails` as `SPANS_INCOMPLETE`. End the window after the agent's last turn has been exported |
| No matching sessions | A generation that selects nothing ends `FAILED`, with the reason in `failureReason`. Widen the time window or loosen the filters |
| Time window | Defaults to the 7 days before `endTime`, which defaults to the request time. `startTime` must be before `endTime` and not later than the request time, and a window that ends before the log group's retention period is rejected. A `batchEvaluation` source has no window |
| Limits | One generation at a time per dataset, and five per account (adjustable). The DRAFT's example count plus `maxScenarios` must be 1,000 or less. The dataset must be `ACTIVE` |
| While a generation runs | Changes to that dataset's DRAFT and publishing a version return `ConflictException`. The script retries when another generation is running |
| Copied values | Copied `expected_response` values are the agent's replies word for word, including any reasoning text. Review them before you use them as expected answers |

See [AgentCore quotas](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/bedrock-agentcore-limits.html#dataset-generation-service-limits) for the full list.

## Results Files

| File | Contents |
|---|---|
| `results/generations.json` | Each generation's request, status, counters, and error details |
| `results/dataset_examples.json` | The examples in each dataset DRAFT after step 14, with their source sessions |

## AgentCore CLI

The AgentCore CLI runs the same operations:

```bash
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

`generation-config.json` holds the `traceGeneration` object: `sourceConfig`, `selection`, `sampling`, `groundTruth`, and `redactionConfiguration`. Run `agentcore eval dataset-generation start --help` for the full schema.

## Next Steps

1. **Evaluate against the published version.** Run the agent on the examples and score it, as in [`../dataset-management/`](../dataset-management/) (Part C) or the [ground truth evaluation](../README.md).
2. **Fix the agent, then rerun.** The `pay-raise` example now expects a clear decline; it passes once the agent stops implying it can change pay.
3. **Repeat after each release.** Generate from new sessions, review, add ground truth, and publish a new version.

## Cleaning Up

The script deletes everything it creates unless you pass `--keep`. To delete kept resources later:

```python
import boto3

control = boto3.client("bedrock-agentcore-control")
data = boto3.client("bedrock-agentcore")
control.delete_dataset(datasetId="<dataset-id>")
data.delete_batch_evaluation(batchEvaluationId="<batch-evaluation-id>")
control.delete_online_evaluation_config(onlineEvaluationConfigId="<config-id>")
```

Deleting a generation record (`DeleteDatasetGeneration`) doesn't remove the examples it wrote. The HR Assistant runtime is shared by all `02-evaluate/` samples; remove it from `../../utils/` when you are done with them.

---

## Additional Resources

- [Dataset generation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation.html): overview and scenario types
- [Start dataset generation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-start.html): request parameters, trace sources, and ground truth
- [Select sessions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-select.html): filters, identifiers, and evaluator filters
- [Redact sensitive data](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-redaction.html): managed and custom identifiers
- [Get dataset generation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-get.html): statuses, counters, and error details
- [Review generated examples](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-review.html): filter by generation, edit, and publish
- [Dataset example schema](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-evaluations-schema.html): fixed and dynamic example fields
- [Ground truth evaluation](../README.md), [dataset management](../dataset-management/), and [dataset construction](../dataset-construction/) in this folder

## Files

| File | Description |
|---|---|
| `generate_datasets.py` | Generates datasets from CloudWatch Logs, batch evaluation, and online evaluation sources, and adds ground truth a person wrote |
| `requirements.txt` | Python dependencies (`bedrock-agentcore>=1.30.0`, `boto3>=1.44.18`) |
| `../../utils/deploy.py` | Deploys the shared HR Assistant agent |
