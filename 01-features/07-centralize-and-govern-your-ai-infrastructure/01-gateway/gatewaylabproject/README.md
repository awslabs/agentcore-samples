# AgentCore Project

This project was created with the [AgentCore CLI](https://github.com/aws/agentcore-cli).

## Project Structure

```text
gatewaylabproject/
├── agentcore/
│   ├── agentcore.json      # Project config (runtimes, credentials, gateways); schema version 2
│   ├── aws-targets.json    # Deployment target (account + region); written by the first deploy, gitignored
│   ├── .env.local          # Local secrets such as OAuth client secrets (gitignored)
│   └── cdk/                # CDK app vended by the CLI (@aws/agentcore-cdk)
├── app/                    # Runtime code, one folder per runtime (app/<runtime-name>/)
├── scripts/                # boto3 scripts for features the CLI does not cover
└── cloudformation/         # Supporting stacks (Cognito, Lambda, interceptors)
```

## Getting Started

### Prerequisites

- **Node.js** 20.12 or later
- **Python 3.12+** and **uv** ([install uv](https://docs.astral.sh/uv/getting-started/installation/))
- **AWS credentials** configured (`aws configure` or environment variables)
- **AgentCore CLI** 1.3.0 or later 1.x, installed globally:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

The project starts empty. Each tutorial adds its runtime, gateway, and credentials with `agentcore add`, and removes them again in its cleanup section. Clean up one tutorial before you start the next.

> [!NOTE]
> This project was re-created with AgentCore CLI 1.3.0. If you deployed it with CLI v0 (`@aws/agentcore@0.x`), finish that tutorial's cleanup with the v0 CLI first, so that no v0 stack is left in your account.

### Build and deploy

```bash
agentcore build     # validate agentcore.json, package runtimes, and synthesize the CDK app
agentcore deploy    # deploy to the account and region of your AWS credentials
agentcore status --json
```

`agentcore build` needs no AWS credentials while the project declares no credentials. Once a tutorial adds a credential provider (`agentcore add credentials`), `build` only works after the first `agentcore deploy` has created it.

## Commands

| Command                       | Description                                                  |
| ----------------------------- | ------------------------------------------------------------ |
| `agentcore add runtime`       | Register the code in `app/<name>/` as an AgentCore Runtime   |
| `agentcore add credentials`   | Add an API key or OAuth credential provider                  |
| `agentcore add gateway`       | Add a gateway                                                |
| `agentcore add gateway-target`| Add a target to a project gateway                            |
| `agentcore remove <resource>` | Remove a resource from the project                           |
| `agentcore build`             | Validate, package, and synthesize without deploying          |
| `agentcore deploy`            | Deploy to AWS via CDK                                        |
| `agentcore status`            | Show deployed resources (`--json` for scripts)               |
| `agentcore invoke`            | Invoke a runtime or gateway                                  |
| `agentcore logs`              | View runtime logs                                            |

## Configuration

`agentcore/agentcore.json` uses the CLI v1 schema (`"version": 2`). Prefer `agentcore add` and `agentcore remove` over hand edits. Secrets never go in `agentcore.json`: `agentcore add credentials` reads them from stdin or a file and keeps them in `agentcore/.env.local` until `agentcore deploy` stores them in AgentCore Identity.

The CDK app pins `@aws/agentcore-cdk` 1.3.0, as CLI 1.3.0 scaffolds it. A newer 1.x CLI updates that pin in `agentcore/cdk/package.json` on `build` or `deploy`.

## Documentation

- [AgentCore CLI](https://github.com/aws/agentcore-cli)
- [AgentCore CDK Constructs](https://github.com/aws/agentcore-l3-cdk-constructs)
- [Amazon Bedrock AgentCore](https://aws.amazon.com/bedrock/agentcore/)
