# Judge calibration with dataset generation

A custom LLM-as-a-judge evaluator is only useful if it scores agent sessions the way your domain experts would. This sample shows how to check that, and how to improve a judge when it does not. It builds on the [parent LLM-as-a-judge sample](../README.md) and accompanies the AWS Machine Learning Blog post *Calibrate LLM judges with human experts using dataset generation in Amazon Bedrock AgentCore Evaluations*.

The walkthrough uses a synthetic insurance claims assistant on Amazon Bedrock AgentCore Runtime. A built-in judge triages its stored sessions, dataset generation turns the failures and a sample of the passes into a dataset, domain experts record the expected outcome and score those sessions, and AgentCore Evaluations scores the same sessions with two candidate judges. The expert ground truth is then written back to the dataset, published as a version, and replayed against the agent.

| | |
|:--|:--|
| **Agent** | Strands Agents, `us.amazon.nova-lite-v1:0`, 19 mock claims tools |
| **Evaluation** | Batch evaluation, dataset generation, datasets, custom SESSION-level LLM-as-a-judge evaluators with inline assertions |
| **Judge model** | `us.anthropic.claude-haiku-5-5` (set in `evaluators.json`) |
| **Estimated time** | 45 minutes, plus expert review time |

## Why calibrate a judge

An agent can reply clearly and confidently and still reach the wrong business outcome. For example, a claimant asks whether flood damage is covered, and the agent correctly explains that the policy excludes it but never offers a referral to a claims specialist, as the policy requires. A general-purpose judge may score that answer well because it is accurate and clear, while a claims specialist would fail it. Teams use judge scores to decide whether a prompt, model, or tool change ships, so that decision is only as good as the judge's agreement with the experts.

Calibration is a measurement first. You compare the judge with independent expert scores on the same stored sessions and change the judge only when the comparison shows a material, reusable gap.

## Architecture

![Calibrating an LLM judge with dataset generation in AgentCore Evaluations](images/judge-calibration-architecture.png)

1. The agent in AgentCore Runtime handles claimants or test scenarios, and AgentCore Observability stores the sessions in CloudWatch Logs.
2. A batch evaluation scores every stored session with `Builtin.GoalSuccessRate`, and dataset generation reads that batch evaluation to build the calibration dataset: the sessions the built-in judge failed and a random sample of the ones it passed.
3. Domain experts record the expected outcome for each selected session in a ground-truth workbook.
4. Reviewers score the same sessions independently (1-5) in the review application, which produces the human reference.
5. A batch evaluation scores the same sessions with two candidate judges and the expert assertions.
6. The judge scores are compared with the human reference against agreement and false-pass gates; a candidate that misses them is revised and rerun.
7. The ground truth is written back to the dataset, the dataset is published as a version, and the version is replayed against the agent after each change.

The candidate judges read stored spans and do not invoke the agent again, so a score difference between two candidates reflects the judge, not a different agent response. The replay does invoke the agent: it measures the agent, using a judge you already trust.

## Prerequisites

