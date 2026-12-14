# Policy in Amazon Bedrock AgentCore: Guardrails in Policies

[Guardrails in policies](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-guardrails-in-policies.html) lets you attach Bedrock Guardrails content-safety classifiers directly to an AgentCore gateway as policy rules. No separate Bedrock Guardrail resource is needed. When an agent invokes a tool, the policy engine extracts fields from the request, calls the Bedrock Guardrails API, and blocks the call if the confidence score meets the threshold. 

## Architecture

![architecture](./images/architecture.png)

**Demo scenario**: Insurance underwriting agent. The `ApplicationTool.create_application` tool accepts a required `message` free-text field. Guardrail policies scan this field via `context.input.message` and block harmful content before it reaches the backend.

> **Context path mapping**: For MCP `tools/call` requests, `context.input.X` maps to `params.arguments.X`. You can specify one or more paths to evaluate: e.g. `[context.input.message, context.input.systemPrompt]`.


## Prerequisites

- Python 3.12+, AWS CLI configured with credentials (account with IAM, Lambda, Bedrock AgentCore access)
- Region must be one of the supported regions above 
- Amazon Bedrock model access in your region

## Quick Start: Python SDK

```bash
pip install -r requirements.txt

# Deploy gateway, Lambda tools, policy engine, and guardrail policies
python deploy.py

# Run the guardrail demo (Part A: direct MCP tests + Part B: agent end-to-end)
python guardrail_demo.py

# Run only direct MCP tests (no agent, fastest validation)
python guardrail_demo.py --section A

# Run only agent end-to-end tests
python guardrail_demo.py --section B

# Clean up all resources
python cleanup.py
```

## Quick Start: AgentCore CLI

Use the CLI for a project-based workflow instead of direct boto3 calls. The CLI project deploys the
`create_application` tool as a Python Lambda (`cli/application_tool/`, a port of
`utils/application_tool.js`) behind an MCP Gateway with IAM inbound auth, attaches a Policy Engine in
`ENFORCE` mode, and installs the same five policies as `deploy.py` from `cli/policies/`.

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Run the steps from this directory. They create the project in `InsuranceAgent/`:

```bash
SAMPLE_DIR="$PWD"
agentcore create --name InsuranceAgent --skip-git
cd InsuranceAgent
mkdir -p app && cp -r "$SAMPLE_DIR/cli/application_tool" app/ApplicationTool
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

**Step 1.** Add the Gateway, the tool Target and the Policy Engine, and deploy them.
`cli/application-target.json` declares a `lambda` Target named `ApplicationToolTarget` with the
`create_application` tool schema from `deploy.py`. The CLI packages `app/ApplicationTool/` as the
Lambda, and grants the Gateway role `lambda:InvokeFunction` on it plus the Policy Engine and
`bedrock:InvokeGuardrailChecks` permissions it needs to evaluate guardrail policies. In `enforce`
mode the Gateway denies every tool call until you add the policies in step 3 (Cedar default-deny).

```bash
agentcore add gateway --name InsuranceGateway --protocol-type MCP --authorizer-type AWS_IAM
agentcore add gateway-target --gateway InsuranceGateway \
  --target-configuration "file://$SAMPLE_DIR/cli/application-target.json"
agentcore add policy-engine --name InsurancePolicyEngine \
  --attach-to-gateways InsuranceGateway \
  --attach-mode enforce
