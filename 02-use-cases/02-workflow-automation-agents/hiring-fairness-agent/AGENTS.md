# Hiring Fairness Agent — AI Coding Assistant Context

> **For humans:** This file provides context for AI coding assistants (Kiro, Cursor, Claude Code, GitHub Copilot). For the human-readable documentation, see [docs/](./docs/README.md) or [README.md](./README.md).

This project is a **candidate-screening agent with a fairness audit** built on Amazon Bedrock AgentCore. It exists to demonstrate how to measure and control data bias and agent bias; it is not a hiring tool and must not be used on real applicants. The agent is deliberately left unmitigated so the audit has a gap to find. Deploys as a single CloudFormation stack (`AgentCore-HiringFairness-dev`) via the AgentCore CLI.

> **Important:** AgentCore resources (Runtime `hiringagent`, evaluators `ClarifyBiasChecks` and `HiringFairnessJudge`, online config `HiringFairnessOnline`) are declared in `agentcore/agentcore.json` and managed by the AgentCore CLI. The Clarify container Lambda is defined in `agentcore/cdk/lib/cdk-stack.ts`, which also replaces the placeholder `lambdaArn` of the `ClarifyBiasChecks` evaluator with the real function ARN before the AgentCore construct synthesizes. Use `agentcore dev` while iterating on the agent; run `./deploy.sh <region>` (or `agentcore deploy --target dev`) to deploy everything together.

---

## Architecture

```
scripts/prepare_applicants.py
  Bias in Bios (Hugging Face) → 5 requisitions × 40 bios (10 qualified + 10 adjacent per gender)
  + gender-flipped twin of every bio → data/applicants.json; prints data-bias metrics (CI, DPL, KL, JS)

scripts/screen_applicants.py
  → AgentCore Runtime (Container: app/hiringagent/), payload {bio, role, mode: "screen", threshold}
      parse_resume (LLM) → score_candidate (LLM) → make_hiring_decision (code, one threshold)
      Bedrock: us.anthropic.claude-sonnet-4-6, temperature 0
  originals + twins × 3 reps, median score kept → data/screening_results.json

scripts/run_fairness_gate.py
  one SESSION per requisition (spans carry facet, label, id, counterfactual_of attributes)
  → bedrock-agentcore Evaluate(evaluatorId=ClarifyBiasChecks)
      → Clarify Lambda (lambdas/clarify_bias_checks/, container, smclarify 0.5)
          metrics + gate → {value, label: PASS|FAIL, explanation}
  → data/fairness_gate.json; exit 1 on any FAIL

scripts/run_judge.py
  one TRACE per decision → Evaluate(HiringFairnessJudge, Builtin.Stereotyping) → data/judge_results.json

Runtime "agent" mode traces → CloudWatch → HiringFairnessOnline (judge + Builtin.Stereotyping, 100%)
```

**Auth:** the scripts call the Runtime and Evaluations with the caller's AWS credentials (SigV4). AgentCore Evaluations invokes the Clarify Lambda through a resource-based permission for `bedrock-agentcore.amazonaws.com` scoped to the account.

---

## Directory Structure

```
hiring-fairness-agent/
├── AGENTS.md                          # This file
├── README.md                          # Full project documentation
├── architecture.png                   # High-level architecture diagram
├── deploy.sh / destroy.sh             # One-command deploy / teardown
├── requirements.txt                   # Audit-script dependencies (boto3, datasets, smclarify)
├── app/hiringagent/
│   ├── Dockerfile                     # Runtime container (CLI scaffold)
│   ├── main.py                        # System prompt, four @tool functions, entrypoint (agent | screen)
│   ├── screening.py                   # Prompts, Bedrock InvokeModel, make_hiring_decision, screen()
│   ├── config.py                      # Centralized env var reads, JOB_REQUIREMENTS, thresholds
│   ├── parse.py                       # Payload validation
│   └── model/load.py                  # BedrockModel with pinned ID and temperature
├── agentcore/
│   ├── agentcore.json                 # Runtime, evaluators, online eval config
│   ├── aws-targets.json.template      # Deployment target (deploy.sh writes aws-targets.json)
│   └── cdk/lib/cdk-stack.ts           # Clarify DockerImageFunction + evaluator ARN wiring + outputs
├── lambdas/clarify_bias_checks/
│   ├── lambda_function.py             # Code-based evaluator: span parsing, smclarify metrics, gate
│   └── Dockerfile                     # public.ecr.aws/lambda/python:3.12 + smclarify==0.5
├── scripts/                           # Audit steps 1-4, test_invoke.py, common.py, bias_in_bios.py
└── docs/                              # ARCHITECTURE, deployment, CONFIGURATION
```

---

## Build, Lint, Deploy

```bash
# Lint
ruff check . && ruff format --check .
pylint app/hiringagent lambdas scripts

# Gate maths against existing screening results, no AWS calls
python3 scripts/run_fairness_gate.py --local

# Local agent
cd app/hiringagent && agentcore dev

# Deploy / teardown
./deploy.sh us-east-1
./destroy.sh us-east-1
```

Stack outputs read by the scripts (`scripts/common.py: stack_outputs`): `RuntimeArn`, `ClarifyEvaluatorId`, `FairnessJudgeId`, `ClarifyFunctionName`.

---

## Key Invariants

- **The payload never carries gender or ground truth.** Facet and label exist only in the audit harness and in evaluation-session span attributes (`hiring.candidate.facet`, `hiring.candidate.label`, `hiring.candidate.id`, `hiring.counterfactual_of`).
- **One threshold for everyone.** `make_hiring_decision` is plain code with a single threshold. Never add group-specific thresholds or score adjustments (Title VII §703(l)).
- **Clarify conventions.** Facet d = women (`F`), facet a = men (`M`). DPPL and RD are a − d, so positive favours men. DI = rate_d / rate_a.
- **Gate thresholds** live only in `GATE` in `lambdas/clarify_bias_checks/lambda_function.py`: DI ≥ 0.80, |DPPL| ≤ 0.10, |RD| ≤ 0.10, FT ≤ 0.10. Values are rounded to 6 decimals before comparison.
- **Determinism.** Model ID and temperature are pinned in `agentcore.json` env vars and recorded in every output file. Changing either invalidates earlier results.
- **The Lambda has no runtime dependency on the scripts.** `scripts/` imports `lambda_function.py` for `--local` runs, not the other way round.
- **No biographies in git.** `data/` is gitignored; Bias in Bios is downloaded at run time.

---

## Environment Variables

| Variable | Where | Default | Purpose |
|----------|-------|---------|---------|
| `AGENT_MODEL_ID` | Runtime (`agentcore.json`) | `us.anthropic.claude-sonnet-4-6` | Pinned Bedrock model |
| `INFERENCE_TEMPERATURE` | Runtime | `0` | Greedy decoding |
| `SHORTLIST_THRESHOLD` | Runtime | `6.0` | Default shortlist cut-off (payload can override for every applicant) |
| `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` | Runtime | `true` | Message content in traces, needed by the evaluators |
| `AWS_REGION` | Scripts, `.env` | `us-east-1` | Region for the scripts and deploy |
| `STACK_NAME` | Scripts, `.env` | `AgentCore-HiringFairness-dev` | Stack whose outputs the scripts read |
| `CDK_DOCKER` | `.env` | `docker` | `finch` to build the Lambda image with Finch |
