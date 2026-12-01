# AgentCore Gateway Cedar Policies

This directory contains Cedar policies for the AgentCore Gateway policy engine (Approach 2).

## Architecture

```
Coding Agent → AgentCore Gateway (Cedar Policy Engine) → Sandbox Runtime
```

The Gateway intercepts all MCP tool calls and evaluates them against these Cedar policies before forwarding to the sandbox. This provides:

- **Managed enforcement** — policies evaluated outside the agent's code path
- **Audit logging** — all decisions logged to CloudWatch automatically
- **Default-deny posture** — no action proceeds unless explicitly permitted
- **Deterministic** — same input always produces the same decision

## Deployment

The gateway and policy engine are provisioned via the `cdk/stacks/gateway_policy_stack.py` CDK stack.

### Using AgentCore CLI

Requires AgentCore CLI 1.3.0 or later (`npm install -g @aws/agentcore@^1.3.0`). Run these from a
CLI project that declares a Gateway named `cagent-sandbox-gateway`. Policy Engine and Policy names
start with a letter and use only letters, digits, and underscores. The deployed name
`<project>_<target>_<name>` must fit in 48 characters, so keep engine names short.

```bash
# Add policy engine and attach it to the project Gateway (log-only or enforce)
agentcore add policy-engine --name sandbox_pe \
  --attach-to-gateways cagent-sandbox-gateway \
  --attach-mode enforce

# Copy the sample's policy into the project first: file:// paths are relative to
# the current directory, and the CLI copies the statement into agentcore/agentcore.json
cp <path-to-this-sample>/gateway-policies/gateway.cedar .
agentcore add policy --name sandbox_security \
  --engine sandbox_pe \
  --statement file://gateway.cedar

agentcore deploy
```

To draft a policy from natural language instead, ask the deployed Gateway for one. The command
prints the generated Cedar statements; review them before adding them as a policy:

```bash
agentcore gateway policy generate --gateway-id <gateway-id> \
  --prompt "Allow run_command except for curl, wget, ssh, and sudo. Block file writes to /etc, /proc, /sys." \
  > generated.cedar
agentcore add policy --name sandbox_generated \
  --engine sandbox_pe \
  --statement file://generated.cedar
```

## Relationship to local policies

| Layer | File | Enforcement Point |
|-------|------|-------------------|
| Gateway (this) | `gateway-policies/gateway.cedar` | AgentCore managed service — before request reaches sandbox |
| Local (sandbox) | `sandbox/policies/sandbox.cedar` | In-process cedarpy — inside sandbox before execution |

Both layers should be active for defense in depth. The Gateway catches coarse-grained violations; the local engine catches context-dependent issues (e.g., symlink resolution, runtime state).

## Cedar syntax reference

- `permit(principal, action, resource) when { ... }` — allow if conditions met
- `forbid(principal, action, resource) when { ... }` — deny (overrides permits)
- `context.input.<field>` — access tool call arguments
- `like "*pattern*"` — glob-style pattern matching
- Default: DENY (if no permit matches)
