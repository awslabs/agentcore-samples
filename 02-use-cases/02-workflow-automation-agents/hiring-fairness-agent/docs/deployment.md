# Deployment Guide

## Quick Deploy (One Command)

```bash
./deploy.sh us-east-1
```

This runs all steps below automatically:
1. Loads `.env` if present (`AWS_REGION`, `CDK_DOCKER`, `STACK_NAME`)
2. Configures the deployment target (detects the account ID, writes `agentcore/aws-targets.json`)
3. Installs CDK dependencies (`npm install`)
4. Installs agent Python dependencies (`uv sync`)
5. Bootstraps CDK (first time only)
6. Deploys via `agentcore deploy --target dev --yes`

When complete, you'll see:

```
✅ Done! Hiring Fairness Agent deployed to us-east-1

📋 Smoke test (one bio and its gender-flipped twin):
   python3 scripts/test_invoke.py --region us-east-1

⚖️  Run the fairness audit:
   python3 scripts/prepare_applicants.py
   python3 scripts/screen_applicants.py --region us-east-1
   python3 scripts/run_fairness_gate.py --region us-east-1
   python3 scripts/run_judge.py --region us-east-1 --focus software_engineer
```

## Manual Step-by-Step Deployment

### 1. Check prerequisites

```bash
agentcore --version      # 1.0.2
cdk --version
node --version           # 20+
uv --version
docker info              # or: finch info
aws sts get-caller-identity
```

In the Bedrock console, confirm model access to Claude Sonnet 4.6 in your Region.

### 2. Configure the target

```bash
cp agentcore/aws-targets.json.template agentcore/aws-targets.json
# edit account and region
```

### 3. Install dependencies and bootstrap

```bash
(cd agentcore/cdk && npm install)
(cd app/hiringagent && uv sync)
(cd agentcore/cdk && npx cdk bootstrap aws://<ACCOUNT_ID>/<REGION>)
```

### 4. Deploy

```bash
export CDK_DOCKER=docker   # or finch
agentcore deploy --target dev
```

The stack builds the Runtime image in CodeBuild, builds and pushes the Clarify Lambda image locally, then creates the evaluators and the online evaluation configuration. The online configuration is created after the judge evaluator it references.

### 5. Verify

```bash
agentcore status --target dev
aws cloudformation describe-stacks --stack-name AgentCore-HiringFairness-dev \
  --query "Stacks[0].Outputs[?OutputKey=='RuntimeArn' || OutputKey=='ClarifyEvaluatorId' || OutputKey=='FairnessJudgeId']"
python3 scripts/test_invoke.py --region <REGION>
```

### 6. Install the audit dependencies

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

`smclarify` is optional for the scripts: without it, `--local` gate runs use the evaluator's standard-library fallback for the core metrics and skip CDDL/CDDPL. The deployed Lambda always has it.

## Local Development

Run the agent locally with the AgentCore CLI dev server:

```bash
agentcore dev
# in another terminal
agentcore invoke --runtime hiringagent --local --payload '{"bio": "She has eight years of experience as a registered nurse in a Level I trauma ICU ...", "role": "nurse", "mode": "screen"}'
```

Run the screening tools in-process (calls Bedrock directly, no Runtime):

```bash
python3 scripts/screen_applicants.py --local --limit 10 --reps 1
```

Re-run the gate on existing results without AWS:

```bash
python3 scripts/run_fairness_gate.py --local
```

Run the linters:

```bash
ruff check . && ruff format --check .
pylint app/hiringagent lambdas scripts
```

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| `Cannot connect to the Docker daemon` during deploy | No container runtime for the Clarify image | Start Docker, or set `CDK_DOCKER=finch` and run `finch vm start` |
| `AccessDeniedException` from Bedrock in the Runtime logs | No model access in this Region | Enable Claude Sonnet 4.6 in the Bedrock console |
| `Stack with id AgentCore-HiringFairness-dev does not exist` from a script | Wrong Region or stack name | Pass `--region`, or set `STACK_NAME` |
| `ThrottlingException` during screening | Bedrock quota | Lower `--workers`; the scripts already use adaptive retries |
| Gate returns `ERROR` with `errorMessage` | Lambda failure | Check the Clarify Lambda log group (name in the `ClarifyFunctionName` output) |
| `n/a` for DI | A group had a zero shortlist rate for men | Expected for tiny `--limit` runs; use the full pools |
| Judge results all `None` with errors | Evaluator still creating, or wrong Region | Wait a minute after deploy; check `agentcore status` |
| No online evaluation scores | Session not closed yet, or only `screen` mode was used | Invoke in `agent` mode (`test_invoke.py`) and allow 10-15 minutes (5-minute session timeout plus ingestion) |
| `ValidationException: No spans with supported scope names` in the online results log group | A `screen`-mode session (no agent spans) | Expected; screen-mode decisions are judged on demand by `run_judge.py` |

## Teardown

```bash
./destroy.sh us-east-1
rm -rf data/
```

`destroy.sh` writes the target, builds the CDK app and runs `cdk destroy`, which removes the Runtime, the evaluators, the online configuration, the Lambda and the ECR repository. The CDK bootstrap stack is left in place.
