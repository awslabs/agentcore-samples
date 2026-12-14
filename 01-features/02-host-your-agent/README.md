# Host Your Agent

Deploy AI agents and MCP tool servers on Amazon Bedrock AgentCore — a secure, serverless hosting environment with session isolation, multi-protocol support (HTTP, MCP, A2A, AG-UI), and extended runtime for async agents.

## Top-level layout

| Folder | What's inside |
|:-------|:--------------|
| [`01-runtime/`](./01-runtime/) | Deploy and host agents (HTTP, A2A, AG-UI) and MCP tool servers; advanced capabilities: streaming, sessions, async, multi-agent, VPC, middleware, and more |

## How this section is organized

1. **Runtime** — how you deploy and host your agent or tool server as a scalable service on AgentCore Runtime microVMs.

> **Built-in tools (Code Interpreter, Browser Tool)** are covered in [`03-connect-your-agent-to-anything/`](../03-connect-your-agent-to-anything/).

Inside `01-runtime/`, the sub-tree is organized by concern:

- `01-hosting-agents/` — agent deployment across protocols (HTTP, A2A, AG-UI) and frameworks (Strands, LangGraph, CrewAI, Java, TypeScript)
- `02-hosting-tools/` — MCP server deployment (basics + full feature set)
- `03-advanced/` — streaming, sessions, async, execute-commands, multi-agent, VPC, middleware, and MCP auth
- `04-coding-agents/` — Claude Code agents on AgentCore with persistent S3 or EFS filesystems

## Deployment model

All runtime samples deploy using **direct code deployment**: your Python files are zipped with pre-compiled `aarch64-manylinux2014` wheels (AgentCore runs on Graviton) and uploaded to S3. Each sample's `deploy.py` automates this using `uv` to fetch the correct wheels. Alternatively you can deploy Docker containers via ECR.

```
deploy.py  →  zip + S3 upload  →  create_agent_runtime()  →  status: READY
                                →  create_agent_runtime_endpoint()  →  status: READY
invoke.py  →  invoke_agent_runtime()
cleanup.py →  delete endpoint + runtime + S3 + IAM
```

## Supported protocols

| Protocol | `serverProtocol` value | Agent listens on | Best for |
|:---------|:----------------------|:-----------------|:---------|
| HTTP | `HTTP` | `POST /invocations` port 8080 | Standard request/response agents |
| MCP | `MCP` | `POST /mcp` port 8000 (JSON-RPC) | Tool servers for LLM tool use |
| A2A | `A2A` | `POST /` port 8080 + agent card | Agent-to-agent orchestration |
| AG-UI | `AGUI` | `POST /invocations` + `GET /ws` port 8080 | Real-time streaming UIs |

## Finding things

- **Start with HTTP agents** → `01-runtime/01-hosting-agents/01-http-protocol/01-strands-bedrock/` — every deploy parameter explained
- **By protocol** → `01-hosting-agents/01-http-protocol/`, `02-a2a-protocol/`, `03-ag-ui-protocol/`
- **By framework** → sub-folders named `with-strands/`, `with-langgraph/`, `with-crewai/`, `05-java-agents/`, `07-typescript-agents/`
- **MCP tool servers** → `01-runtime/02-hosting-tools/`
- **Advanced capabilities** (streaming / sessions / async / VPC / middleware) → `01-runtime/03-advanced/`
- **Coding agents** (Claude Code + S3/EFS) → `01-runtime/04-coding-agents/`
- **Code execution sandbox** → [`../03-connect-your-agent-to-anything/01-code-interpreter/`](../03-connect-your-agent-to-anything/01-code-interpreter/)
- **Browser automation** → [`../03-connect-your-agent-to-anything/02-browser/`](../03-connect-your-agent-to-anything/02-browser/)

## AgentCore CLI

The AgentCore CLI (`@aws/agentcore`) is the fastest way to scaffold and deploy an agent to AgentCore Runtime. Install it:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Pick one of the two paths below. Each one starts in an empty directory and runs in order.

### Path A: create a working agent from a template

```bash
# Scaffold a Strands agent on Amazon Bedrock. Its Runtime is named "agent".
# `agentcore create --help` lists the other templates; run `agentcore create`
# with no flags for the interactive wizard.
agentcore create --name MyProject --template agent-python-strands
cd MyProject

# Deploy all resources to AWS, then check their status
agentcore deploy
agentcore status

# Invoke the deployed agent
agentcore invoke --runtime agent --payload '{"prompt":"Hello, what can you help me with?"}'
```

