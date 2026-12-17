# Evaluate a Claude Agent SDK Agent with AgentCore Evaluations

This sample demonstrates how to evaluate an agent built with the
[Claude Agent SDK](https://docs.claude.com/en/api/agent-sdk/overview) using
Amazon Bedrock AgentCore Evaluations.

## How AgentCore Evaluations supports Claude Agent SDK

AgentCore Evaluations is framework-agnostic. It reads OpenTelemetry spans emitted by your agent and evaluates them regardless of which framework produced them. For Claude Agent SDK, the [`openinference-instrumentation-claude-agent-sdk`](https://pypi.org/project/openinference-instrumentation-claude-agent-sdk/) library auto-instruments the SDK client — just add it to your `requirements.txt` and ADOT discovers it at startup. No code changes to your agent.

The evaluation service reconstructs your agent session from `AGENT` and `TOOL` spans, extracts user prompts and agent responses, and runs evaluators (built-in or custom) against them.

For full documentation, see: [Supported frameworks — Claude Agent SDK](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/supported-frameworks-claude-agent-sdk.html)

## What this sample does

1. **Deploys** an HR Assistant agent (Claude Agent SDK) to AgentCore Runtime
2. **Instruments** it automatically via `openinference-instrumentation-claude-agent-sdk`
3. **Invokes** a 3-turn conversation (PTO check → PTO request → policy lookup)
4. **Evaluates** using built-in + custom LLM-as-a-judge evaluators
5. **Sets up online evaluation** for continuous monitoring
6. **Cleans up** all resources when you're done

## Architecture

![Claude Agent SDK Evaluation Architecture](./architecture.png)

## Telemetry details

| Aspect | Value |
|--------|-------|
| Agent SDK | `claude-agent-sdk >= 0.1.8` (the first release that bundles the Claude Code CLI), with `mcp < 2` |
| Instrumentation library | `openinference-instrumentation-claude-agent-sdk >= 0.1.3` |
| Scope name | `openinference.instrumentation.claude_agent_sdk` |
| Invoke agent span | `openinference.span.kind` = `AGENT` |
| Tool span | `openinference.span.kind` = `TOOL` |
| Inference span | N/A (model metadata on AGENT span) |

## Example trace

When the agent runs on AgentCore Runtime with the instrumentation library installed, spans like these appear in CloudWatch:

**Invoke agent span (AGENT):**
```json
{
  "traceId": "6a292d74406894815807e2751e61dd49",
  "spanId": "a63aab3320ed8718",
  "name": "ClaudeAgentSDK.ClaudeSDKClient.receive_response",
  "scope": {
    "name": "openinference.instrumentation.claude_agent_sdk",
    "version": "0.1.5"
  },
  "attributes": {
    "openinference.span.kind": "AGENT",
    "llm.system": "anthropic",
    "llm.model_name": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "session.id": "hr-assistant-eval-session"
  }
}
```

**Tool span (TOOL):**
```json
{
  "traceId": "6a292deb7450b3155895da4f38cb579a",
  "spanId": "909dcb4eb5f851ae",
  "name": "get_pto_balance",
  "scope": {
    "name": "openinference.instrumentation.claude_agent_sdk"
  },
  "attributes": {
    "openinference.span.kind": "TOOL",
    "tool.name": "get_pto_balance",
    "tool.parameters": "{\"employee_id\": \"EMP-001\"}"
  }
}
```

The evaluation service reads these spans, extracts the user prompt and agent response from the correlated event records, and scores them against configured evaluators.

## Prerequisites

1. **AWS credentials** configured (`aws configure`)
2. **Bedrock model access** enabled for:
   - `us.anthropic.claude-sonnet-4-5-20250929-v1:0` (agent model)
   - `us.amazon.nova-lite-v1:0` (judge model for evaluation)
3. **AgentCore CLI** v1, version 1.3.0 or a later 1.x release: `npm install -g @aws/agentcore@^1.3.0` (with [uv](https://docs.astral.sh/uv/getting-started/installation/), which the CLI uses to package Python dependencies)
4. **Python 3.12+** with pip

## Quick start (< 15 minutes)

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Deploy the agent to AgentCore
python deploy.py --region us-east-1

# 3. Run evaluation (invokes agent + evaluates spans)
python evaluate.py

# 4. Review results
cat results/on_demand_results.json

# 5. Cleanup when done
python cleanup.py
```

## Cost estimate

| Component | Cost per run |
|-----------|-------------|
| Bedrock (agent, 3 turns) | ~$0.10 |
| Bedrock (judge, 4 evaluations) | ~$0.01 |
| CloudWatch Logs | ~$0.01 |
| **Total** | **< $0.15** |

> ⚠️ Run `python cleanup.py` when finished to avoid ongoing charges.

`deploy.py` reuses `HRClaudeSdk/` only when that AgentCore CLI project holds nothing but this sample's `HRAssistant` Runtime; otherwise it stops and names the directory. `cleanup.py` removes only `HRAssistant` (`agentcore remove runtime --name HRAssistant`, then `agentcore deploy --yes`), so other resources you add to the project survive; the stack is deleted only when that leaves the project empty. If any step fails, `cleanup.py` keeps `agent_config.json` and the `results/` files, lists what remains, and exits nonzero: fix the cause and run it again.

> **Tested offline only.** The packaged agent was built with `agentcore build`, unzipped, and started the way the Runtime starts it (`opentelemetry-instrument python main.py`) with AWS unavailable; it answered `GET /ping` on port 8080. The package targets the Runtime platform (Linux arm64, Python 3.14), so that check used the same pinned dependency versions built for x86_64. Invoking the agent has not been tested live (no model call was made). `../tests/test_claude_agent_sdk_agent.py` checks `agent.py` against the installed `claude-agent-sdk` offline: it drives the entrypoint with a fake client that has only the SDK's real `query()` and `receive_response()` methods, and checks the tools' MCP result format. The Claude Agent SDK package is large: about 224 MB zipped and 474 MB unzipped, most of it the SDK's bundled Claude Code binary, so check it against the current AgentCore Runtime code-package limits on your first deploy.

## Files

| File | Purpose |
|------|---------|
| `agent.py` | HR Assistant agent using Claude Agent SDK |
| `deploy.py` | Create an AgentCore CLI project in `HRClaudeSdk/` (gitignored), copy the agent into it, and run `agentcore deploy` |
| `evaluate.py` | On-demand + online evaluation |
| `cleanup.py` | Delete the resources this sample created (only the `HRAssistant` Runtime in the CLI project) |
| `requirements.txt` | Python dependencies |

## Related

- [Supported frameworks documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/supported-frameworks-claude-agent-sdk.html)
- [AgentCore Evaluations overview](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluation.html)
- [Strands evaluation sample](../../llm-as-a-judge-evaluation/) (same HR Assistant, different framework)
