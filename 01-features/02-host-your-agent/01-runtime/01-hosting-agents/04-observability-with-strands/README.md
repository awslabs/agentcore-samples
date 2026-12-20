# Hosting a Strands Agent on AgentCore runtime with CloudWatch observability

Deploy a Strands travel agent to Amazon Bedrock AgentCore runtime and observe
its full execution — LLM calls, tool invocations, decision traces — in the
Amazon CloudWatch GenAI observability dashboard.

```
User ──> AgentCore runtime ──> Strands Travel Agent
                │                    │
                │             web_search / get_weather tools
                │
                └──ADOT/OTEL──> X-Ray ──> CloudWatch aws/spans
                                               │
                                               └──> GenAI observability Dashboard
                                                    (Sessions, Traces, Metrics)
```

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) installed
- AWS CLI configured with credentials
- Amazon Bedrock model access (Claude Haiku 4.5 in your region)
- **CloudWatch Transaction Search enabled** — see
  [`05-infrastructure-as-code/01-enable-transaction-search/`](../../../../05-infrastructure-as-code/01-enable-transaction-search/)
  or enable via the [AWS Console](https://console.aws.amazon.com/cloudwatch/home#xray:settings/transaction-search)

## Quick Start

```bash
pip install -r requirements.txt

# Deploy the travel agent to AgentCore runtime
python deploy.py

# Send travel queries (generates observable traces)
python invoke.py

# Clean up all AWS resources
python cleanup.py
```

## CLI Commands

Install the AgentCore CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Deploy with the CLI:

```bash
# Scaffold a Strands project (alphanumeric only, max 23 chars); its Runtime is named "agent"
agentcore create --name travelobsagent --template agent-python-strands
cd travelobsagent

# Copy the agent code, add its web-search dependency, and make it the entrypoint
cp ../utils/travel_agent.py app/agent/
(cd app/agent && uv add ddgs)
printf '\n[tool.agentcore]\nentrypoint = "travel_agent.py"\n' >> app/agent/pyproject.toml

# Deploy. The first deploy creates the default target in agentcore/aws-targets.json
# from your current AWS account and region.
agentcore deploy && agentcore status
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

Invoke:

```bash
agentcore invoke --runtime agent --payload '{"prompt":"What are the best beaches in Thailand in December?"}'
```

## How It Works

### Automatic Instrumentation

When deployed to AgentCore runtime, the agent is launched with the
`opentelemetry-instrument` command (configured automatically by the runtime).
This activates the **AWS Distro for OpenTelemetry (ADOT)** which:

1. Intercepts all Strands agent calls, Bedrock LLM invocations, and tool executions
2. Creates OpenTelemetry spans for each operation
3. Exports spans via OTLP to X-Ray, which routes them to CloudWatch `aws/spans` log group

No code changes are required — observability is enabled purely by the deployment configuration.

### Viewing Traces

After invoking the agent:

1. Open [CloudWatch > GenAI observability > Bedrock AgentCore](https://console.aws.amazon.com/cloudwatch/home#genai:observability)
2. Find your agent by the service name (`strands-travel-agent`)
3. Click **Sessions** to see individual conversations
4. Click **Traces** to see the span hierarchy: invoke → tool calls → LLM responses

### Adding Session Correlation

Pass a `session_id` in the invocation payload to group related traces:

```python
client.invoke_agent_runtime(
    agentRuntimeArn=runtime_arn,
    runtimeSessionId="user-session-abc123",  # correlates traces
    payload=json.dumps({"prompt": "..."}).encode(),
)
```

### Custom Trace Attributes

Add custom metadata to traces for filtering and analysis:

```python
agent = Agent(
    model=model,
    tools=[web_search, get_weather],
    trace_attributes={
        "user.id": "user@example.com",
        "experiment.id": "v2-travel-agent",
        "tags": ["production", "travel"],
    },
)
```

### Opt-in Public MCP Search & Source URL Verification

By default, the agent uses its built-in DuckDuckGo search tool. To opt in to Parallel's public MCP search server (`https://mcp.parallel.ai/mcp`) with a sample-specific `User-Agent`, pass `--enable-public-mcp-search` when deploying (only search/fetch tools are exposed, and opted-in queries **leave AWS** for that public service):

```bash
python deploy.py --enable-public-mcp-search
python invoke.py --verify-sources
# Cross-check response URLs against CloudWatch source_url_evidence logs:
python invoke.py --verify-sources --check-logs
```

Every invocation preserves **all** text content blocks in the agent response (via `utils/provenance.py`) so source URLs appearing in later blocks are not truncated, and logs structured `source_url_evidence` metadata containing the `correlation_id` and retrieved URLs (without credentials or raw request payloads).

## Files

| File | Description |
|:-----|:------------|
| `deploy.py` | Deploys the travel agent to AgentCore runtime (IAM, S3, runtime, endpoint) |
| `invoke.py` | Sends travel queries and optional `--verify-sources` provenance checks |
| `cleanup.py` | Deletes all AWS resources created by deploy.py |
| `requirements.txt` | Python dependencies including `aws-opentelemetry-distro` |
| `utils/travel_agent.py` | Strands travel agent with default search, opt-in public MCP search, and `get_weather` |
| `utils/provenance.py` | Multi-block response extraction and source URL provenance checks |
| `tests/test_provenance.py` | Offline unit tests for response preservation and provenance verification |

## Sample Prompts

```bash
python invoke.py "What are the top travel destinations in Southeast Asia?"
python invoke.py "What is the weather like in Barcelona in October?"
python invoke.py "Recommend a 5-day itinerary for Tokyo, Japan."
```

## Additional Resources

- [AgentCore observability — Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [View Agent Data in CloudWatch](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-view.html)
- [CloudWatch GenAI observability — User Guide](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/AgentCore-Agents.html)
- [AWS Distro for OpenTelemetry Python](https://aws-otel.github.io/docs/getting-started/python-sdk)
- [Strands Agents observability](https://strandsagents.com/latest/documentation/docs/user-guide/observability-evaluation/observability/)
- [OpenTelemetry GenAI Semantic Conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/)