`--payload` is the raw request body, sent as is. The template's entrypoint reads `prompt` from it.

Other templates scaffold a working Runtime named `agent` for the other protocols: `mcp-python-fastmcp` (MCP tool server), `a2a-python-strands` (A2A) and `agui-python-strands` (AG-UI). Use one of them in place of `agent-python-strands` above, but change the invoke payload too: only the HTTP template reads `{"prompt": ...}`, and `--payload` reaches the others unchanged, so they reject it. Each template's `app/agent/README.md` documents its payload:

- MCP (`mcp-python-fastmcp`): an MCP JSON-RPC request, such as `tools/list` or `tools/call`.
- A2A (`a2a-python-strands`): an A2A JSON-RPC request (`message/send` or `message/stream`). The generated README invokes it with the AWS CLI (`aws bedrock-agentcore invoke-agent-runtime`).
- AG-UI (`agui-python-strands`): an AG-UI `RunAgentInput` body. The response streams back as AG-UI server-sent events:

  ```bash
  agentcore invoke --runtime agent \
    --payload '{"threadId":"t1","runId":"r1","state":{},"messages":[{"id":"m1","role":"user","content":"Hello!"}],"tools":[],"context":[],"forwardedProps":{}}'
  ```

### Path B: bring your own code

`agentcore add runtime` registers a Runtime, but writes only `app/<name>/README.md` and `AGENTS.md`. `agentcore build` and `agentcore deploy` fail until you put an entrypoint (`main.py`) and a `pyproject.toml` with your dependencies in `app/<name>/`.

```bash
# Create an empty project (no Runtime) and register a Runtime for your code
agentcore create --name MyProject
cd MyProject
agentcore add runtime --name MyAgent --language python --protocol HTTP

# Supply the code and its dependencies
cat > app/MyAgent/main.py <<'EOF'
from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload, context):
    prompt = payload.get("prompt", "")
    return {"message": f"You said: {prompt}"}


if __name__ == "__main__":
    app.run()
EOF
cat > app/MyAgent/pyproject.toml <<'EOF'
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "MyAgent"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "bedrock-agentcore >= 1.18.1, < 2.0.0",
    "aws-opentelemetry-distro ~= 0.21.0",
]

[tool.hatch.build.targets.wheel]
packages = ["."]
EOF

# Check the project locally, then deploy and invoke
agentcore build
agentcore deploy
agentcore status
agentcore invoke --runtime MyAgent --payload '{"prompt":"Hello"}'
```

Replace `main.py` with your agent and add your framework to `dependencies`. `aws-opentelemetry-distro` is required: AgentCore starts your code with `opentelemetry-instrument`. For an MCP, A2A or AG-UI server, pass `--protocol MCP`, `A2A` or `AGUI` to `add runtime`; `app/MyAgent/README.md` describes each protocol's contract. The `{"prompt": ...}` payload above then no longer applies: invoke with that protocol's request body (MCP or A2A JSON-RPC, or an AG-UI `RunAgentInput`), as in the template notes under Path A. For an entrypoint other than `main.py`, set `entrypoint = "server.py"` under `[tool.agentcore]` in the `pyproject.toml`.

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

### Stream logs from a running agent

```bash
# Use --name MyAgent for Path B
agentcore logs runtime --name agent --tail
```

> **Note:** The samples in this section use `deploy.py` / `invoke.py` / `cleanup.py` scripts directly
> (Mode A), which gives full control over IAM, S3, and runtime parameters. The CLI is an alternative
> that manages this infrastructure automatically.

## Resources

- [AgentCore Runtime — Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)
- [boto3 Control Plane Reference (`bedrock-agentcore-control`)](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-agentcore-control.html)
- [boto3 Data Plane Reference (`bedrock-agentcore`)](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-agentcore.html)

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) — required for building arm64 deployment packages
- AWS account with Amazon Bedrock AgentCore access
- AWS CLI configured with credentials

## Running the Python Scripts

Each runtime sample follows the same three-script pattern:

```bash
pip install boto3 bedrock-agentcore

# Deploy an agent to AgentCore Runtime
python 01-runtime/01-hosting-agents/01-http-protocol/01-strands-bedrock/deploy.py

# Invoke it
python 01-runtime/01-hosting-agents/01-http-protocol/01-strands-bedrock/invoke.py

# Clean up
python 01-runtime/01-hosting-agents/01-http-protocol/01-strands-bedrock/cleanup.py
```

For built-in tools (Code Interpreter and Browser), see [](../03-connect-your-agent-to-anything/).
