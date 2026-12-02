# Execution Limits

| Information         | Details                                                         |
|:--------------------|:----------------------------------------------------------------|
| Tutorial type       | Advanced Example                                                |
| Agent type          | General-purpose task agent                                      |
| Agentic Framework   | None (direct boto3)                                             |
| LLM model           | Anthropic Claude Haiku 4.5                                      |
| Tutorial components | AgentCore harness — maxIterations, timeoutSeconds, maxTokens    |
| Example complexity  | Beginner                                                        |

## Overview

Control how much work a harness agent can do per invocation using three limit parameters.
Each limit is demonstrated with before/after comparisons showing the difference.

## What are Execution Limits?

| Parameter | What it controls |
|:----------|:-----------------|
| `maxIterations` | Maximum think → act → observe loop cycles |
| `timeoutSeconds` | Wall-clock deadline for the entire invocation |
| `maxTokens` | Maximum tokens the model can generate **per iteration** |

Pass any combination to `invoke_harness`. `maxIterations` and `timeoutSeconds` stop
the agent as soon as they are hit. `maxTokens` is scoped to a single iteration, so it
bounds individual model calls rather than ending the invocation.
Useful for keeping latency predictable, controlling cost, or preventing runaway tasks.

## Sample Prompts

**Prompt with maxIterations=1**: "Create 3 files: hello.txt, world.txt, readme.md"
**Expected Behavior**: Agent creates at most 1 file (one tool call per iteration), then stops.

**Prompt with timeoutSeconds=5**: "Write a Python prime number script, run it, show output."
**Expected Behavior**: Complex task cut short by the deadline — agent may not finish.

**Prompt with maxTokens=256**: "Explain the history of Python in detail."
**Expected Behavior**: A complete answer, *not* a truncated one — the limit applies per
iteration, so the agent can continue across iterations. Compare the `outputTokens` in the
usage metadata between this run and the `maxTokens=2048` run.

**Prompt with all limits**: "List files, create summary.txt"
**Expected Behavior**: Agent completes within whichever limit is hit first.

## Key Concepts

**stopReason**: The stream includes a `messageStop` event with a `stopReason` field indicating why the agent stopped: `end_turn` (finished naturally), `max_tokens`, `stop_sequence`, or a limit-based stop.

**Usage metadata**: The stream includes a `metadata` event with token counts: `inputTokens` and `outputTokens`.

**No default limits**: If you omit all limit parameters, the agent runs until it naturally completes or hits a server-side maximum.

## Troubleshooting

### Issue: Agent completes even with maxIterations=1
**Solution**: Simple prompts may require 0 tool calls (pure text response), so `maxIterations=1` still allows a full response. Try a multi-step task like creating multiple files.

### Issue: timeoutSeconds=5 doesn't produce a truncated response
**Solution**: The agent may respond quickly for simple tasks. Use a complex multi-step task (write + build + run + verify) to reliably trigger the timeout.

### Issue: a low maxTokens doesn't truncate the response
**Solution**: Expected — on `InvokeHarness`, `maxTokens` caps generation *per iteration*,
not for the whole invocation, so the agent can keep producing output across iterations
and still finish with `stopReason: end_turn`. To bound the total work of an invocation,
use `maxIterations` or `timeoutSeconds`.

## AgentCore CLI

Invoke a deployed harness with execution limits via the CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
agentcore create --name mylimitedagent
cd mylimitedagent
agentcore add harness --name mylimitedagent \
  --max-iterations 5 --timeout-seconds 120 --max-tokens 4000
agentcore deploy
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

The CLI sets these limits as harness defaults (`maxIterations`, `timeoutSeconds`, and `maxTokens` in `app/mylimitedagent/harness.yaml`). `agentcore invoke` has no per-invocation limit flags, so use the boto3 SDK (this tutorial) to override the limits on a single invocation.

## Clean Up

```python
control.delete_harness(harnessId=harness_id)
from utils.iam import delete_harness_role
delete_harness_role()
```

## Running the Python Scripts

```bash
pip install -r ../../requirements.txt
```

```bash
python execution_limits.py
```
