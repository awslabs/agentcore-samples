# TypeScript CDK Samples

Deploy Amazon Bedrock AgentCore resources using AWS CDK with TypeScript.

## Prerequisites

- Node.js 24.8+ and npm 10+
- aws-cdk-lib 2.279.0 or later (the sample pins it; its stable
  `aws-bedrockagentcore` constructs)
- AWS CLI configured
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which packages
  the agent's Python dependencies. Docker is not needed.
- Access to Amazon Bedrock AgentCore

The sample runs CDK through `npx`, so a global CDK CLI isn't needed for it.

## Deployment

Deploy with the sample's script, from the sample folder. It installs
dependencies, builds the web console and deploys the stacks in order:

```bash
cd knowledge-base-rag-agent
./scripts/deploy.sh
```

See the sample's README for prerequisites, settings and cleanup.

## Samples

- **[knowledge-base-rag-agent/](./knowledge-base-rag-agent/)** - Full-stack RAG agent with a Bedrock managed knowledge base, AgentCore Memory, web interface, and Cognito authentication

## TypeScript CDK Advantages

- Strong type safety and IDE support
- Compile-time error checking
- Rich ecosystem of npm packages
- Familiar syntax for JavaScript developers
