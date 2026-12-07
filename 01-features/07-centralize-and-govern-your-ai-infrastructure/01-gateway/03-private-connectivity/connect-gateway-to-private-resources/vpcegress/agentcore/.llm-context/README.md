# CLI v1 configuration reference

These labs use CLI/CDK **1.0.3**, with `agentcore.json` schema **version 2**.
The installed `@aws/agentcore-cdk` package in `../cdk/node_modules/` is the
source of truth for types and validation. The old copied v0 type definitions
were removed because they described unsupported fields and commands.

- `AgentCoreProjectSpecSchema` validates project JSON.
- `AwsDeploymentTargetsSchema` validates `aws-targets.json`.
- `readAgentCoreProject`, `resolveTargetStacks` and `transformAgentCoreJson`
  load and translate configuration in the CDK app.
- `npm test` from `agentcore/cdk/` validates and synthesizes offline fixtures.

Use `agentcore add runtime --help`, `agentcore add gateway --help` and
`agentcore add gateway-target --help` before editing commands. Inbound JWT
configuration does not create an outbound OAuth provider. Declare only the
outbound credentials a tutorial actually needs. Do not put secrets in JSON.

This fresh project uses target-scoped naming. In a separate, previously deployed
project, `migratedFrom: "v1"` preserves old schema naming: do not remove that
mark or clear deployment state to make it match this fresh sample.
Do not drop SDK-managed features to make a config pass the CLI schema.
