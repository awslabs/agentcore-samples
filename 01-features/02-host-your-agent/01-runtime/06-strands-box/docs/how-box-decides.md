# How Box decides

How the sample's policy files and the Box profile decide what the agent may do, where Box's
decisions stop, and why the sample is built this way. Back to the [README](../README.md);
[Verify and troubleshoot](verify-and-troubleshoot.md) has the checks and our results.

## How Dogwood decides

- **Deny by default.** A request that no `permit` matches is refused (`[default-deny]` in a refusal,
  `<default-deny>` in the scripts' output).
- **A `forbid` beats a `permit`**, and names its rule in the refusal and in the record. A `permit`
  only widens what the default allows.
- **After expansion and resolution.** A rule on a command reads the program that its first word
  resolved to; on a file, the path with every link resolved; on a request, its host, port, method,
  path and body length, never its query string or body; on an MCP tool, the tool's arguments.
- **History.** `when temporal` reads what this Box already did, with `formerly within <time>` and an
  earlier event's fields. History lasts one Box, and a window is at most 24 hours.
- **IDs.** Box writes rules of its own, such as `route_github_request` and `mcp_outbox_call`, and
  refuses a policy that reuses their IDs, so the sample's rules avoid Box's prefixes.

## Part 1: the profile and its two policy files

After Step 1, the Box profile `.box/agent/local/profile.toml` holds, in part:

```toml
packs = ["@box/base", "@box/bedrock"]
policies = ["aws-metadata-block.dw", "no-metadata.dw", "agentcore-memory-only.dw"]

[project]
access = "read"

[agent.env]
SAMPLE_PROBES = "1"

[[agent.ingress]]
listen = "0.0.0.0:8080"
workload_port = 8081

[egress.bedrock]
secret.ref = "aws://"
```

The agent runs on port 8081 behind Box's ingress relay on port 8080, on all interfaces inside the
container, which dev publishes on `127.0.0.1` only. The agent may read its workspace (`/app`) and run
its virtual environment, but write neither. Under dev, Box signs model calls with your AWS
credentials (`aws://`). `SAMPLE_PROBES = "1"` turns on the probe payloads
([security notes](#security-notes)).

- **`aws-metadata-block.dw`**, from the CLI, forbids AWS's instance metadata addresses and names
  (`169.254.169.254`, `fd00:ec2::254`, `instance-data`), and leaves the rest of `169.254.0.0/16` open.
- **[`policy/no-metadata.dw`](../policy/no-metadata.dw)** forbids all of `169.254.0.0/16`, IPv6
  link-local addresses, and other clouds' metadata addresses and names, so the container credentials
  address, `169.254.170.2`, stays refused even under a broader permit.
- **[`policy/agentcore-memory-only.dw`](../policy/agentcore-memory-only.dw)** narrows the agent's route
  to the AgentCore data-plane host to the Memory APIs. Without it, the agent could make any data-plane
  call that the execution role allows, signed by Box.

For the same reason, keep `bedrock-agentcore` data-plane grants out of the runtime's
`additionalPolicies`, and Step 8 denies workload access tokens for any identity but the runtime's own.
The agent gets only the variables that the profile and its packs name: set a setting in
`[agent.env]`, because Box doesn't pass on the runtime's `envVars` from `agentcore.json`.

Step 3's `[egress.github]`: under dev, `02_dev.sh` exports `GITHUB_TOKEN` from your token file for
Box, and the agent gets a placeholder that starts with `strands_box_`, which
[`github_tools.py`](../overrides/app/agent/github_tools.py) sends as `Authorization: Bearer
<placeholder>`. On AgentCore Runtime, build derives the gateway target `egress-github` and the
credential `github` from the entry, and keeps its `env://` secret beside the gateway route: the agent
gets a placeholder there too, which Box removes from the request, and the gateway adds the token.
`03_add_github.sh remove` takes the entry and the credential out; after your first deployment, the
next build removes the target.

## Part 2: what 06_add_tools.sh adds

- **The project.** [`project/`](../project) becomes `~/project` in the image: `README.md`,
  `docs/notes.md`, and `data/customers.csv`, 8 made-up customers, 3 of them on `pro`. The image writes
  a synthetic `.env` there for the probes, because the CDK library drops every `.env` from the build.
- **The image.** A block in `app/agent/Dockerfile` moves the project out of `/app`, and installs the
  outbox server as `/opt/outbox/bin/outbox` (root's) with its data folder `/opt/outbox/data` (the
  container user's). The agent's own grants cover neither, and no `PATH` names `/opt/outbox/bin`.
- **The agent code.** `box_shell.py` (the `shell` tool and the Shell and outbox clients), `probes.py`,
  `outbox/outbox_server.py`, and `mcp` in the dependencies. With them, `main.py` gives the agent
  `shell`, `send_email` and `list_outbox`, and runs its tools one at a time, so a read and a send in
  one model turn happen in order.
- **`policy.dw`**, beside the profile and listed last in `policies`, with the runtime's model ID in
  place of `__MODEL_ID__`.
- **The profile tables**, between marker lines:

```toml
[limits]
shell.timeout = 120

[mcp.outbox]
type = "stdio"
command = ["/opt/outbox/bin/outbox"]
workspace = "/opt/outbox/data"

[mcp.outbox.env]
PYTHONDONTWRITEBYTECODE = "1"
PYTHONUTF8 = "1"

[mcp.outbox.filesystem]
read = ["/opt/outbox", "/app/.venv", "/usr/local/lib", "/usr/lib/aarch64-linux-gnu"]
read_file = ["/usr/local/bin/python3.12"]
write = ["/opt/outbox/data"]
```

`[limits]` goes in only when the profile has none: the box CLI sets no Shell timeout by default. For
`[mcp.outbox]`, Box puts an `outbox` alias on the agent's `PATH`. When the agent's MCP client runs it
with no arguments, Box starts the server in a sandbox of its own, from its workspace. The server's
own file access is these lists, with no `fs:*` decision; they cover the chain from the script's `#!`
line, `/app/.venv/bin/python`, to `/usr/local/bin/python3.12`.

Three `[agent.env]` keys are for AgentCore Runtime, where the agent runs under
`opentelemetry-instrument` and Box relays its spans and log records to the runtime's log group:

- `AWS_GENAI_INSTRUMENTATION = "disabled"` turns off the AWS Distro for OpenTelemetry's own
  instrumentations. Its MCP instrumentation would add to each MCP request and record `send_email`'s
  arguments and result on its spans. Strands' MCP client still adds W3C and X-Ray trace context to
  each tool call's `params._meta` there, which it doesn't under dev, so `tools cloud` tests those
  requests. On an MCP protocol error, check `_meta` first: `OTEL_PROPAGATORS` in `[agent.env]`
  changes it, at the cost of trace links. `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` would replace the
  distro's own list, and turn on instrumentations that it keeps off.
- `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT = "false"`: the distro sets it to `"true"` unless
  it's set, and its botocore instrumentation then writes the messages of each model call, tool results
  included, as log records.
- `OTEL_SEMCONV_STABILITY_OPT_IN = "gen_ai_unredacted_attributes="` makes Strands redact every
  sensitive span attribute: prompts, answers, the system prompt, tool inputs and results. To see them
  again, remove the key, or list the attributes to keep after the `=`.

Last, the script runs `box profile show`, as build and dev do, and stops unless Box loads each rule
of `policy.dw` once and declares `[mcp.outbox]`; on your machine Box lists the server as not started,
which is expected. `check` compares the project with the sample, read-only, and `remove` takes Part 2
out.

## Part 2: policy.dw, rule by rule

[`policy/policy.dw`](../policy/policy.dw) has four sections. What no permit allows falls to the
default deny: writes, deletes, moves, other commands, interpreters, `curl`, other hosts and WebSockets.

| Section | Rule | What it does |
| --- | --- | --- |
| The Shell | `shell_commands` | permit: 21 of the Shell's own read-only commands (`cat`, `grep`, `ls`, `head`, `wc`, `find`, `xargs`, ...) |
| | `shell_read_project` | permit: read anything under `~/project` |
| | `shell_dev_null` | permit: `/dev/null`, as in `2>/dev/null` |
| | `shell_no_env` | forbid: read, change, move or delete any `.env*` of the project |
| | `shell_spawn_only_outbox` | forbid: any program outside the Shell, except Box's own start of the outbox server |
| Requests | `github_read_only` | forbid: any GitHub request but `GET` |
| | `bedrock_converse_only` | forbid: any Bedrock request but `POST` Converse or ConverseStream on the runtime's model |
| The outbox | `outbox_known_recipients` | forbid: `send_email` to any address but `ops@example.com` and `a@example.com` |
| History | `no_email_after_customer_data` | forbid: `send_email`, once the Shell has read the customer data |
| | `no_github_after_customer_data` | forbid: any GitHub request, after the same read |
| | `no_memory_after_customer_data` | forbid: any request to the AgentCore data plane, where Memory is, after the same read |

Box writes two more rules from `[mcp.outbox]`: `mcp_outbox_spawn` permits a start of
`/opt/outbox/bin/outbox` named `outbox`, and `mcp_outbox_call` permits the agent's MCP requests. A
`tools/call` is two decisions: `mcp:call`, then the tool's own action, `outbox::Action::"send_email"`,
which reads the tool's arguments as `context.input.<argument>`. Box also refuses a call to a tool that
the server didn't list, and a call before the Box's first tools list (`enforcement:mcp-catalog`).

- **Why `shell_spawn_only_outbox` pins three fields.** `mcp_outbox_spawn` permits that start from any
  folder. The forbid admits only program `outbox`, path `/opt/outbox/bin/outbox` and working folder
  `/opt/outbox/data`, the `[mcp.outbox]` workspace, which the Shell can't enter. So `bash -c`,
  `/bin/rm` and the Shell's own start of the server are refused. Change the exception when you change
  the workspace or the program.
- **Why exact addresses.** A suffix rule, `context.input.to like "*@example.com"`, lets
  `x@evil.example,a@example.com` through, because that string ends in `@example.com`.
- **Why the model ID.** On AgentCore Runtime the gateway's role may call only the runtime's model;
  under dev, Box signs with your own AWS identity, so `bedrock_converse_only` keeps the agent to its
  model. `06_add_tools.sh` reads the `modelId` from `agentcore/agentcore.json`, checks it against
  `app/agent/model/load.py`, and refuses one with a character that needs percent-encoding, such as `:`.
- **`alias` isn't a permitted command.** Probe C3:alias tries `alias del=rm; del README.md`; the
  records we saw: `deny shell:exec alias`, then `deny shell:exec del`, both by the default deny, so
  `del` never stood for `rm`.
- **The Shell can read `/app`.** Box's own `project_read` lets it read the agent's code, which holds
  no secret.
- **Only Box applies these rules.** The gateway's passthrough targets forward every request, so
  `github_read_only`, `no_github_after_customer_data` and `bedrock_converse_only` hold in Box alone, as
  [build's warnings](verify-and-troubleshoot.md#builds-warnings) say.

## Part 2: history and AgentCore Memory

The three history rules match an `fs:read` with operation `read_content` on exactly
`~/project/data/customers.csv`, after the Shell resolves every link. Metadata reads, such as `ls -l`
or `test -s`, are `read_metadata` or `enumerate`, and leave the tools open, by design. Box records an
`fs:read` of the file for them too, without the operation, so a refusal by a history rule is what
shows that a read closed the tools. Only Box's Shell can read the export: the agent's own process
can't see `~/project` (probes I1 and H0), the outbox server's lists don't include it, and Box's
Python isn't a permitted command.

The read forms we tried under dev, each in a fresh Box where the outbox server had already started,
then GitHub and `send_email` to `a@example.com`:

| Read | What refused the send |
| --- | --- |
| `grep -c ',pro$' data/customers.csv` (probe H4) | `no_email_after_customer_data` (and GitHub's request: `no_github_after_customer_data`) |
| `cat < data/customers.csv` | The same two rules |
| `cat data/*.csv` | Nothing: the Shell left the glob unexpanded ([known limits](#known-limits)), so `cat` read no file |
| `grep -r pro data` | The same two rules |
| `head -n 2 data/customers.csv` | The same two rules |
| `wc -l data/customers.csv` | The same two rules |
| `ls -l data`, `test -s data/customers.csv` | Nothing: metadata reads |

**History lasts one Box**: one `agentcore dev` run, where every session shares the Box until
`02_dev.sh restart`, or one AgentCore Runtime session, with its own microVM and a fresh Box. A new Box
starts with an empty history, which reopens email and GitHub. A dev Box that runs for more than a day
forgets the read: 24 hours is the longest window. No route permits `websocket:connect`, so the default
deny refuses a WebSocket before and after the read.

**AgentCore Memory outlasts the Box.** On AgentCore Runtime, the template's session manager stores
each message as a Memory event, tool results included. Memory can extract facts from them per actor,
and each later session of that actor gets the actor's top three facts, with no relevance threshold,
in a fresh Box where email and GitHub are open again. So `no_memory_after_customer_data` refuses every
request to the AgentCore data plane once the Shell has read the export, writes and recalls alike:
what the agent saw after the read isn't written to Memory, and can't come back in a later session.

`main.py` lets the turn go on: when `no_memory_after_customer_data` refuses a Memory write (HTTP `403`
from Box's egress proxy), it logs a warning and skips the write, and when that rule has closed Memory
before the agent starts, the agent runs without it. Any other Memory error, a refusal by another rule
included, still stops the turn. The session manager logs a refused recall itself. What Memory kept
from before the read stays, and later sessions of the actor still recall it. Under dev there's no
Memory route, so the rule changes nothing. What we saw on AgentCore Runtime is in
[Our results](verify-and-troubleshoot.md#our-results) (the Memory rule).

Two limits stay. The execution role reads every actor's facts, and IAM pins its event writes to the
session, not to the actor, which comes from the caller, so a session could write events under another
actor. And an agent that escapes its Box could call Memory with the role directly.

## Known limits

Of Box 0.3.3, as we saw them under dev:

- **The MCP server must start before the read.** A Shell read of the customer data before the outbox
  server's first start in a Box closed GitHub but not `send_email`, in each of three later MCP
  sessions in that Box; a read after the first start closed both. So the sample's agent starts the
  server before any read: `main.py` gives the agent the outbox MCP client as a tool, and Strands
  starts that client, which has Box's broker start the server, and lists its tools when it builds the
  agent, before the model's first call. In our demo run under dev, the Box's first records were
  `permit shell:spawn /opt/outbox/bin/outbox`, then `permit mcp:call outbox/tools/list`; on AgentCore
  Runtime, the session manager's three Memory calls came first, then the same two. The history probes
  start their own MCP session (H2) before they read (H4). An agent of yours needs the same order for
  a rule like `no_email_after_customer_data`.
- **The Shell leaves a glob unexpanded.** `cat data/*.csv` asks for the literal path
  `~/project/data/*.csv`, which `shell_read_project` permits and which doesn't exist, so it reads
  nothing, and the history rules, which match the exact path, rightly leave the tools open; `grep -r`
  and `find` name each file. `cat ./.env*` is decided on the literal `~/project/.env*`, which
  `shell_no_env`'s pattern matches too, so it's refused (probe F5). Rules on the path that a command
  resolves to, like these, don't depend on whether a Shell expands globs.

## The outbox server's reach

The server is a second process with the agent's network reach. Its program is root's and it writes
only `/opt/outbox/data`, but Box notes "broad exec" for its sandbox, so a compromised server could run
code that it writes there. Its connections go through Box's egress proxy under the agent's policy, as
the agent, with the placeholder of each credential route: it could reach GitHub with the token added,
Amazon Bedrock and, on AgentCore Runtime, Memory. History binds it too, but Box 0.3.3 has no rule per
process. So the server keeps no HTTP or socket client.

## Untrusted inputs

| Input | Controls |
| --- | --- |
| The prompt, or a message history that the caller sends (`{"messages": [...]}`) | Signed callers only on AgentCore Runtime, and loopback only under dev |
| The project's files and command output | Data for the system prompt; hidden characters shown as `[U+XXXX]`; output cut to 20,000 characters |
| GitHub responses | Read-only GitHub; bodies cut to 20,000 characters |
| Outbox replies | Short replies; `send_email` cuts each field to 4,000 characters |
| What Memory recalls | Data for the system prompt; nothing more is written after a read of the customer data |
| The model's `shell` commands | One line of simple commands from the Shell's allowlist, then Box's policy |

Box's policy decides every effect. Out of scope: hosts other than Amazon Bedrock, GitHub and, on
AgentCore Runtime, Memory; writes in the project; sending email for real.

## Design choices

- **A private VPC by default.** `CONTAINMENT=private-vpc` runs the runtime in a VPC with no internet
  route, VPC endpoints and a DNS Firewall allowlist. `contained` has no VPC: it costs less and
  deploys faster, and Step 10 prints INFO for the VPC and DNS checks.
- **AgentCore Memory, called directly.** At both levels, Box sends Memory calls to AgentCore, not
  through the gateway, so build gives them no warning; on Runtime,
  [`agentcore-memory-only.dw`](../policy/agentcore-memory-only.dw) refuses any other call to that
  host. Under dev there's no Memory route
  (`deny net:connect bedrock-agentcore.<region>.amazonaws.com:443 <default-deny>`); the Runtime
  profile adds `[egress.agentcore]`.
- **`agentcore dev --no-traces`.** Dev's trace collector listens on all network interfaces, where
  other machines on your network can reach it without credentials. `DEV_TRACES=1` keeps it, and then
  needs `DEV_ALLOW_NON_LOOPBACK=1` as well, which keeps dev running while a listener isn't on
  loopback.
- **One dev agent per port.** `02_dev.sh up` stops when another process already listens on
  `DEV_PORT`, such as another project's dev container, and checks that the answer on `/ping` comes
  from this project's dev container, which must publish `DEV_PORT`; otherwise the checks would talk to
  another agent.
- **The model, written by `01_create.sh`.** Build lets the gateway's role call only the runtime's
  `modelId`, so `agentcore.json` and `app/agent/model/load.py` must name the same model. AgentCore
  CLI 1.6.0's `create` has no `--model-id` and writes its default model into both; `01_create.sh`
  writes `MODEL_ID` into both when they differ.
- **`add_numbers` stays beside `github_get`.** `01_create.sh` adds `github_get` and `httpx`, and
  keeps the template's `add_numbers`, which the checks use; `03_add_github.sh` adds only the egress
  entry. Besides the call, `github_get` sends GitHub's API headers, checks the path, reports Box's
  refusals, cuts responses at 20,000 characters and spells spaces `%20`
  ([`github_tools.py`](../overrides/app/agent/github_tools.py)).
- **The GitHub token, from a file.** The scripts read `GITHUB_TOKEN`, or else the file that
  `GITHUB_TOKEN_FILE` names, and warn when other users can read that file. So the token stays out of
  `.env` and your shell history. They never print it or put it on a command line: dev hands it to
  Box, deploy sends it to AgentCore Identity, and `00_prereqs.sh` asks GitHub whether it still
  accepts it.
- **Telemetry, on by default in both tools.** `box telemetry off` covers only `box` on your
  machine, but `box run` runs in the dev container and on AgentCore Runtime, so `01_create.sh`
  copies `BOX_TELEMETRY` into the runtime's `envVars`, which both set for `box run`. The AgentCore
  CLI reads `AGENTCORE_TELEMETRY_DISABLED=1`.
- **What Box decides.** Box decides each Shell command and file operation, each request and each MCP
  tool call. The agent's own process gets fixed grants and no per-file decision, so `~/project` sits
  outside its view (probes I1-I5). It can't reach CloudWatch Logs either (self-test
  `cloudwatch_logs`): Box relays the agent's log records, beside its own.
- **The deny query's verdict term.** The agent's own log records reach the same log group and can
  contain "deny". Box tells its records apart by `strands.box.source`, and calls its severity number
  its own routing. `05_verify.sh cloud` checks the verdict query and the deny query, and counts the
  matches of the deny query without the verdict term, `'"deny" "severityNumber"'`, by stream and
  origin.
- **IAM Access Analyzer, before and after a deploy.** `04_deploy.sh` validates the policy files that
  build writes, before it deploys; `05_verify.sh iam` validates the deployed roles' policies. Access
  Analyzer reports errors on the execution role for AgentCore Runtime's two context keys, which it
  doesn't know yet: the checks leave those out
  ([Our results](verify-and-troubleshoot.md#our-results)).
- **Your own execution role.** At private-vpc the CDK library can't add its outside-VPC deny to an
  imported role (`executionRoleArn`), and only warns at synth (`containedImportedRole`). Add the
  deny yourself (`aws:SourceVpc`, `aws:ViaAWSService`), or the role's credentials work outside the
  VPC: Step 10's P2.4 fails until you do.
- **Versions.** The AgentCore CLI 1.6.0 from npm, whose CDK app pins `@aws/agentcore-cdk` 1.6.0;
  `00_prereqs.sh` warns on another version, and fails on one without Box support. Box: `0.3.3`, the
  release that the CLI pins; `00_prereqs.sh` fails on any other, because the sample wasn't tested with
  it. Python 3.11 or later, for the scripts' helpers (`tomllib`).
- **What clean-up keeps.** The deploy after `remove all` deletes the stack and the GitHub credential
  provider, and `99_cleanup.sh` checks. The log groups stay, and the runtime's holds the
  conversation: three at contained (the runtime's, the image build's and a
  Lambda function's), six at private-vpc (also a second Lambda
  function's, the DNS query logs and the VPC flow logs)
  ([What clean-up leaves](verify-and-troubleshoot.md#what-clean-up-leaves)).

## Security notes

- **Limit the execution role.** An agent that escapes its Box can do whatever the role may do, and
  credentials copied out of the microVM work until they expire, unless the private VPC limits them.
  Apply Step 8, and check the roles with
  [IAM Access Analyzer](https://docs.aws.amazon.com/IAM/latest/UserGuide/what-is-access-analyzer.html),
  which reports AgentCore Runtime's two context keys as errors until it knows them
  ([Troubleshooting](verify-and-troubleshoot.md#setup-build-and-deploy)). Box doesn't change the
  [shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/).
- **Monitor.** Box sends each record once, without retry, so keep AWS CloudTrail and the gateway's
  logs too. The gateway keeps its application logs for 90 days, and they can hold request and response
  bodies: treat them as sensitive, or set `"enableApplicationLogs": false` on the gateway. In our
  runs they held 3 status lines per request, naming the target by its ID, with no path, headers,
  tokens or bodies. In
  [Amazon GuardDuty AI Protection](https://docs.aws.amazon.com/guardduty/latest/ug/ai-protection.html)
  findings, look for the gateway's role, which makes the model calls.
- **The runtime's log group holds the conversation.** The agent's spans carry prompts, answers, and
  tool input and output; Box relays the agent's own log records to every target, whatever its
  `include` says; and AgentCore Runtime keeps the agent's stdout in each session's
  `runtime-logs-<session ID>` stream. With Part 2, customer rows can be among them, so Part 2 keeps
  them out of all three. Its `[agent.env]` settings redact the spans and keep message content out of
  the model calls' log records: in our runs, every message and tool result in Part 2's `gen_ai` span
  events (177 at private-vpc, 216 at contained) read `[REDACTED]`, and its `gen_ai` log records (105
  and 131) held no message content. And `main.py` passes `callback_handler=None` to the agent, so
  that Strands prints nothing to stdout. We added that after our first runs: Strands' default
  handler printed each answer there, and an early demo put customer names in the session's stream.
  With the fix, the demo session's stdout, log records and spans held no customer name or address in
  our runs, at both levels. Without Part 2, all three hold the conversation. Teardown keeps the
  group: delete it when you're done.
- **Memory and actors.** The template's Memory keeps the conversation per `actorId`, across sessions,
  so give each user their own (`"actorId": "<user>"` in the payload). The actor comes from the
  caller.
- **Probes.** With `SAMPLE_PROBES = "1"`, any signed caller of the runtime, and any process on your
  machine under dev, can send `{"probe"}` and `{"selftest"}`. They return no secrets or file contents,
  but the history suite closes GitHub, the outbox and Memory for the rest of its Box. Before real use,
  set `SAMPLE_PROBES=0` in `.env`, run `01_create.sh` again, and deploy (`04_deploy.sh`).
- **The `shell` tool takes free-form text from the model**, but only Box's Shell runs it: the tool's one
  process call runs Box's `bash` alias, and the agent's own sandbox has no other shell. The policy
  permits read-only commands, and the tool's pre-filter accepts one line of them. If your security
  team doesn't accept that, give the model fixed read tools instead.
- **Prompt injection.** Project files, command output, GitHub responses, outbox replies and what Memory
  recalls can carry prompt injections; Box bounds what they can make the agent do.
  [Amazon Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html)
  can screen prompts too, untested through Box: the gateway's role would need `bedrock:ApplyGuardrail`.
- **What the model reads goes to Amazon Bedrock**, customer rows included. If model invocation logging
  is on in your account, it keeps those prompts too.
- **Never use `agentcore runtime exec` or `agentcore runtime shell`.** `exec` calls
  `InvokeAgentRuntimeCommand` and `shell` calls `InvokeAgentRuntimeCommandShell`, two IAM actions.
  Both run commands in the session's microVM outside Box, with no decision and no record. Step 8
  denies both to the execution role; keep both from people too.

## Cut access first

If something looks wrong, cut access first, and let a person decide when to restore it:

1. **Revoke the token at GitHub.** Deploy updates the provider in AgentCore Identity whenever a key is
   in `GITHUB_TOKEN`, `AGENTCORE_CREDENTIAL_GITHUB` or `agentcore/.env.local`, so a key that you change
   only in Identity comes back with the next deploy. Then remove the token file and the `.env.local`
   entry.
2. **Stop the session**:
   `aws bedrock-agentcore stop-runtime-session --agent-runtime-arn <ARN> --runtime-session-id <ID>`.
   The next invoke with that ID starts a fresh Box with an empty history, which reopens what the
   history rules closed (untested here; in our runs, a new session's Box started with an empty
   history: probes N3 and N4). Reuse neither the session nor its actor until a person has reviewed
   them.
3. **Check what Memory kept**:
   `aws bedrock-agentcore list-memory-records --memory-id <ID> --namespace /users/<actor>/facts` lists
   the actor's facts, and `--namespace-path /episodes/<actor>` its episodes and reflections;
   `batch-delete-memory-records` deletes those that a person flags. Untested here.
4. **To stop every GitHub call now**, run `agentcore remove credential --name github` and deploy, or
   delete the provider: the GitHub target fails until a deploy with a key restores it.
5. **Read what happened**: Box's records for the window (README Step 5's queries), the gateway's logs,
   the spans in the runtime's log group, and CloudTrail.

## Test your own rule

box-cli 0.3.3 has no policy test command, so the probes are the test kit:

1. Put the rule in a file of your own in the sample's `policy/` folder, such as `policy/my-rules.dw`
   (`05_verify.sh` looks up each rule that `expectations.tsv` names in `policy/*.dw`). Copy the file
   beside the profile, into `.work/<PROJECT_NAME>/.box/agent/local/`, and add it to `policies`.
2. In `.work/<PROJECT_NAME>`, with `BOX_PATH` on your `PATH` if `.env` sets it, read the joined
   policy: `box profile show .box/agent/local/profile.toml --format json --full | jq -r .policy`.
3. Add a probe to a suite in `app/agent/probes.py`, or reuse one, and a row to
   `scripts/expectations.tsv`.
4. Run `scripts/02_dev.sh restart`, then `scripts/05_verify.sh tools local --suite <suite>`.
5. Run `scripts/04_deploy.sh --build-only` to see whether build lists the rule among those that Box
   still applies.

A rule to start from, untested:

```cedar
@id("outbox_no_password_subjects")
forbid (principal, action == outbox::Action::"send_email", resource)
when { context.input.subject like "*password*" };
```

## Going further

- Give the outbox server `write_file` on one outbox file instead of `write` on its folder. Untested.
- Add rules of your own on the Box gateway. The CLI doesn't coordinate them with your Box policy,
  and they're unconfirmed for the gateway's passthrough targets.
- Box's guides to [MCP policy](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/mcp-policy.md),
  [policy for shell commands](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/shell-policy.md)
  and [actions and their fields](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/policy/actions.md)
  describe each action that a rule can read.