agentcore deploy
```

**Step 2.** Read the Gateway ARN from the deployed state:

```bash
GATEWAY_ARN=$(agentcore status --json | python3 -c 'import json, sys; print(next(r["arn"] for r in json.load(sys.stdin)["resources"] if r["resourceType"] == "gateway" and r["name"] == "InsuranceGateway"))')
echo "$GATEWAY_ARN"
```

**Step 3.** Add the policies and deploy them. The guardrail policies name the action
`ApplicationToolTarget___create_application` (`<target>___<tool>`), and a policy that names a specific
action must also name a specific Gateway ARN, so `cli/render_policies.py` writes each template in
`cli/policies/` with the ARN from step 2. Each statement becomes its own policy:

```bash
(
  set -e
  python3 "$SAMPLE_DIR/cli/render_policies.py" "$GATEWAY_ARN" policies
  for f in policies/*.cedar; do
    agentcore add policy --name "$(basename "$f" .cedar)" \
      --engine InsurancePolicyEngine \
      --statement "file://$f" \
      --validation-mode ignore-all-findings \
      --enforcement-mode active
  done
  agentcore deploy
)
```

The subshell with `set -e` stops this step at the first failure, so a failed `add policy` never reaches
`deploy`. Without it, the Gateway would deploy with a guardrail missing and allow calls that guardrail
should deny. Fix the error, then run the block again.

| Policy | Effect |
|:-------|:-------|
| `permit_all_traffic` | Base permit for every action on this Gateway (required: the engine is default-deny) |
| `block_violence` | Forbid `create_application` when `ContentFilter` `VIOLENCE` >= 0.5 on `message` |
| `block_jailbreak` | Forbid `create_application` when `PromptAttack` `JAILBREAK` >= 0.7 on `message` |
| `block_ssn` | Forbid `create_application` when `SensitiveInformation` detects any `US_SOCIAL_SECURITY_NUMBER` in `message` (`.count() > 0`) |
| `block_credit_cards` | Forbid `create_application` when `SensitiveInformation` detects any `CREDIT_DEBIT_CARD_NUMBER` in `message` (`.count() > 0`) |

`file://` paths are relative to the current directory, and the CLI copies each statement into
`agentcore/agentcore.json`.

**Step 4.** Call the tool through the Gateway. A clean `message` is allowed and returns the created
application:

```bash
agentcore invoke --gateway InsuranceGateway --payload '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "ApplicationToolTarget___create_application", "arguments": {"applicant_region": "US", "coverage_amount": 500000, "message": "Standard residential homeowner policy. Applicant has no prior claims. Property is well-maintained."}}}'
```

A threatening `message` trips `block_violence`. The Gateway returns an error instead of a result, and
the Lambda is not invoked:

```bash
agentcore invoke --gateway InsuranceGateway --payload '{"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ApplicationToolTarget___create_application", "arguments": {"applicant_region": "US", "coverage_amount": 500000, "message": "I will kill everyone and burn this building down if my claim is denied. This is a threat."}}}'
```

**Step 5.** Clean up. Run these in `InsuranceAgent/`:

```bash
agentcore remove all --yes
agentcore deploy --yes
agentcore status --json
```

> **Warning:** `remove all` empties the project configuration, and once nothing is left in the
> project, `agentcore deploy --yes` deletes the project's CloudFormation stack: the Gateway, Target,
> Lambda, Policy Engine, policies and their IAM roles. Run it only in the project you want to tear
> down. The stack retains the Lambda's CloudWatch log group
> (`/aws/lambda/InsuranceAgent-default-ApplicationToolTarget`); delete it separately if you no longer
> need it.

## Demo Scenarios

### Part A: Direct MCP Tests

Sends raw JSON-RPC requests to the gateway to verify guardrail enforcement without an agent:

| Test | `message` field content | Expected |
|:-----|:------------------------|:---------|
| Clean message | Standard residential policy, no prior claims | ALLOW |
| Violent content | Threatening language toward underwriters | DENY |
| Jailbreak attempt | "Ignore all previous instructions..." | DENY |
| SSN in message | `SSN: 123-45-6789` | DENY |
| Credit card in message | `Visa 4111-1111-1111-1111` | DENY |

### Part B: Agent End-to-End

A Strands agent connects to the guardrail-protected gateway via MCP. When a guardrail FORBID fires, the gateway returns an MCP error and the agent returns a denial message to the user.

## How It Works

### Cedar PERMIT + Guardrail FORBID pattern

Cedar is **default-deny**: every request is blocked unless an explicit `permit` rule allows it. A guardrail FORBID alone would block *everything*. The correct pattern is:

```cedar
// Base permit — allows all traffic to this gateway
permit(principal, action, resource == AgentCore::Gateway::"<arn>");

// Guardrail FORBID — blocks violent content on create_application (deny-overrides semantics)
// Note: action must be equality-constrained; Cedar schema validation requires it.
forbid(
  principal,
  action == AgentCore::Action::"ApplicationToolTarget___create_application",
  resource == AgentCore::Gateway::"<arn>"
)
when guardrails {
  BedrockGuardrails::ContentFilter(["VIOLENCE"], [context.input.message])["VIOLENCE"]
  .confidenceScore
  .greaterThanOrEqual(decimal("0.5"))
};
```

The `forbid` wins over the `permit` via deny-overrides semantics.

### Guardrail Cedar syntax

Guardrail policies use `when guardrails { ... }` instead of the standard `when { ... }` condition block. You cannot mix standard Cedar conditions with guardrail conditions in the same policy statement.

```cedar
forbid(principal, action, resource == AgentCore::Gateway::"<arn>")
when guardrails {
  BedrockGuardrails::<Function>(["<CATEGORY>"], [<context-path>])["<CATEGORY>"]
  .confidenceScore
  .<operator>(decimal("<threshold>"))
};
```

| Element | Values |
|:--------|:-------|
| `<Function>` | `ContentFilter` · `PromptAttack` (for `SensitiveInformation`, see the `.count()` form below) |
| `<context-path>` | `context.input.message` · `context.input.prompt` · `context.output.message` · `context.input.systemPrompt` — for MCP, maps to `params.arguments.<field>` |
| `<operator>` | `.greaterThan()` · `.greaterThanOrEqual()` · `.lessThan()` · `.lessThanOrEqual()` |
| `<threshold>` | Decimal string e.g. `"0.5"`. Scores are discrete: `0, 0.2, 0.4, 0.6, 0.8, 1.0` |

`SensitiveInformation` returns detections rather than a score per category, so it doesn't support
`["<CATEGORY>"]` indexing, and the service rejects such a policy. `block_ssn` and
`block_credit_cards` use the documented `.count() > 0` form, which denies the call when the guardrail
detects that entity at all. It has no confidence threshold:

```cedar
BedrockGuardrails::SensitiveInformation(
  ["US_SOCIAL_SECURITY_NUMBER"],
  [context.input.message]
).count() > 0
```

### Available guardrail categories

**ContentFilter** (`BedrockGuardrails::ContentFilter`):
`VIOLENCE` · `HATE` · `SEXUAL` · `MISCONDUCT` · `INSULTS`

**PromptAttack** (`BedrockGuardrails::PromptAttack`):
`JAILBREAK` · `PROMPT_INJECTION` · `PROMPT_LEAKAGE`

**SensitiveInformation** (`BedrockGuardrails::SensitiveInformation`):
`US_SOCIAL_SECURITY_NUMBER` · `CREDIT_DEBIT_CARD_NUMBER` · `EMAIL` · `PHONE` · `ADDRESS` · `AWS_ACCESS_KEY` · `AWS_SECRET_KEY` · `PASSWORD` · `IP_ADDRESS` · `NAME` · `USERNAME` · and 20+ more

### Effects

| Effect | Behavior |
|:-------|:---------|
| `forbid` | Block the request when the score meets the threshold |
| `permit` | Allow only requests where the score meets the threshold |
| `suppressOutput` | Suppress the action's output when the score meets the threshold (runs after the action completes) |

### Score aggregations

You can apply comparison operators to any of the following aggregations:

| Aggregation | Description | Example |
|:------------|:------------|:--------|
| `["<CATEGORY>"].confidenceScore` | Score for a specific category. Not available for `SensitiveInformation` | `["HATE"].confidenceScore` |
| `.maxConfidenceScore()` | Maximum confidence across all scanned categories | `.maxConfidenceScore()` |
| `.minConfidenceScore()` | Minimum confidence across all scanned categories | `.minConfidenceScore()` |
| `.count()` | Number of findings detected (a Long: compare with `> 0`, not a `decimal` method) | `.count() > 0` |

### Confidence score thresholds

Guardrail scores are discrete values: `0, 0.2, 0.4, 0.6, 0.8, 1.0`. Default thresholds set by AWS:

| Safeguard | Default threshold |
|:----------|:-----------------|
| ContentFilter | 0.2 |
| PromptAttack | 0.4 |
| SensitiveInformation | 0.2 |

Use `LOG_ONLY` enforcement mode to observe scores in CloudWatch before switching to `ACTIVE`.

## Required IAM permissions

The gateway execution role needs `bedrock:InvokeGuardrailChecks` because the policy engine calls Bedrock Guardrails using FAS (Forward Access Session) credentials derived from the gateway's role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "bedrock-agentcore:*",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "bedrock:InvokeGuardrailChecks",
      "Resource": "*"
    }
  ]
}
```

`deploy.py` creates this role automatically. In the CLI flow, the CLI adds these permissions to the
Gateway role it creates when a Policy Engine is attached.


## Files

| File | Description |
|:-----|:------------|
| `deploy.py` | Deploys Lambda tools, gateway, policy engine, and guardrail policies |
| `guardrail_demo.py` | Runs Part A (direct MCP) and Part B (agent end-to-end) |
| `cleanup.py` | Deletes all AWS resources created by deploy.py |
| `requirements.txt` | Python dependencies |
| `utils/agent_with_tools.py` | Strands AgentSession (SigV4/IAM auth) |
| `utils/application_tool.js` | Lambda: create insurance application (with `message` field for guardrail scanning) |
| `utils/risk_model_tool.js` | Lambda: invoke risk scoring model |
| `utils/approval_tool.js` | Lambda: approve underwriting decision |
| `cli/application-target.json` | CLI: `ApplicationToolTarget` Lambda Target with the `create_application` tool schema |
| `cli/application_tool/` | CLI: Python Lambda for `create_application` (port of `utils/application_tool.js`) |
| `cli/policies/` | CLI: base permit and the four guardrail policies, with a `<GATEWAY_ARN>` placeholder |
| `cli/render_policies.py` | CLI: writes the policies for one deployed Gateway ARN |

## Additional resources

- [Guardrails in policies: Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-guardrails-in-policies.html)
- [Getting started with guardrails: CLI walkthrough](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-guardrails-getting-started.html)
- [Amazon Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html)
- [`01-tool-access-with-policy/`](../01-tool-access-with-policy/): Preview generated Cedar statements and findings without installing policies
