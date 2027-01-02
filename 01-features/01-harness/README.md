# AgentCore harness

Every agent has an orchestration layer which contains the loop that calls the model, decides which tool to invoke, passes results back, manages context windows, and handles failures. Running that loop requires infrastructure underneath it: compute to host the agent, a sandbox to safely execute code, secure connections to tools, persistent storage, and error recovery. This infrastructure forms the agent harness, enabling an agent to actually run.

The new managed agent harness feature in AgentCore replaces all that upfront build with a straightforward configuration. You declare your agent and run it in just three API calls, without writing orchestration code. You define what your agent does: which model it uses, which tools it can call, and what instructions it follows. AgentCore’s harness stitches together compute, tooling, memory, identity, and security to create a running agent that you can test in minutes. Trying a different model or adding a tool is a config change, not a code rewrite. You can test several variations of an agent in minutes by changing the API parameter on the fly.

![AgentCore harness](00-getting-started/images/harness.png)

## Top-level layout

| Folder | What's inside |
|:-------|:--------------|
| `00-getting-started/` | Core workflow: create harness, invoke, ExecuteCommand |
| `01-advanced-examples/` | Custom containers, gateway, execution limits, MCP, skills, async Step Functions, OAuth, Gemini and OpenAI model providers, Agent Inspector, Mantle, LiteLLM, AWS Skills, S3 filesystem (VPC mode) |
| `02-use-cases/` | End-to-end applications (travel agent, webapp visual testing, AWS builder agent, weather agent, refund desk hooks, agent orchestration and context management) |
| `utils/` | Shared IAM and boto3 client helpers used by all scripts |

## How this tree is organized

Scripts are grouped first by complexity (getting started → advanced → use-cases),
then by the specific feature or capability being demonstrated. Each folder is
self-contained — copy any folder and it runs independently.

## Finding things

- **By feature** → `01-advanced-examples/<feature>/`
- **By end-to-end scenario** → `02-use-cases/<use-case>/`
- **By tool type** → MCP: `04-mcp-integration/`, Browser: `01-travel-agent/` (Part 5), Skills: `05-agent-skills/` (custom) and `13-aws-skills/` (native AWS Skills)
- **Auth patterns** → `07-oauth/` (JWT inbound + OAuth outbound)
- **Persistent storage** → `14-s3-filesystem/` (mount S3 as the agent filesystem; includes an LLM wiki)
- **Build an agent with AWS Skills** → `02-use-cases/03-aws-builder-agent/` (harness + AWS Skills = an AWS engineering agent)
- **Lifecycle hooks** → `02-use-cases/05-refund-desk-hooks/` (AWS Lambda, Amazon SNS and Amazon EventBridge hooks at every point of the agent loop, in a guided web app)

## AgentCore CLI

The harness is accessible via the AgentCore CLI. The fastest path to a running harness:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

```bash
# Create a project and add a harness (or run `agentcore create` with no flags and pick `config-based` in the wizard)
agentcore create --name myresearchagent
cd myresearchagent
agentcore add harness --name myresearchagent
agentcore deploy

# Invoke
agentcore invoke --harness myresearchagent --session-id "$(uuidgen)" \
  --prompt 'Research three tropical vacation options under $3k.'

# Chat with the deployed harness in the Agent Inspector web UI
agentcore dev --mode browser

# Check status
agentcore status

# Memory: a new harness uses managed memory by default. To use a project memory instead,
# add it, set `memory: { agentCoreMemoryConfiguration: { name: ResearchMemory } }` in
# app/myresearchagent/harness.yaml, and redeploy
agentcore add memory --name ResearchMemory --strategies SEMANTIC
agentcore deploy
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

`agentcore add harness` writes `app/myresearchagent/harness.yaml` (the harness configuration) and `app/myresearchagent/system-prompt.md` (its instructions). Edit either file and run `agentcore deploy` to apply the change. To remove everything the project deployed, run `agentcore remove all` and then `agentcore deploy`. This deletes the project's stack and every resource in it, so run it only in a project you no longer need.

The tutorials in this folder use **boto3 directly** for full visibility into every API call and parameter — the CLI abstracts these details away. Both approaches produce the same result.

## Resources

- [AgentCore harness Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness.html)
- [AgentCore CLI — Get started with harness](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/harness-get-started.html)

## Prerequisites

- Python 3.10+
- AWS CLI v2 configured with credentials
- `AWS_DEFAULT_REGION` environment variable set (or boto3 default region configured)
- Model access enabled for Claude Haiku 4.5 and Claude Sonnet 4.6 in Amazon Bedrock (`02-use-cases/06-agent-orchestration-context-management/` also uses Claude Sonnet 5). The first call to each model in an account needs the `aws-marketplace:Subscribe`, `aws-marketplace:Unsubscribe` and `aws-marketplace:ViewSubscriptions` permissions, a valid payment method on the account, and, for Anthropic models earlier than Claude Opus 4.7, the first-time use form. Without them, each sample creates its harness and then fails on its first invoke with `AccessDeniedException ... AWS Marketplace`. See [Request access to models](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html).

## Running the Python Scripts

Install dependencies once:

```bash
pip install -r requirements.txt
```

Then run any script directly:

```bash
# Getting started
python 00-getting-started/getting_started.py

# Execution limits
python 01-advanced-examples/03-execution-limits/execution_limits.py

# Custom containers (Node.js preset)
python 01-advanced-examples/01-custom-containers/custom_container.py --language node

# gateway integration
python 01-advanced-examples/02-gateway-integration/gateway_integration.py

# MCP integration
python 01-advanced-examples/04-mcp-integration/mcp_integration.py

# Agent skills (xlsx spreadsheets)
python 01-advanced-examples/05-agent-skills/agent_skills.py

# AWS Skills (native skill bundles from the AWS Agent Toolkit)
python 01-advanced-examples/13-aws-skills/aws_skills.py

# S3 filesystem mount (persistent storage across sessions; requires VPC subnets + SGs)
python 01-advanced-examples/14-s3-filesystem/s3_filesystem.py \
    --access-point-arn arn:aws:s3files:REGION:ACCOUNT:file-system/fs-xxxx/access-point/fsap-xxxx \
    --subnet-ids subnet-xxxx --security-group-ids sg-xxxx

# S3-backed LLM wiki (ingest → query → lint)
python 01-advanced-examples/14-s3-filesystem/s3_llm_wiki.py \
    --access-point-arn arn:aws:s3files:REGION:ACCOUNT:file-system/fs-xxxx/access-point/fsap-xxxx \
    --subnet-ids subnet-xxxx --security-group-ids sg-xxxx

# OAuth + JWT auth
export HARNESS_USER_NAME="testuser"
export HARNESS_USER_PASS="TestPassword123!"
python 01-advanced-examples/07-oauth/oauth_gateway.py

# AWS builder agent (harness + AWS Skills builds a serverless app)
python 02-use-cases/03-aws-builder-agent/aws_builder_agent.py

# Travel guide agent
python 02-use-cases/01-travel-agent/travel_agent.py

# Webapp visual testing
python 02-use-cases/02-webapp-visual-testing/webapp_visual_testing.py

# Weather agent (gateway + guardrails + evals + observability)
python 02-use-cases/04-weather-agent/weather_agent.py

# Refund desk (lifecycle hooks web app)
./02-use-cases/05-refund-desk-hooks/start.sh
```