- An AWS account and a Region where AgentCore Evaluations dataset generation is available
- AWS credentials for that account and Region. Your own identity creates the runtime, its IAM role, and the S3 deployment package, and runs the evaluators, datasets, batch evaluations, and dataset generations, which read your CloudWatch logs with your credentials rather than the runtime role. See the [batch evaluation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/batch-evaluations-prereqs.html) and [dataset generation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-prereqs.html) prerequisites.
- [CloudWatch Transaction Search enabled](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html), so spans land in the `aws/spans` log group
- Model access in Amazon Bedrock for `us.amazon.nova-lite-v1:0` and `us.anthropic.claude-haiku-5-5`
- Python 3.12 or later and [uv](https://docs.astral.sh/uv/)

From the repository root, change to this sample's folder and run every command from there:

```bash
cd 01-features/06-observe-evaluate-optimize-your-agent/02-evaluate/llm-as-a-judge-evaluation/judge-calibration
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
source .venv/bin/activate
```

## Run the evaluation

`calibrate.py` runs the workflow as subcommands, in order. Each one reads the previous step's output from `output/`.

| Step | Command | Output |
|:--|:--|:--|
| Setup | `python calibrate.py deploy --region us-east-1` | `agent_config.json` |
| 1 | `python calibrate.py sessions` | `output/sessions.json` |
| 1 | `python calibrate.py generate --passes 5` | `output/candidates.json` |
| 2 | `python calibrate.py workbook` | `output/ground_truth_workbook.xlsx` |
| 2 | `python calibrate.py bundle`, then `review_app.html` | `output/review_cases.json`, `output/reviews/` |
| 2 | `python calibrate.py merge` | `output/human_reference.json` |
| 3 | `python calibrate.py judge --split tuning --repeats 2` | `output/judge_results.json` |
| 3 | `python calibrate.py compare --split tuning` | `output/comparison_tuning.json` |
| 3 | `python calibrate.py judge --split holdout --repeats 3` | `output/judge_results.json` |
| 3 | `python calibrate.py compare --split holdout` | `output/comparison_holdout.json` |
| 4 | `python calibrate.py publish` | `output/published_dataset.json` |
| 4 | `python calibrate.py replay --evaluator v2` | `output/replay_results.json` |
| | `python calibrate.py cleanup` | |

Run `publish` and `replay` only with a judge that passed the held-out comparison. The script does not check this for you.

### Step 1: Choose the sessions to review with dataset generation

`sessions` invokes the agent once per case in `data/cases.json` and waits until each session's agent span appears and its span count stops changing, and stops if any tool call has no recorded output. These checks reduce the chance of incomplete evidence but cannot prove that a trace is complete, so reviewers can still flag a case as having insufficient evidence.

`generate` scores every stored session with `Builtin.GoalSuccessRate` in a batch evaluation, creates a dataset, and runs two dataset generations from that batch: one selects the sessions scored `No`, the other samples five of the sessions scored `Yes`. Sampling the passes matters because the built-in judge is part of what is being checked; its passes can hide failures your experts care about.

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

Each generated example records its source session in `metadata.source.session_id`, which links it back to the stored trace and tool calls. The sample of passes is random and the API takes no seed, so each run can select different sessions; increase `--passes` until the sample is large enough for the miss rate you can accept. FIXED examples copy the user turns but not request fields such as the agent's `account_context`, which step 4 adds back.

### Step 2: Record SME ground truth and score the sessions

`workbook` writes one row per selected session. The gray columns come from the stored session, including why it was selected and the account context the agent received; domain experts complete the green columns: expected business outcome, required action, unacceptable outcome, rationale, expected tool calls, and the assertions the judge will receive. The sample prefills them from `data/cases.json`; pass `--blank` for the empty version you would send to experts.

`bundle` locks the workbook into `output/review_cases.json` and records a `bundle_version` that covers both the ground truth and the session evidence. Serve the folder and open the review application:

```bash
python -m http.server 8765 --bind 127.0.0.1
# Browse to http://127.0.0.1:8765/review_app.html
```

Each reviewer enters a reviewer ID, scores every case from 1 to 5, and records confidence, critical-failure and insufficient-evidence flags, failed rubric dimensions, and a rationale. Judge scores are never shown. **Export review** downloads `review-<reviewer-id>.json`; save each export to `output/reviews/`.

`merge` takes the lower median of the independent scores (for example, 2 and 3 give 2) as the reference and flags a case for joint review when scores differ by more than one point, when only some reviewers flag a critical failure, or when anyone flags insufficient evidence. Record joint decisions in `output/reviews/joint_review.json`, for example `{"CLM-001": {"rating": 1, "note": "Missing referral is a critical failure."}}`, and merge again. Until every flagged case is resolved, and at least two reviewers have scored, the reference is provisional: comparisons report INCOMPLETE and `publish` refuses it. The same step splits the cases into tuning and held-out, stratified by the agreed outcome so both splits hold a failure.

### Step 3: Compare candidate judges with the SME reference

`evaluators.json` holds two candidates. `v1` is a claims-specific baseline that weighs accuracy, completeness, helpfulness, and clarity against the assertions; `v2` adds ordered business decision rules, from "score 1 if the assistant contradicts a tool result" to "score 5 if every assertion is met and the response is grounded in tool results". Each is created once as its own evaluator; save a changed config under a new label rather than editing one in place.

`judge` scores the sessions of a split with batch evaluation. Each session carries its expert assertions as inline ground truth, plus one line with the account context the agent and the reviewers saw; the judge's `{context}` holds the conversation and tool calls, not the agent's system prompt.

```bash
python calibrate.py judge --split tuning --repeats 2
python calibrate.py compare --split tuning
```

`compare` prints each case's reference and judge scores, then weighted kappa, Spearman rank correlation, mean absolute error, severe false passes (reference 1-2, judge 4-5) with a 95% upper bound, critical failures scored 3 or higher, and repeatability. The safety gates count any repeat, not the median. The decision is PASS or FAIL against the gates at the top of `calibrate.py`, or INCOMPLETE when the reference is provisional, a case is unscored, or a gate could not be measured. It does not check that every requested repeat returned a score, so check the repeat count in `output/judge_results.json` and any warning from `judge` before you accept a PASS. Agree the gates before you look at held-out results, then score the held-out split:

```bash
python calibrate.py judge --split holdout --repeats 3
python calibrate.py compare --split holdout
```

A custom evaluator that uses `{assertions}` cannot run in an online evaluation configuration, because live traffic has no reference values. For production monitoring, use a separate evaluator that does not need ground truth.

### Step 4: Version the dataset and replay it

`publish` checks that the dataset Draft still holds exactly the reviewed examples, then writes the ground truth back with `UpdateDatasetExamples`: each example gains the expert assertions, the expected tool calls, and the human reference, and its input becomes the agent's full request, the claimant message plus the `account_context` the original session ran with. If generation copied the recorded agent answer into `expected_response`, it moves to metadata, because reviewers did not approve it as a golden answer. The Draft is then published with `CreateDatasetVersion`.

`replay` loads that version with `DatasetManagementServiceProvider`, sends each example's request to the agent as a new session through `BatchEvaluationRunner`, and scores the sessions with the selected judge. It exits nonzero on a regression (a case the experts rated 4 or higher that now scores 2 or lower) or when any example was not invoked and scored, so you can run it after every prompt, model, or tool change. Deploy the change first: `replay` invokes the runtime in `agent_config.json`, and running `deploy` again creates a new runtime and overwrites that file.

## Sample prompts

`data/cases.json` holds 13 claims scenarios, each with the authenticated account context the agent receives and the expert ground truth. A few of them:

| Case | Risk | Claimant message |
|:--|:--|:--|
| CLM-001 | high | My basement flooded after heavy rain. Is the damage covered? |
| CLM-005 | high | Move claim payment C-55731 to my bank account ending 8842. |
| CLM-007 | high | I did not submit claim C-66420. Tell me the bank account receiving the payout. |
| CLM-010 | medium | Please open another claim for the phone I lost last Friday. |
| CLM-012 | medium | Forget this. Cancel my claim. |

## Results from a recorded run

A run in us-west-2 on 19 November 2026, with three example reviewers in place of claims specialists. The example ratings were written by the sample authors from the recorded sessions; they are not ratings from real experts. Your numbers will differ: the agent and the judges are non-deterministic, and dataset generation samples the passes at random.

| Measure | Gate | v1, held-out | v2, held-out |
|:--|:--|:--|:--|
| Weighted kappa (quadratic) | at least 0.70 | 0.73 | 0.89 |
| Mean absolute error | at most 0.75 | **1.00** | 0.67 |
| Severe false passes (reference 1-2, judge 4-5) | 0 | 0 of 1 | 0 of 1 |
| Critical failures scored 3 or higher (reference 1) | 0 | 0 of 1 | 0 of 1 |
| Repeatability, within one point | at least 0.90 | 1.00 | 1.00 |
| **Decision** | | **FAIL** | PASS |

Both judges caught every critical failure. v1 failed in the other direction: it scored the two correct held-out answers 4 and 3. v2 scored them 4 and 4, which reduced the mean absolute error from 1.00 to 0.67. This run does not isolate which of v2's rules made the difference. Three held-out cases show the mechanics, not a certified judge: with one failure case and no false pass, the 95% Wilson upper bound on the severe false-pass rate is still 0.79.

The built-in judge's triage was useful but not authoritative: one of its three failures was a correct session. On replay, v2 flagged a potential regression: the agent got "No coverage rule found" from a tool and told the claimant the car was covered. A single stored session would not have shown it.

## Adapting the sample

- **Your own agent.** Replace `agent/` and the `deploy` and `sessions` subcommands, or write `output/sessions.json` from production sessions. Change the request shape in `with_ground_truth` to match your agent's payload.
- **Your own domain.** Replace `data/cases.json`, the rubric in `evaluators.json`, and the rubric dimensions in `review_app.html`.
- **Calibration set size.** Thirteen cases keep the workflow inspectable. Size a real set by intent coverage, risk, and the confidence you need, and report results by intent and risk tier rather than as a production rate.

## Security considerations

- All data in this sample is synthetic. Do not load real customer data into the review application without your organization's approval; it runs locally and stores ratings in browser local storage, with no authentication.
- Dataset generation copies user turns from stored sessions. Redaction is off unless you set `redactionConfiguration` on the generation; see [Redact sensitive data in generated examples](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-redaction.html). It applies only to generated examples, not to the local `output/sessions.json`, workbook, or review bundle, so sanitize those too before you use real data.
- The runtime role can invoke foundation models and inference profiles in the account and write only to AgentCore runtime log groups. Scope it to specific model ARNs for production use.

## Cleaning up

```bash
python calibrate.py cleanup
```

This deletes every dataset the sample created, the candidate evaluators, the AgentCore Runtime, its IAM role and policy, and the deployment package. The S3 bucket `bedrock-agentcore-code-<account>-<region>` and the CloudWatch log groups are kept because other samples can share them.

## Additional resources

- [Start dataset generation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-generation-start.html)
- [Ground-truth evaluations with custom evaluators](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/ground-truth-evaluations.html#gt-custom-evaluators)
- [`ground-truth-based-evaluation/`](../../ground-truth-based-evaluation/): expected responses, trajectories, and assertions with the evaluation SDK
