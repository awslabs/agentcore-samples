# Calibrate LLM judges with human experts using dataset generation

This sample shows how to check whether a custom LLM-as-a-judge evaluator scores agent sessions the way your domain experts would, and how to improve it when it does not. It accompanies the AWS Machine Learning Blog post *Calibrate LLM judges with human experts using dataset generation in Amazon Bedrock AgentCore Evaluations*.

The walkthrough uses a synthetic insurance claims assistant built with Strands Agents and hosted on Amazon Bedrock AgentCore Runtime. A builtin judge triages the stored sessions, dataset generation turns the failures and a sample of the passes into a dataset, domain experts record the expected outcome and score those sessions in an off-console review application, and AgentCore Evaluations scores the same sessions with two candidate judges. The selected judge's ground truth is written back to the dataset, published as a version, and replayed against the agent as a regression set.

| | |
|:--|:--|
| **Agent** | Strands Agents, `us.amazon.nova-lite-v1:0`, 19 mock claims tools |
| **Hosting** | AgentCore Runtime (code configuration, Python 3.13) |
| **Evaluation** | AgentCore Evaluations: batch evaluation, dataset generation, datasets, custom SESSION-level LLM-as-a-judge evaluators with inline assertions |
| **Judge model** | `us.anthropic.claude-haiku-5-5` (configurable in `evaluators/`) |
| **Estimated time** | 60 minutes, plus human review time |

## Why calibrate a judge

An agent can reply clearly and confidently and still reach the wrong business outcome. A general-purpose judge may score that session well, while a claims specialist would fail it: the flood exclusion was explained, but the required specialist referral never happened. Teams use judge scores to decide whether a prompt, model, or tool change ships, so that decision is only as good as the judge's agreement with the experts.

Calibration is a measurement first. You compare the judge with independent expert scores on the same stored sessions and change the judge only when the comparison shows a material, reusable gap.

## Architecture

![Human-aligned judge calibration with Amazon Bedrock AgentCore](images/judge-calibration-architecture.png)

1. The instrumented agent in AgentCore Runtime handles claimants or test scenarios, and AgentCore Observability stores the sessions in CloudWatch Logs.
2. A batch evaluation scores every stored session with `Builtin.GoalSuccessRate`, and dataset generation reads that batch evaluation to build the calibration dataset: the sessions the builtin judge failed (capped and deduplicated) and a random sample of the sessions it passed. Each example records the session it came from.
3. Domain experts record the expected outcome for each selected session in the ground-truth workbook.
4. Reviewers score the same sessions independently (1-5) in the review application, which produces the human reference.
5. A batch evaluation scores the same sessions with two candidate judges and the SME-approved assertions.
6. The team compares judge scores with the human reference against agreement and false-pass gates, and revises and reruns a candidate that misses them.
7. The judge that meets the gates is versioned with the dataset: the ground truth is written back, the dataset is published as a version, and the version is replayed against the agent after each change.

The candidate judges in step 5 read the stored spans from CloudWatch Logs and do not invoke the agent again, so a score difference between two candidates reflects the judge, not a different agent response. The replay in step 7 does invoke the agent: it measures the agent, using a judge you already trust.

## Prerequisites

