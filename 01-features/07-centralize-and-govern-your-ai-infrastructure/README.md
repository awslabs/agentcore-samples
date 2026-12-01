# AI Governance Layer

## AgentCore CLI

Add a gateway to a runtime project with the AgentCore CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"

# Add a gateway that accepts SigV4-signed (IAM) callers
agentcore add gateway --name mygateway --authorizer-type AWS_IAM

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
