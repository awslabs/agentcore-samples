# AI Governance Layer

## AgentCore CLI

Add a gateway to a runtime project with the AgentCore CLI:

```bash
npm install -g '@aws/agentcore@^1.3.0'
node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>20||(a===20&&b>=12)?0:1)' \
  || { echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"; exit 1; }
agentcore --version | grep -Eq '^1\.([3-9]|[1-9][0-9])\.' \
  || { echo "ERROR: these samples need AgentCore CLI 1.3.0 or a later 1.x release. Run: npm install -g '@aws/agentcore@^1.3.0'"; exit 1; }

# Add a gateway
agentcore add gateway --name mygateway --protocol-type MCP

# Add a gateway target (Lambda, MCP server, OpenAPI, or Smithy); the tool schema path is relative to the project root
agentcore add gateway-target --gateway mygateway \
  --target-configuration "{\"name\":\"mylambda\",\"targetType\":\"lambdaFunctionArn\",\"lambdaFunctionArn\":{\"lambdaArn\":\"$LAMBDA_ARN\",\"toolSchemaFile\":\"tool-schemas/my-tools.json\"}}"

# Deploy all resources
agentcore deploy
```

See [`01-gateway/README.md`](01-gateway/README.md) for the full CLI reference.

## Documentation

- [AgentCore gateway Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html)
- [AgentCore policy Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
- [AWS Agent registry Developer Guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/registry.html)
