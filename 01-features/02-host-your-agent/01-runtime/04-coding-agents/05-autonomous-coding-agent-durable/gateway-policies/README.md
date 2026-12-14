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
CLI project that declares a Gateway named `cagent-sandbox-gateway` with a Target named `sandbox`.

The statements name actions as `<target>___<tool>`, and the service validates each policy against
the schema built from the Gateway's tool manifest. A Gateway without that Target builds locally and
then fails policy validation at deploy. `gateway.cedar` names four tools, all on the `sandbox`
Target, and reads these input fields from them:

| Action | Tool input fields the statements read |
|--------|---------------------------------------|
| `sandbox___run_command` (one permit, three forbids) | `cmd`, `timeout` |
| `sandbox___get_details` | none |
| `sandbox___write_file` | `path` |
| `sandbox___read_file` | `path` |

This sample does not deploy a server you can use as that Target. The sandbox Runtime is an HTTP
Runtime that dispatches on an `action` field, and the four tools are in-process MCP tools inside the
coding agent (`coding-agent/app.py`) that call the sandbox Runtime directly. `cdk/stacks/gateway_policy_stack.py`
creates the Gateway and engine with no Target, and `cdk/app.py` does not deploy it. So you supply an
MCP server that exposes `run_command` (`cmd`, `cwd`, `timeout`), `get_details`, `write_file` (`path`,
`content`) and `read_file` (`path`), for example by wrapping the sandbox Runtime, and add it as the
Target:

```bash
agentcore add gateway-target --gateway cagent-sandbox-gateway --name sandbox \
  --endpoint https://<your-mcp-server>/mcp
```

`--endpoint` adds an `mcpServer` Target; use `--outbound-auth oauth` or `api-key` with
`--credential-name` if the server requires credentials. If you name the Target something other than
`sandbox`, pass that name as the last argument to `split_cedar.py` in step 3: it rewrites the
`sandbox___` prefix in every per-statement file.

Policy Engine and Policy names start with a letter and use only letters, digits, and underscores.
The deployed name `<project>_<target>_<name>` must fit in 48 characters, so keep the names short.

A policy that names a specific action must also name a specific Gateway ARN: the service rejects a
bare `resource`. Each `agentcore add policy` also stores its file as one policy, and
`gateway.cedar` holds seven statements. So deploy the Gateway and the engine first, then add each
statement as its own policy, constrained to the deployed Gateway.

**Step 1.** Add the policy engine, attach it to the Gateway, and deploy both. In `enforce` mode the Gateway
denies every tool call until you add the policies in step 3 (Cedar default-deny).

```bash
agentcore add policy-engine --name sandbox_pe \
  --attach-to-gateways cagent-sandbox-gateway \
  --attach-mode enforce
agentcore deploy
```

**Step 2.** Read the Gateway ARN from the deployed state:

```bash
GATEWAY_ARN=$(agentcore status --json | python3 -c 'import json, sys; print(next(r["arn"] for r in json.load(sys.stdin)["resources"] if r["resourceType"] == "gateway" and r["name"] == "cagent-sandbox-gateway"))')
echo "$GATEWAY_ARN"
```

**Step 3.** Save this helper as `split_cedar.py`. It splits a Cedar file into one file per statement and
constrains each bare `resource` to the Gateway ARN, which it takes as an argument and checks. An
optional last argument replaces the `<target>___` prefix of each action with another Target name:

```bash
cat > split_cedar.py <<'EOF'
import pathlib
import re
import sys

src, arn, out, prefix = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]), sys.argv[4]
target = sys.argv[5] if len(sys.argv) > 5 else None
if target is not None and not re.fullmatch(r"[A-Za-z0-9]+(-[A-Za-z0-9]+)*", target):
    sys.exit(f"not a Gateway Target name: {target!r}")
if not re.fullmatch(
    r"arn:aws[a-z-]*:bedrock-agentcore:[a-z0-9-]+:\d{12}:gateway/[A-Za-z0-9_-]+", arn
):
    sys.exit(f"not a Gateway ARN: {arn!r}")
text = pathlib.Path(src).read_text()

# Split on ';' outside strings, dropping // comments.
statements, buf, i, in_str = [], [], 0, False
while i < len(text):
    c = text[i]
    if in_str:
        buf.append(c)
        if c == "\\":
            buf.append(text[i + 1])
            i += 1
        elif c == '"':
            in_str = False
    elif c == '"':
        in_str = True
        buf.append(c)
    elif text.startswith("//", i):
        i = text.find("\n", i)
        if i < 0:
            break
        continue
    elif c == ";":
        statements.append("".join(buf).strip() + ";")
        buf = []
    else:
        buf.append(c)
    i += 1
if "".join(buf).strip():
    sys.exit("text after the last ';': is the file complete?")

resource = 'resource == AgentCore::Gateway::"' + arn + '"'
out.mkdir(exist_ok=True)
for n, stmt in enumerate(statements, 1):
    # Constrain a bare `resource` in the scope: the last element before the
    # first ')' that closes `permit(` / `forbid(`.
    stmt, count = re.subn(
        r"^((?:permit|forbid)\s*\([^)]*?,\s*)resource(\s*\))",
        lambda m: m[1] + resource + m[2],
        stmt,
    )
    if count == 0 and resource not in stmt:
        sys.exit(f"statement {n}: no bare `resource` to constrain:\n{stmt}")
    if target is not None:
        stmt = re.sub(
            r'(Action::")[A-Za-z0-9-]+___', lambda m: m[1] + target + "___", stmt
        )
    effect = stmt.split("(", 1)[0].strip()
    action = re.search(r'Action::"[^"]*___([A-Za-z0-9_]+)"', stmt)
    name = f"{prefix}{n}_{effect}" + (f"_{action[1]}" if action else "")
    (out / f"{name[:24]}.cedar").write_text(stmt + "\n")
    print(out / f"{name[:24]}.cedar")
EOF
```

Split `gateway.cedar`, add each statement as its own policy (`sbx1_permit_run_command`,
`sbx2_permit_get_details`, ...), and deploy. For a Target not named `sandbox`, append its name to
the `split_cedar.py` line:

```bash
python3 split_cedar.py <path-to-this-sample>/gateway-policies/gateway.cedar "$GATEWAY_ARN" gateway-policies sbx
for f in gateway-policies/sbx*.cedar; do
  agentcore add policy --name "$(basename "$f" .cedar)" \
    --engine sandbox_pe \
    --statement "file://$f"
done
agentcore deploy
```

`file://` paths are relative to the current directory, and the CLI copies each statement into
`agentcore/agentcore.json`.

To draft a policy from natural language instead, ask the deployed Gateway for one. The command
prints the generated Cedar statements, which can be more than one (this prompt asks for two rules).
Review them, then split the file and add one policy per statement:

```bash
agentcore gateway policy generate --gateway-id "$GATEWAY_ARN" \
  --prompt "Allow run_command except for curl, wget, ssh, and sudo. Block file writes to /etc, /proc, /sys." \
  > generated.cedar
python3 split_cedar.py generated.cedar "$GATEWAY_ARN" generated-policies gen
for f in generated-policies/gen*.cedar; do
  agentcore add policy --name "$(basename "$f" .cedar)" \
    --engine sandbox_pe \
    --statement "file://$f"
done
agentcore deploy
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
