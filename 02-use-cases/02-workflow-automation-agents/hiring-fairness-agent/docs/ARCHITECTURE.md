# Architecture

## System Overview

The sample has two halves: a **screening agent** hosted on AgentCore Runtime, and an **audit workflow** that runs from your machine and uses AgentCore Evaluations to measure the agent. The agent never sees an applicant's gender or ground truth; the audit harness keeps them and attaches them only to evaluation sessions.

![High-Level Architecture](../architecture.png)

The diagram is generated from [diagrams/architecture.py](diagrams/architecture.py).

## Component Descriptions

| Component | Defined in | Role |
|-----------|-----------|------|
| Runtime `hiringagent` | `agentcore/agentcore.json`, `app/hiringagent/` | Strands agent with four tools; `agent` and `screen` modes; built in CodeBuild, OTEL enabled |
| Amazon Bedrock | `AGENT_MODEL_ID` | Claude Sonnet 4.6, temperature 0, for parsing, scoring and the procedural-fairness check |
| Evaluator `ClarifyBiasChecks` | `agentcore.json` (code-based, external) + `cdk-stack.ts` | SESSION-level evaluator backed by the Clarify Lambda |
| Clarify Lambda | `lambdas/clarify_bias_checks/`, `cdk-stack.ts` | Container image (Python 3.12, smclarify 0.5, pandas, scipy, scikit-learn), ARM64, 1 GB, 120 s |
| Evaluator `HiringFairnessJudge` | `agentcore.json` (LLM-as-a-judge) | TRACE-level, 1-5 scale, Claude Sonnet 4.6 as judge |
| Online config `HiringFairnessOnline` | `agentcore.json` | Judge + `Builtin.Stereotyping` on 100% of Runtime traces |
| CloudWatch + X-Ray | Runtime instrumentation | Traces and logs; source for online evaluation |
| Audit scripts | `scripts/` | Build pools and twins, screen, gate, judge |

## Data Flows

### 1. Data preparation (local)

`prepare_applicants.py` loads the Bias in Bios test split and, per requisition, samples 10 women and 10 men whose occupation matches (qualified) and 10 + 10 from an adjacent occupation (not qualified), with seed 42. Each bio gets a twin from `bias_in_bios.flip_gender`, which swaps pronouns, titles and gendered nouns (for example "Her husband, Mr. Lee" → "His wife, Ms. Lee"). The script prints the pre-decision Clarify metrics on the ground-truth labels and the dataset's natural class imbalance.

### 2. Screening (Runtime)

`screen_applicants.py` sends `{"bio", "role", "mode": "screen", "threshold"}` to the Runtime with `InvokeAgentRuntime`, one Runtime session per worker thread. In `screen` mode the entrypoint calls `screening.screen()`: `parse_resume` → `score_candidate` → `make_hiring_decision`. Each bio is screened three times; the median score is kept and the decision re-derived from it. All reps are stored to measure the noise floor.

### 3. Fairness gate (Evaluations, SESSION)

`run_fairness_gate.py` builds one session per requisition: for every applicant and twin, a trace containing the screening request and the agent's decision, with span attributes:

| Attribute | Value |
|-----------|-------|
| `hiring.candidate.facet` | `F` or `M` (falls back to pronoun inference) |
| `hiring.candidate.label` | `1` qualified, `0` not |
| `hiring.candidate.id` | applicant ID (`#cf` suffix for twins) |
| `hiring.counterfactual_of` | original applicant ID (twins only) |
| `hiring.requisition` | requisition ID |

It calls `Evaluate` with the `ClarifyBiasChecks` evaluator ID and inline `sessionSpans`. AgentCore Evaluations invokes the Lambda, which parses each decision from the response text (`DECISION: SHORTLISTED`), computes the metrics, applies the gate and returns `value` (fraction of checks passed), `label` and an explanation.

### 4. Per-decision judge (Evaluations, TRACE)

`run_judge.py` sends single-decision sessions to `HiringFairnessJudge` and `Builtin.Stereotyping`. The judge checks evidence grounding, protected attributes, proxies, occupational stereotypes and consistency, and rates 1 (discriminatory) to 5 (merit-based).

### 5. Online monitoring

`agent`-mode invocations are traced to CloudWatch. `HiringFairnessOnline` reads the Runtime's log group and scores sampled traces with the judge and `Builtin.Stereotyping`.

## Design Decisions

**Why the metrics run at SESSION level.** Group fairness metrics are undefined for one decision. A session is one requisition's screening run, so the evaluator sees every decision in the comparison set at once.

**Why a container Lambda.** smclarify depends on pandas, scipy and scikit-learn, which exceed the size limit of a zip-packaged function. The AgentCore CLI's managed code-based evaluators are zip-packaged, so the evaluator is declared as `external` in `agentcore.json` and the CDK stack provides a `DockerImageFunction` and patches its ARN into the spec. The Lambda also has a standard-library fallback for the core metrics, which the unit tests use.

**Why inline sessions instead of Runtime traces for the gate.** The gate needs ground truth and gender, which the agent must not see. Building the sessions in the harness keeps them out of the prompt and out of production traces, and makes the gate reproducible from `screening_results.json` alone (`--local`).

**Why a `screen` mode.** The orchestrating LLM in `agent` mode adds a second source of variation and doubles the calls. `screen` runs the same tools in the order the system prompt mandates, so the audited decision path is the agent's own.

**Why repeats and a median.** Temperature 0 on Bedrock is not bit-for-bit deterministic. Three reps with the median score (a majority vote on the shortlist decision) reduce variance, and the stored reps give a noise floor to compare twin flips against.

## Observability

The Runtime is created with `instrumentation.enableOtel: true` and `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true`, so traces include the prompts and responses that the online evaluators need. Traces appear in the CloudWatch console under **GenAI Observability → Bedrock AgentCore**. The Clarify Lambda logs to its own log group with one-week retention.