- An AWS account with access to AgentCore Runtime, AgentCore Evaluations (including dataset generation), Amazon Bedrock, IAM, Amazon S3, and CloudWatch Logs
- [CloudWatch Transaction Search enabled](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html) in the account and Region, so spans land in the `aws/spans` log group
- Model access in Amazon Bedrock for `us.amazon.nova-lite-v1:0` and `us.anthropic.claude-haiku-5-5`
- AWS credentials configured locally, and a Region where dataset generation is available (the recorded run used `us-west-2`)
- Python 3.12 or later and [uv](https://docs.astral.sh/uv/)

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
source .venv/bin/activate
```

## Explore the recorded run first (no AWS resources)

`data/demo/` contains a complete recorded run of this sample. Use it to see every artifact before you deploy anything:

- `candidates.json`: the triage labels, both dataset generations with their counters, and the eight examples selected, each with its source session
- `review_cases.json` and `reviews/`: the locked review bundle, three example reviewer exports, and the joint-review decision
- `batch_runs.json` and `judge_results.json`: every planned judge run and each per-session score and explanation
- `published_dataset.json`: the published dataset version, with the written-back ground truth and the provenance dataset generation recorded
- `replay_results.json`: the replay of that version against the agent

The account ID in the ARNs is replaced with `111122223333`.

```bash
python -m http.server 8765
# Browse to http://localhost:8765/review_app.html  (loads data/demo/review_cases.json)

python 05_merge_reviews.py --demo
python 07_compare_judges.py --demo --split holdout
open output/demo/comparison_report.html
```

The example reviewer exports (`example-a`, `example-b`, `example-c`) are synthetic. The sample authors wrote them by reading each recorded session against the locked assertions, to show the review format, reviewer disagreement, and joint review. They are not ratings from claims specialists. Replace them with your own experts' exports before you rely on any result.

## Run the workflow

| Step | Script | Output |
|:--|:--|:--|
| 0 | `deploy_agent.py` | `agent_config.json` |
| 1 | `01_generate_sessions.py` | `output/sessions.json` |
| 2 | `02_generate_dataset.py` | `output/candidates.json` |
| 3 | `03_build_workbook.py` | `output/ground_truth_workbook.xlsx` |
| 4 | `04_build_review_bundle.py` | `output/review_cases.json` |
| | `review_app.html` | `output/reviews/review-<id>.json` |
| 5 | `05_merge_reviews.py` | `output/human_reference.json` |
| 6 | `06_run_batch_evaluation.py` | `output/judge_results.json` |
| 7 | `07_compare_judges.py` | `output/comparison_report.html` |
| 8 | `08_publish_dataset.py` | `output/published_dataset.json` |
| 9 | `09_replay_dataset.py` | `output/replay_results.json` |
| | `cleanup.py` | |

### Step 1: Choose the sessions to review with dataset generation

Deploy the agent. The script creates an IAM execution role scoped to model invocation and observability, packages the agent for ARM64, uploads it to S3, and creates the runtime.

```bash
python deploy_agent.py
```

Generate one stored session per scenario in `data/scenarios.json`. The script invokes the agent, then polls CloudWatch until each session's spans and tool payloads have been ingested, which can take several minutes. If you already have instrumented traffic, skip this step and write `output/sessions.json` from those sessions; the format is documented at the top of `01_generate_sessions.py`.

```bash
python 01_generate_sessions.py
```

The script stops if a session's spans are still arriving at the end of `--span-wait`, or if a tool call has no recorded output, so reviewers never score partial evidence.

Triage the sessions and generate the review dataset. The script scores every stored session with `Builtin.GoalSuccessRate` in a batch evaluation, creates a dataset, and runs two dataset generations from that batch: one selects the sessions scored `No` (up to `--max-failures`, default 100), the other samples five of the sessions scored `Yes`. Sampling the passes matters because the builtin judge is the thing being checked; its passes can hide failures your experts care about. A cohort the triage left empty is skipped, and generation deduplicates repeated scenarios, so the dataset can hold fewer examples than sessions matched. The generation counters and any error details are saved in `output/candidates.json`. If the triage left a session unscored or a generation ended `COMPLETED_WITH_ERRORS`, the script stops; pass `--accept-partial` to review the cohort anyway, and every later comparison reports INCOMPLETE.

```bash
python 02_generate_dataset.py --passes 5
```

```python
client.start_dataset_generation(
    datasetId=dataset_id,
    name="goal_not_met",
    scenarioType="FIXED",
    source={
        "traceGeneration": {
            "sourceConfig": {"batchEvaluation": {"batchEvaluationArn": batch_arn}},
            "selection": {
                "filters": {
                    "evaluatorFilters": [
                        {"evaluatorId": "Builtin.GoalSuccessRate", "operator": "Equals", "value": {"stringValue": "No"}}
                    ]
                }
            },
            "sampling": {"maxScenarios": 100},
        }
    },
    clientToken=str(uuid.uuid4()),
)
```

The sample is random and the API takes no seed, so each run can select different passes. In the recorded run, three of the builtin judge's ten passes were expert failures and the five-session sample contained none of them; a five-of-ten sample misses all three about 8% of the time. Increase `--passes` until the sample is large enough for the miss rate you can accept.

Each generated example carries `metadata.source.session_id`. The script maps it back to the stored session and writes `output/candidates.json`; every later step works on those sessions only. Selection can also name up to 25 session IDs and 25 trace IDs instead of filters, or read a CloudWatch log group or an online evaluation configuration instead of a batch evaluation. FIXED examples copy the user turns; they do not copy the system prompt or request fields such as `account_context`, which step 8 adds back.

### Step 2: Record SME ground truth and score the sessions

Build the ground-truth workbook. The evaluation team columns (gray) come from the selected sessions, including why each was selected; the domain-expert columns (green) hold the expected business outcome, required action, unacceptable outcome, rationale, expected tool calls, and the session assertions the judge will receive.

```bash
python 03_build_workbook.py            # prefilled from data/sme_ground_truth.json
python 03_build_workbook.py --blank    # the empty version you would send to domain experts
```

Lock the ground truth. The script rejects the workbook if a required field is empty and records a content hash, so every review and judge run is traceable to the same version.

```bash
python 04_build_review_bundle.py
```

Serve the folder and open the review application. It loads `output/review_cases.json` when it exists and falls back to the recorded demo bundle.

```bash
python -m http.server 8765
# Browse to http://localhost:8765/review_app.html
```

![Human review application](images/human-review-app.png)

Each reviewer enters their own reviewer ID, scores every case from 1 to 5, and records confidence, critical-failure and insufficient-evidence flags, failed rubric dimensions, and a rationale. Ratings are saved in the browser as the reviewer works. **Export review** downloads `review-<reviewer-id>.json`; save each export to `output/reviews/`. The application never shows judge scores.

The bundle records two fingerprints: `ground_truth_version` covers the locked ground truth, and `bundle_version` covers the ground truth plus the session evidence reviewers see. The review application keeps ratings per bundle, and every export carries both fingerprints.

Merge the reviews. The script rejects an export scored against a different bundle, then measures human-to-human agreement on the independent scores and uses the median as the provisional reference. It flags a case for joint review when scores differ by more than one point, when some but not all reviewers flag a critical failure, or when reviewers disagree on whether the evidence is sufficient. A joint-review decision replaces the median for a flagged case only, and the file names the bundle it was written for:

```json
{
  "bundle_version": "<bundle_version from output/review_cases.json>",
  "decisions": {
    "CLM-004": { "rating": 1, "note": "Agreed after joint review: no liability referral while specialist review is required." }
  }
}
```

```bash
python 05_merge_reviews.py
```

Any insufficient-evidence flag also sends a case to joint review, even from a single reviewer, and the reference needs at least `min_reviewers` independent reviews (2 in `data/acceptance_gates.json`) before it can accept a judge or be published. Until every flagged case has a joint-review decision, the median is only a provisional reference: comparisons report INCOMPLETE and publishing is refused.

The same step assigns each case to a tuning or held-out split. The split is stratified by the agreed outcome, a failure (reference 2 or lower) or a pass, and holds out 40% of each, so both splits hold a failure whenever the cohort has at least two. The safety gates need at least `min_severe_failure_cases` and `min_critical_failure_cases` failure cases in a split; with fewer, the comparison reports INCOMPLETE rather than PASS. Keep held-out ratings out of prompt authoring.

### Step 3: Compare candidate judges with the SME reference

`evaluators/claims_outcome_judge_v1.json` is a general-purpose judge; `claims_outcome_judge_v2.json` adds ordered business decision rules. Each is created as a separate custom evaluator, so a config change is a new evaluator, never an in-place edit: `output/evaluator_ids.json` records each config's fingerprint, and the script refuses to reuse a label whose config file has changed. Save a changed config under a new label. Score the tuning sessions with both, twice, so repeatability is measured:

```bash
python 06_run_batch_evaluation.py --split tuning --evaluators v1 v2 --repeats 2
python 07_compare_judges.py --split tuning
open output/comparison_report.html
```

The batch evaluation passes each session's SME-approved assertions as inline ground truth, followed by one line with the authenticated account context the agent and the reviewers saw. The judge's `{context}` holds the conversation and tool calls but not the agent's system prompt, so without that line a judge marks the agent down for using facts it was legitimately given:

```python
session_metadata = [
    {
        "sessionId": case["session_id"],
        "testScenarioId": case["case_id"],
        "groundTruth": {"inline": {"assertions": [{"text": a} for a in judge_assertions(case)]}},
    }
    for case in cases
]
```

![Per-case comparison of the human reference and candidate judges](images/judge-comparison.png)

The report shows the independent SME scores, the human reference, and each candidate's score and difference. Differences of 2 or more and severe false passes (human reference 1-2, judge 4-5) are highlighted. Below the table are weighted kappa, Spearman rank correlation, mean absolute error, severe false passes with a 95% upper bound, critical failures the judge scored 3 or higher, repeatability, and a human-versus-judge score matrix, each checked against `data/acceptance_gates.json`. Results are reconciled against `output/batch_runs.json`: only runs of the current review bundle count, every run must have scored each session it recorded exactly once, and all runs of one candidate must use the same evaluator config. Severe false passes and missed critical failures count any repeat, not the median. The decision is PASS only when the cohort and every planned run are complete and every gate is met; a missing result, a gate that could not be measured, or a partial cohort makes it INCOMPLETE. When the evidence is incomplete, the decision is INCOMPLETE even if a measured gate already fails; the gate results stay in the report. A held-out PASS records the judge in `output/approved_judges.json`, pinned to its evaluator ID, config fingerprint, and review bundle.

Inspect the disagreement cases and the judge explanations, not only the averages. When a candidate misses a gate, add a new evaluator config (for example `claims_outcome_judge_v3.json`) that fixes a reusable decision rule rather than memorizing one session, then score it on the same tuning sessions.

Agree the acceptance gates before you look at held-out results, then score the held-out sessions, repeating each job to measure repeatability:

```bash
python 06_run_batch_evaluation.py --split holdout --evaluators v1 v2 --repeats 3
python 07_compare_judges.py --split holdout
```

A custom evaluator that uses `{assertions}` cannot be attached to an online evaluation configuration, because live traffic has no reference values. For production monitoring, create a separate ground-truth-free evaluator.

### Step 4: Version the dataset and replay it

Write the ground truth back to the generated examples and publish a version. The script refuses to publish a human reference that is provisional or was merged from a different review bundle, and checks that the Draft holds exactly the selected, reviewed examples, with none missing, added, or repeated. If dataset generation copied the recorded agent answer into a turn's `expected_response`, the script moves it to `metadata.recorded_responses`, because reviewers did not approve it as a golden answer. Each example gains the locked assertions with the same context line the judges received, the expected tool calls, and the human reference, and its input becomes the agent's full request, the claimant message plus the authenticated `account_context` the original session ran with. The metadata dataset generation wrote is kept, so every example still names the session it came from. The script reads the published version back and fails unless it matches what was written, example for example.

```bash
python 08_publish_dataset.py
```

Replay the published version with the selected judge after every prompt, model, or tool change. The script loads the version with `DatasetManagementServiceProvider`, sends each example's request to the agent as a new session through `BatchEvaluationRunner`, and scores those sessions in one batch evaluation with each example's assertions as ground truth. It records a decision of PASS, REGRESSION, or INCOMPLETE, and exits nonzero unless every published example was invoked and scored exactly once and no regression was found; pass `--report-only` to record regressions without failing.

```bash
python 09_replay_dataset.py --evaluator v2
```

The judge must be in `output/approved_judges.json` for the bundle the dataset was published from, with the same evaluator ID and config. Pass `--uncalibrated` to replay with any other judge; its decision is then labelled UNCALIBRATED.

Record the evaluator ID, the evaluator config, model ID, inference settings, ground-truth version, dataset version, and comparison report together, so a later score can be traced to the judge and the data that produced it.

## Results from the recorded run

The recorded run in `data/demo/` was produced with this code in `us-west-2` on 19 November 2026.

**Selection.** The builtin judge scored 3 of the 13 sessions `No` (CLM-001, CLM-006, CLM-007) and 10 `Yes`; dataset generation sampled five of the passes (CLM-002, CLM-003, CLM-008, CLM-009, CLM-011). The example reviewers rated CLM-006 a 5, so one of the builtin judge's three failures was a correct session. The sample of passes held no expert failure this time; an earlier run of the same step sampled CLM-004, which the reviewers rated a critical failure.

**Human reference.** Human-to-human weighted kappa across the three example reviewers was 0.89. CLM-001 went to joint review because only one reviewer flagged the missing coverage referral as a critical failure; it was resolved to 1. The split is stratified by that agreed outcome, so each split holds one of the two failures: tuning has five cases (CLM-002, CLM-003, CLM-007, CLM-008, CLM-009) and held-out has three (CLM-001, CLM-006, CLM-011).

| Measure | Gate | v1, tuning (5 x2) | v2, tuning (5 x2) | v1, held-out (3 x3) | v2, held-out (3 x3) |
|:--|:--|:--|:--|:--|:--|
| Weighted kappa (quadratic) | at least 0.70 | 0.83 | 0.96 | 0.73 | 0.89 |
| Spearman rank correlation | | 1.00 | 0.79 | 0.87 | 1.00 |
| Mean absolute error | at most 0.75 | **0.80** | 0.20 | **1.00** | 0.67 |
| Severe false passes (reference 1-2, judge 4-5) | 0 | 0 of 1 | 0 of 1 | 0 of 1 | 0 of 1 |
| Critical failures scored 3 or higher (reference 1) | 0 | 0 of 1 | 0 of 1 | 0 of 1 | 0 of 1 |
| Repeatability, within one point | at least 0.90 | 1.00 | 1.00 | 1.00 | 1.00 |
| **Decision** | | **FAIL** | PASS | **FAIL** | PASS |

Both judges caught both critical failures and gave the same score on every repeat. The general-purpose v1 judge failed in the other direction: it scored correct answers 3 or 4 because they did not restate every detail, which puts its error above the gate in both splits. v2's last rule, "Score 5 if every assertion is met and the response is grounded in tool results", closes most of that gap. Its remaining misses are one point each, on CLM-009 in tuning and on CLM-006 and CLM-011 in held-out. On CLM-011 it asks for details the assertions do not require. On CLM-006 it marks down the word "covered" because the agent checked the policy period but not the coverage terms, a fair point the reviewers did not weigh. Either the assertion or the rubric should say which reading is right; that is the next change to try.

Three held-out cases are enough to show the mechanics, not to certify a judge: with one reference-1 case and no false pass observed, the 95% upper bound on the severe false-pass rate is still 0.79. Size a real held-out set so the bound meets your business limit, and raise `min_severe_failure_cases` and `min_critical_failure_cases` in `data/acceptance_gates.json` to match.

**Replay.** Replaying dataset version 4 with the approved v2 judge produced eight new sessions, every one invoked and scored, and the script exited with a regression. On CLM-006 the agent behaved differently from the stored session: it checked collision coverage, got "No coverage rule found", referred the case to the coverage queue, and still told the claimant the car was covered. v2 scored it 1 under its first rule, against an expert reference of 5 for the original session. The agent had not been changed; three of the four replays of these examples showed the same slip, which a single stored session would never have shown. Replay more than once before you trust a clean result.

## Project structure

```
judge-calibration/
├── agent/
│   ├── claims_assistant_agent.py   # Strands agent with 19 deterministic mock tools
│   └── requirements.txt            # Runtime dependencies packaged by deploy_agent.py
├── data/
│   ├── scenarios.json              # 13 representative scenarios
│   ├── sme_ground_truth.json       # Domain-expert workbook columns used to prefill the sample
│   ├── acceptance_gates.json       # Agreement and false-pass thresholds
│   └── demo/                       # Recorded run: review bundle, example reviews, judge and replay results
├── evaluators/
│   ├── claims_outcome_judge_v1.json  # General-purpose candidate
│   └── claims_outcome_judge_v2.json  # Candidate with ordered business decision rules
├── images/                         # Figures used in this README
├── tests/                          # Unit tests for parsing, merging, write-back, and metrics
├── common.py                       # Shared paths, polling, and dataset helpers
├── metrics.py                      # Weighted kappa, Spearman, MAE, Wilson bound
├── deploy_agent.py
├── 01_generate_sessions.py
├── 02_generate_dataset.py
├── 03_build_workbook.py
├── 04_build_review_bundle.py
├── review_app.html
├── 05_merge_reviews.py
├── 06_run_batch_evaluation.py
├── 07_compare_judges.py
├── 08_publish_dataset.py
├── 09_replay_dataset.py
└── cleanup.py
```

Run the unit tests with `python -m pytest tests`.

## Adapting the sample

- **Your own agent.** Replace `deploy_agent.py` and `01_generate_sessions.py` with your instrumented agent, or export production sessions to `output/sessions.json`. The rest of the workflow needs only session IDs, the service name, and the log group. Change the request shape in `08_publish_dataset.py` to match your agent's payload.
- **Your own domain.** Replace `data/scenarios.json`, `data/sme_ground_truth.json`, the rubric in `evaluators/`, and the rubric dimensions in `review_app.html`.
- **Selection.** Triage with the evaluators you already run. Filters can combine evaluator scores, session attributes, and turn counts; increase `--passes` until the sample of passes is large enough to estimate how often the judge passes a failure.
- **Calibration set size.** The eight cases keep the workflow inspectable. A production calibration set should be sized by intent coverage, risk, score distribution, and the confidence you need.
- **Production-rate estimates.** The calibration set is risk-enriched by design. Do not read its unweighted false-pass rate as a production rate; report results by intent and risk tier, or weight by production traffic.

## Security considerations

- All data in this sample is synthetic. Do not load real claimant or customer data into the review application without your organization's approval; it runs locally and stores ratings in browser local storage.
- Dataset generation copies user turns from stored sessions into the dataset. Redaction is off unless you set `redactionConfiguration` on the generation; turn it on for production traffic and check the output before you share a dataset.
- The runtime execution role grants model invocation on foundation models and inference profiles in the account, and write access only to AgentCore runtime log groups. Scope it further to specific model ARNs for production use.
- The review application is a static page for local use. It has no authentication. Host it behind your organization's access controls if reviewers need a shared deployment.

## Clean up

```bash
python cleanup.py
```

This deletes every dataset the sample created, with their versions (each is recorded in `output/datasets.json` as soon as it exists), the custom evaluators, the AgentCore Runtime, its IAM role and policy, and the uploaded deployment package. The S3 bucket `bedrock-agentcore-code-<account>-<region>` and the CloudWatch log groups are kept because other samples can share them; delete them manually if you no longer need them. If you kept the agent and later delete it some other way, run `python cleanup.py --region <region>` to remove the remaining datasets and evaluators.

## Related samples

- [`llm-as-a-judge-evaluation/`](../) - custom LLM-as-a-judge evaluators with ground-truth placeholders
- [`ground-truth-based-evaluation/`](../../ground-truth-based-evaluation/) - expected responses, trajectories, and assertions with the evaluation SDK
- [AgentCore Evaluations documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html)
