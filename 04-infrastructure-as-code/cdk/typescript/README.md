# TypeScript CDK Samples

Deploy Amazon Bedrock AgentCore resources using AWS CDK with TypeScript.

## Prerequisites

- Node.js 18+ and npm
- AWS CDK v2.236.0 or later (for BedrockAgentCore alpha support)
- AWS CLI configured
- Docker installed and running
- Access to Amazon Bedrock AgentCore

```bash
npm install -g aws-cdk
```

## Deploy a standalone CDK app

```bash
cd <sample-directory>
npm install
npm run build
cdk deploy --all
```

## Samples

- [Extend the CLI-generated stack](./extend-cli-stack/) shows how to add a DynamoDB table to a runtime project and deploy both with the AgentCore CLI.

- **[knowledge-base-rag-agent/](./knowledge-base-rag-agent/)** - Full-stack RAG agent with Knowledge Base, OpenSearch Serverless, web interface, and Cognito authentication

## TypeScript CDK Advantages

- Strong type safety and IDE support
- Compile-time error checking
- Rich ecosystem of npm packages
- Familiar syntax for JavaScript developers
- Uses `DockerImageAsset` for container building
