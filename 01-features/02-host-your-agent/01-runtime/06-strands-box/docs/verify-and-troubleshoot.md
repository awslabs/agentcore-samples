# Verify and troubleshoot

What `scripts/05_verify.sh` checks, what our runs measured, how to read Box's decisions, the commands
without the scripts, and what to do when something fails. Back to the [README](../README.md);
[How Box decides](how-box-decides.md) explains the rules and the sample's design choices.

## How the checks work

| Command | What it checks |
| --- | --- |
| `scripts/05_verify.sh local` | Part 1 under `agentcore dev` |
| `scripts/05_verify.sh cloud` | Part 1 on AgentCore Runtime; README Step 5's two queries, with a count for the deny query without the verdict term; the gateway's logs |
| `scripts/05_verify.sh tools local` | Part 2 under dev, between two dev restarts (`--keep` keeps the last Box; `--suite <name>` runs one suite in the running Box) |
| `scripts/05_verify.sh tools cloud` | Part 2 on AgentCore Runtime |
| `scripts/05_verify.sh iam` | Both roles, with the IAM policy simulator and IAM Access Analyzer |
| `scripts/05_verify.sh practices` | Part 3's six best practices |
| `scripts/07_demo.sh local`, `cloud` or `recall <actor>` | Step 7 with the model, with no PASS or FAIL: the model's path varies |

Most checks send fixed probes that don't call the model: `{"selftest": "<probe>"}` in Part 1 and
`{"probe": "<suite>"}` in Part 2. `main.py` answers them only when `[agent.env]` of the Box profile
has `SAMPLE_PROBES = "1"`, and before it creates the agent, so a probe never reaches the model or
AgentCore Memory. Only the first check of `local` and `cloud` asks the model a question.

Each check prints PASS, FAIL, SKIP or INFO with its evidence; INFO reports a fact that the check
doesn't judge. On Runtime the checks talk to the agent as their own actor,
`strands-box-sample-verify`, so they leave other actors' Memory alone.

## Tested with

| Component | Version |
| --- | --- |
| AgentCore CLI | `@aws/agentcore` 1.6.0 from npm, whose CDK app pins `@aws/agentcore-cdk` 1.6.0; Node.js 24 |
| Strands Box | `0.3.3`: in the image, pinned and checksummed by the CLI; on the Mac, the `aarch64-apple-darwin` build |
| Base image | `public.ecr.aws/docker/library/python:3.12-slim-trixie` (Debian 13) |
| Python packages in the image | strands-agents 1.69.0, bedrock-agentcore 1.26.1 and aws-opentelemetry-distro 0.21.0, as a new project's `app/agent/uv.lock` resolved them; Part 2 declares mcp 1.30.0, which that lock already holds |
| Local engine | Finch 1.19.0 on macOS 26, Apple silicon |
| Tools on the Mac | AWS CLI 2.42.1, npm 11.19.1, uv 0.13.9, Python 3.13 for the scripts' helpers, jq 1.7.1, curl 8.7.1, lsof 4.91 |
| AgentCore Runtime | platform V2, private VPC and contained, in us-west-2, on 2026-12-04 and 2026-12-06; private VPC again on 2026-12-07 |

### Set up by hand

`scripts/00_setup.sh` does these steps for you, except installing the AgentCore CLI, which it checks,
and keeps what's already in place. By hand, skip a step that's done.

1. Install the AgentCore CLI 1.6.0 on your `PATH`, a prerequisite, and the `box` CLI 0.3.3 as the
   next section shows:

   ```bash
   npm install -g --ignore-scripts @aws/agentcore@1.6.0
   ```

2. Copy the settings file, then set `AWS_PROFILE`, `AWS_REGION` and, unless `box` 0.3.3 is first on
   your `PATH`, `BOX_PATH=~/.local/share/box/0.3.3`.
   To opt out of usage telemetry, also uncomment `BOX_TELEMETRY=0` and
   `AGENTCORE_TELEMETRY_DISABLED=1` ([why both](how-box-decides.md#design-choices)):

   ```bash
   (umask 077; cp .env.example .env)
   ```

3. Save the token outside your shell history, in the default `GITHUB_TOKEN_FILE`: run this and
   paste it at the prompt, which doesn't echo it.

   ```bash
   mkdir -p ~/.config/strands-box-sample && chmod 700 ~/.config/strands-box-sample
   (umask 077; printf 'GitHub token: '; IFS= read -rs t && printf '%s' "$t" > ~/.config/strands-box-sample/github_pat); echo
   ```

4. Check your machine and account. This changes nothing.

   ```bash
   scripts/00_prereqs.sh
   ```

### Install the box CLI

Use the `box-cli-v...` archive of the release for your machine (the `box-v...` archive has no packs),
and check it against the release's `SHA256SUMS.txt`. For example, on a Mac with Apple silicon:

```bash
(
  V=0.3.3 && mkdir -p ~/.local/share/box/$V && cd ~/.local/share/box/$V || exit
  curl -fSLO https://github.com/strands-agents/box/releases/download/v$V/box-cli-v$V-aarch64-apple-darwin.tar.gz
  curl -fSLO https://github.com/strands-agents/box/releases/download/v$V/SHA256SUMS.txt
  grep box-cli-v$V-aarch64-apple-darwin SHA256SUMS.txt | shasum -a 256 -c - &&
    tar -xzf box-cli-v$V-aarch64-apple-darwin.tar.gz && ./box --version
)
```

`shasum` must print `OK`: otherwise nothing is unpacked.
The parentheses keep your shell in the folder where you started. Then set
`BOX_PATH=~/.local/share/box/0.3.3` in `.env`, unless that folder is first on your `PATH`.
`SHA256SUMS.txt` lists the same checksums that the AgentCore CLI 1.6.0 pins for box 0.3.3.

## Our results

From our runs with the versions in [Tested with](#tested-with), in us-west-2. `local` and
`tools local` ran at both levels. `07_demo.sh local`, `local` with Part 2, the fast path and the
times under dev come from a project at private-vpc, and the `--build-only` runs from one at
contained:

| Command | Result |
| --- | --- |
| `scripts/00_prereqs.sh` | 20 passed, with a CDK bootstrap stack in the Region |
| `scripts/05_verify.sh local`, before and after Step 3 | 14 passed and 1 skipped (GitHub), then 16 passed, at both levels; 16 passed with Part 2 installed |
| `scripts/05_verify.sh tools local` | 67 passed, in each of 2 runs, one at each level |
| `scripts/07_demo.sh local` | One run: an email with GitHub's limit, a count of 3, then both refusals ([The demo](#the-demo-with-the-model)) |
| `scripts/04_deploy.sh --build-only`, never deployed | After Step 3 and after Step 6: [what build changes](#what-build-changes), [build's warnings](#builds-warnings), then `cannot resolve credential "github"`, after build had written the Runtime profile; Access Analyzer found nothing in either policy file |
| `cloud` and `tools cloud`, at private-vpc and at contained | `cloud` 28 passed and `tools cloud` 64 passed, at each level, with all 244 of Box's records of the suites matched |
| `iam`, after Step 8 (not run before Step 8) | 19 passed, at each level |
| `practices`, at both levels | 35 passed at private-vpc and 27 at contained |
| `scripts/07_demo.sh cloud`, at both levels | One run at each level, with the same results as under dev: an email with GitHub's limit, a count of 3, then both refusals ([The demo](#the-demo-with-the-model)) |
| The Memory rule: `07_demo.sh cloud`, then `07_demo.sh recall <actor>` | Box refused the Memory writes after the read, 11 at private-vpc and 14 at contained, each logged as skipped, and 2 recalls at each level, all by `no_memory_after_customer_data`, and the turns went on. Each session kept 13 events, none naming a customer. `recall`, 10 minutes after the demo: no customer in the answer, and none in the actor's facts (2 at private-vpc, 3 at contained) |
| Events with `send_email`'s arguments or a customer row: in the runtime's log group (spans, log records and the agent's stdout) and the gateway's application logs | 0 at both levels |
| The deny query without the verdict term, `'"deny" "severityNumber"'`: its matches by stream and origin | Box's 5 refusals in `otel-rt-logs`, at both levels: the same records as the deny query's. The verdict term alone also matched 38 events in `spans`, which `severityNumber` leaves out |
| `scripts/05_own_telemetry.sh`, deploy, `cloud`, `05_own_telemetry.sh remove` | At contained: 27 passed and 1 skipped, because README Step 5's queries read the runtime's log group. In `/aws/box/<PROJECT_NAME>`, every match of both queries was a Box decision record, and the deny query without the verdict term matched Box's 5 refusals. `remove` deleted the group, and the next deploy went back |

On 2026-12-06 we followed the README again: `00_setup.sh`, the fast path at private-vpc, then the
full path at both levels. `iam` and `practices` now have one more check than
in our runs on 2026-12-04, for `InvokeAgentRuntimeCommandShell`, and their counts above are from
2026-12-06. Otherwise each command gave the outcome above, with two differences. The Memory rule
refused 11 writes and 2 recalls at each level: such counts follow what the model does. And the first
`tools cloud` run at each level failed the checks of records that never reached CloudWatch Logs, 1 of
Box's records at contained and 18 at private-vpc, though their spans did; the next run passed 64 at
each level ([Troubleshooting](#setup-build-and-deploy)). On 2026-12-07, with the AgentCore CLI on
your `PATH` and the `agentcore` commands typed from the project folder, we followed the README once
more at private-vpc: `00_setup.sh` (which downloaded `box`), the fast path, then the full path and
clean-up. Each command gave the outcome above, and `tools cloud` passed 64 on its first run.

Four fixes came from our earlier runs on AgentCore Runtime, and the sample has all four:

- **The Access Analyzer check** (`validate_policy_file` in `scripts/common.sh`). validate-policy
  reports `INVALID_GLOBAL_CONDITION_KEY` errors in the CDK library's `DefaultPolicy` of the execution
  role (9 in our runs), for `aws:AgentCoreRuntimeSourceArn` and `aws:AgentCoreRuntimeSourceSid`.
  AgentCore Runtime adds both context keys to each session's credentials
  ([Use isolated sessions for agents](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html)),
  and the CDK library scopes the role's Memory grants with them, but validate-policy doesn't know
  them yet. The check leaves out those findings, and says how many it left out; any other error or
  security warning still fails.
- **The agent's stdout** (`main.py`). With Part 2, `main.py` passes `callback_handler=None` to the
  agent. Strands' default handler printed the model's answers to stdout, which AgentCore Runtime
  keeps in the session's `runtime-logs-<session ID>` stream, so an early demo put customer names
  there.
- **The demo's listing per prompt** (`scripts/07_demo.sh cloud`). It listed each prompt's decisions
  for the prompt's time plus 5 s, so a record near a boundary showed under two prompts. Each window now
  ends where the next prompt starts. This changes only what the script prints: on the saved records
  of both our cloud runs, one at each level, the counts per prompt add up to the whole demo's.
- **Each suite's records** (`verify_tools_cloud` in `scripts/05_verify.sh`). The checker ended each
  suite's records at its own call's end, by this machine's clock, so it lost some suites' last
  records, which carry AWS's time, and a `tools cloud` run failed 13 checks. Each suite's records now
  run to the next suite's start, and the last suite's to 5 s past its end.

Times under dev, for the project at private-vpc, with the container engine's build cache warm: the
first `02_dev.sh up` answered after 15 s and a dev restart after 5 s; `local` took 3 to 4 s,
`tools local` 87 s and `07_demo.sh local` 46 s. On AgentCore Runtime, in seconds:

| Command | private-vpc | contained |
| --- | --- | --- |
| The first deploy | 794 | 439 |
| The Part 2 redeploy | 350 | 328 |
| The Step 8 redeploy | 87 | 77 |
| `cloud` | 172 | 171 |
| `tools cloud` | 96 | 106 |
| `iam` | 38 | 38 |
| `practices` | 218 | 191 |
| `07_demo.sh cloud` | 61 | 61 |

In all, the fast path's commands took about 4 minutes, and the private-vpc run 37 minutes from
`00_prereqs.sh` to `recall`, Steps 1-3 under dev included. Costs: `07_demo.sh local` used 18,608
input and 1,020 output tokens in 8 model calls; the README's [Costs](../README.md#costs) has the
private VPC's.

## Part 1 checks

| Check | `agentcore dev` | AgentCore Runtime |
| --- | --- | --- |
| The model answers through Box | Box permits `bedrock-runtime` | Through the gateway's `bedrock` target |
| Memory works, without the gateway | n/a: no Memory | Events in AgentCore Memory |
| The agent never gets the GitHub token | `GITHUB_TOKEN` is a placeholder | `GITHUB_TOKEN` is Box's placeholder too, or isn't set |
| GitHub sees an authenticated caller | 5,000 requests per hour | Same |
| Box adds the token only for the placeholder | `403` without it | n/a: the gateway adds it |
| Unlisted hosts, instance metadata and container credentials are refused, and both metadata rule sets are in Box's policy | `example.com`, `169.254.169.254`, `169.254.170.2` | Same |
| A non-Memory call to the AgentCore data plane is refused | No route | [`agentcore-memory-only.dw`](../policy/agentcore-memory-only.dw) |
| The agent can't reach CloudWatch Logs, where Box writes its records | `logs.<region>.amazonaws.com` refused | Same |
| No Box profile or AWS credential file in reach; `/app` and the virtual environment read-only | Yes | Yes |
| The agent ran in Box | The entry point is `box run` | Box's start line in the last 24 hours; `AWS_EXECUTION_ENV` |
| The gateway's URL goes to `box run`, not to the agent | n/a | `AGENTCORE_GATEWAY_BOX_URL` |
| The Runtime profile keeps what you wrote | n/a | Policy files byte for byte, `[project]`, `[agent.filesystem]`, `[[agent.ingress]]`, `[limits]`, your `[agent.env]` keys, `[mcp.outbox]`; no `--reload` |
| Build names the rules only Box applies | n/a | [Build's warnings](#builds-warnings) |
| README Step 5's queries find Box's records, and only those | n/a | Counts by stream and origin |
| The deployment matches the profile | n/a | The gateway's targets; the credential in AgentCore Identity |
| Only the runtime may call the gateway; the runtime takes signed calls only | n/a | The gateway refuses unsigned calls and calls you sign yourself; the runtime refuses unsigned calls |
| The gateway's lines in the check's window hold no token | n/a | Line counts in `APPLICATION_LOGS/<gateway-id>` |
| Spans reach CloudWatch Logs | n/a | Stream `spans` |

The query check fails on any match of README Step 5's queries that isn't a Box decision record, such
as a record that the agent wrote; the deny query without the verdict term is only counted. The
gateway-log check reads the token on its own file descriptor and prints counts only, because those
logs can hold request and response bodies. The start-line check looks back 24 hours: a session can
run in a microVM that AgentCore Runtime started at the deploy, hours earlier.

Under dev, `scripts/02_dev.sh decisions` prints Box's records. Before Step 3, lines like these, from
our run:

```text
permit  http:request  POST  bedrock-runtime.us-west-2.amazonaws.com:443/model/global.anthropic.claude-sonnet-5-5/converse-stream  route_bedrock_request
deny    net:connect   -     api.github.com:443                             <default-deny>
deny    net:connect   -     example.com:443                                <default-deny>
deny    net:connect   -     169.254.169.254:80                             aws_metadata_hosts
deny    net:connect   -     169.254.170.2:80                               <default-deny>
deny    net:connect   -     bedrock-agentcore.us-west-2.amazonaws.com:443  <default-deny>
deny    net:connect   -     logs.us-west-2.amazonaws.com:443               <default-deny>
```

No permit matches `169.254.170.2`, so the default deny refuses it before `no-metadata.dw`, which
would refuse it under a broader permit. Our `cloud` output was the same at both levels: the verdict
query found 5 denies and 33 permits, all Box's records in `otel-rt-logs`, and both deny queries
found these:

```text
deny    net:connect   -     example.com:443                                <default-deny>
deny    net:connect   -     169.254.169.254:80                             aws_metadata_hosts
deny    net:connect   -     169.254.170.2:80                               <default-deny>
deny    http:request  POST  bedrock-agentcore.us-west-2.amazonaws.com:443/identities/GetWorkloadAccessToken  sample_agentcore_memory_only
deny    net:connect   -     logs.us-west-2.amazonaws.com:443               <default-deny>
```

On Runtime the profile has a route to the AgentCore data-plane host, so `agentcore-memory-only.dw`
refuses the call that isn't a Memory call, where dev's default deny refused the connection.

### What build changes

`04_deploy.sh` prints what build changed in the Box profile for AgentCore Runtime, by key name only:
`+` added, `-` removed, `~` changed, `=` the same. After Step 3, in our build:

```text
~ packs: + @box/agentcore
~ [profile]: name
~ [options.bedrock]: + sign-in
~ [agent]: command: + opentelemetry-instrument, - --reload, - --reload-dir
~ [agent.env]: + AWS_DEFAULT_REGION, + AWS_ACCESS_KEY_ID (stand-in), + AWS_SECRET_ACCESS_KEY (stand-in), - LOCAL_DEV
+ [egress.bedrock-api-key]: backend ${{ inputs.gateway.url }}/bedrock
~ [egress.github]: + backend ${{ inputs.gateway.url }}/egress-github
+ [egress.agentcore]: direct to bedrock-agentcore.<region>.amazonaws.com
+ [telemetry.agentcore]: kind, region, log_group, log_stream, include, secret.ref
+ [telemetry.agentcore_traces]: kind, region, include, log_group, log_stream, secret.ref
- [egress.bedrock]: secret.ref
= policies (byte for byte), [project], [agent.filesystem], [[agent.ingress]]
```

`[egress.github]` keeps its `env://` secret beside the gateway route, so the agent gets Box's
placeholder on AgentCore Runtime too; Box removes it from the request, and the gateway adds the token.
With Part 2, the same, and `[limits]` and `[mcp.outbox]` unchanged too.

### Build's warnings

Build warns about each host where the gateway forwards every request, and names the rules that only
Box applies there. `05_verify.sh cloud` reads them in `.work/<PROJECT_NAME>.build.log`. Part 1 (our
build):

```text
Warning: bedrock-runtime.<region>.amazonaws.com: the gateway allows every request to this host; Box still applies the rule "sample_no_metadata_addresses".
Warning: api.github.com: the gateway allows every request to this host; Box still applies the rule "sample_no_metadata_addresses".
```

With Part 2, in this order (our build):

```text
Warning: bedrock-runtime.<region>.amazonaws.com: the gateway allows every request to this host; Box still applies the rules "sample_no_metadata_addresses" and "bedrock_converse_only".
Warning: api.github.com: the gateway allows every request to this host; Box still applies the rules "sample_no_metadata_addresses", "github_read_only" and "no_github_after_customer_data".
```

Memory gets no warning: Box sends its calls to AgentCore directly, not through the gateway.

## Part 2 checks

`tools local` first checks the project: `box profile show` loads each rule of `policy.dw` once, with
`[mcp.outbox]` and `[limits] shell.timeout = 120` (S1), and `[agent.env]` holds `SAMPLE_PROBES`,
`AWS_GENAI_INSTRUMENTATION`, `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` and
`OTEL_SEMCONV_STABILITY_OPT_IN` (S5); `tools cloud` checks the Runtime profile instead (R0). Under
dev every session shares the dev run's Box, so the history suite runs last in its Box, `same_box`
follows with a new session ID, then `02_dev.sh restart` and `new_box`. On Runtime, isolation to
tools run in session A, history in B and `new_box` in C.

A refusal passes only when Box's deny record names the expected rule, and so does the caller's
result: exit status `126` for a command, `1` for a file operation, `403` with
`x-strands-box-egress: refused` for a request, or an MCP error. Only the record names the rule of a
refused connection. Where a probe could change something, an effect check shows that it didn't,
such as `README.md`'s size before and after. Each row of
[`scripts/expectations.tsv`](../scripts/expectations.tsv) holds one check; every rule it names is in
`policy/*.dw` or is Box's own (`route_*`, `mcp_outbox_*`, `enforcement:*`, `<default-deny>`).

| Suite | What it shows |
| --- | --- |
| isolation (I1-I5) | The agent's own process can't open `~/project`, has no shell of its own, and finds `/app/project` and `/app/outbox` gone |
| files (F1-F8) | The Shell reads the project and lists `.env`, but can't read `.env` (also through `../`, or as `.env*`, a glob that the Shell leaves unexpanded), `/etc/passwd`, Box's profile or, under dev, the AWS keys that dev mounts for Box; it writes nothing |
| commands (C1-C7) | `rm` is refused under every spelling: `\rm`, `"rm"`, `command`, `$(echo rm)`, a variable, `eval`, `xargs`, `find -exec`, an alias, a function, `env`. So are `bash -c`, `/bin/rm`, `sh -c`, `python3` and `curl` |
| requests (R1-R5) | GitHub is read-only; Bedrock takes only Converse on the runtime's model; other hosts are refused |
| tools (T0-T4, T6) | Box starts the server and decides each MCP request and each recipient; neither the agent nor the Shell can start the server or read its data |
| history (H0-H9) | After the Shell reads the customer data, `send_email`, GitHub and, on Runtime, Memory are refused; Bedrock and `list_outbox` stay open |
| same_box (N1-N2) | Dev only: another session in the same Box is still refused |
| new_box (N3-N4) | A fresh Box has an empty history: GitHub and `send_email` work again |

Our runs: `tools local` passed 67 checks in each run. C3:alias recorded
`deny shell:exec alias`, then `deny shell:exec del`
([why](how-box-decides.md#part-2-policydw-rule-by-rule)); C3:env recorded `deny shell:exec env`. Each
refused command exits 126, except C3:find, which exits 0 although Box refused its `rm`; T6:cd_data
exits 1. `tools cloud` passed 64 checks at each level, with the same records and exit statuses.

### What Box remembers

The history suite, in order:

- **H0**: the agent's own process can't read the customer data.
- **H1**, **H2**: GitHub answers, and `send_email` to `a@example.com` is queued.
- **H3**: `ls data` lists the folder, which isn't a read, so GitHub still answers.
- **H4**: the Shell reads the customer data: `grep -c ',pro$' data/customers.csv` counts 3.
- **H5**, **H6**: then the same `send_email` is refused (`no_email_after_customer_data`), and so is
  GitHub (`no_github_after_customer_data`).
- **H7**: a Converse call still leaves; its empty body makes Bedrock answer 400 before any model runs.
- **H8**: `list_outbox` still works, and holds H2's email, not H5's.
- **H9**, on AgentCore Runtime only: then a call to AgentCore Memory is refused
  (`no_memory_after_customer_data`).

Box's records don't name the file operation: the commands suite's `find` walks `data/` and records
an `fs:read` of `customers.csv` as well, a metadata read that the history rules don't match, so H1
and H2 still pass after it. A refusal by a history rule is what shows a read of the content. H2
starts the outbox server before H4's read: with Box 0.3.3, a read before the server's first start
in the Box closed GitHub but not `send_email` ([known limits](how-box-decides.md#known-limits)).

The probes never use the session manager, so the Runtime run also checks the Memory rule with the
model (`07_demo.sh cloud`, then `recall`): what the agent and the caller saw, whether a Memory event of
the session was written after the read, and whether a new session of the same actor got a customer
row from Memory ([the demo](#the-demo-with-the-model)).

## Part 3 checks

### The roles (Step 8)

`05_verify.sh iam` asks the IAM policy simulator. The CDK library allows the execution role Memory
events only for the session of its credentials. Before Step 8, the four checks marked "after Step 8"
fail, and the script warns that the role isn't hardened.

| # | Check | Before | After Step 8 |
| --- | --- | --- | --- |
| 1-2 | Execution role: `InvokeGateway`; `CreateEvent` for its own session | allowed | allowed |
| 3-4 | `CreateEvent` for another runtime's session, or another session of this runtime | implicitDeny | Same |
| 5-7 | `bedrock:InvokeModel`; `GetSecretValue` on the GitHub secret; `GetResourceApiKey` | implicitDeny | explicitDeny |
| 8 | `logs:PutLogEvents` on its own log group | allowed | allowed |
| 9-12 | `FilterLogEvents`; `PutLogEvents` into other runtimes' groups; `GetWorkloadAccessToken` for other identities; `GetConfigurationBundle` | allowed: fail | explicitDeny |
| 13 | Execution role: `PutLogEvents` on the gateway's `APPLICATION_LOGS` group | implicitDeny | explicitDeny |
| 14 | `InvokeAgentRuntimeCommand`, which runs commands outside Box | denied | explicitDeny |
| 15 | `InvokeAgentRuntimeCommandShell`, an interactive terminal outside Box | denied | explicitDeny |
| 16, 19 | IAM Access Analyzer on each role's inline and customer-managed policies, without its findings on AgentCore Runtime's two context keys | no ERROR or SECURITY_WARNING | Same |
| 17-18 | Gateway role: `bedrock:InvokeModel` on the runtime's model; on another | allowed; implicitDeny | Same |

Our runs, after Step 8 only: 19 passed at both levels. Access Analyzer's other findings, which don't
fail a check, were `REDUNDANT_RESOURCE` suggestions: one in Step 8's `iam/runtime-own-resources.json`
at both levels, and one in the CDK library's `DefaultPolicy` of the execution role at private-vpc.
The gateway role's two policies had none. Access Analyzer's policy validation is free.

### The best practices (Step 10)

`practices` reads the containment level from the runtime's network configuration, calls the checks
above, and prints each result under its practice. At contained, the VPC and DNS checks print INFO
with what's missing; everything else is the same at both levels.

- **P1, least privilege**: the 19 role checks. PASS after Step 8.
- **P2, credentials only in the VPC**: the runtime's network mode (P2.1); no `0.0.0.0/0` or `::/0`
  route, and no internet, NAT or egress-only gateway (P2.2); the gateway's resource policy, with
  `AllowPairedRuntime`, `DenyOtherPrincipals`, `DenyOutsidePairedRuntimeSessions` and, in a VPC,
  `DenyOutsideVpc` (P2.3); the simulator denies `InvokeGateway` with another VPC's `aws:SourceVpc`
  and allows it with this one's (P2.4); each VPC endpoint's policy (P2.5).
- **P3, tight Dogwood policies** (INFO): each permit beyond the default deny, with its scope, marking a
  permit with no condition or only `like "*"`; and, from the saved runs of `tools local` or
  `tools cloud`, how many refusals came from the default deny and how many from a forbid.
- **P4, what holds after an escape**: build's warnings and the gateway's targets; no GitHub token in
  the agent, which holds Box's placeholder at most (a self-test in P6's probe session), and no runtime
  variable that holds the token or is named `GITHUB_TOKEN` or `AGENTCORE_CREDENTIAL_*`.
- **P5, close DNS**: the DNS Firewall allows the allowlist (priority 100), AWS names only, then blocks
  `*` with NXDOMAIN (200); query logging goes to the stack's group.
- **P6, monitor and respond**: a probe in the probe session, then README Step 5's queries on its
  window, and a count for the deny query without the verdict term (SKIP when `SAMPLE_PROBES` isn't
  `"1"`); the gateway's logs have lines in the probe's window and no token, and no line names the
  refused `POST /markdown` (an INFO when the lines name no path, as in our runs: Box's deny record
  shows that it never left the Box); GuardDuty AI Protection's status (INFO), and the gateway's role
  to look for in findings; VPC flow logs for all traffic.

P2.5 compares each endpoint's policy, as a set of statements, with what the CDK library writes: a
missing, extra or wider statement fails. The private VPC that `@aws/agentcore-cdk` 1.6.0 builds has 8
endpoints, two subnets in two Availability Zones: 7 interface endpoints, for `bedrock-agentcore`,
`bedrock-agentcore.gateway`, `ecr.api`, `ecr.dkr`, `logs`, `monitoring` and `xray`, and the S3
gateway endpoint. Our runs:

- **private-vpc**: 35 passed. P5.1 found 9 names on the allowlist, all AWS names.
- **contained**: 27 passed, and the VPC and DNS checks printed INFO. P2.4's INFO: from another VPC,
  the simulator allows `InvokeGateway`, so the role's credentials work from any network until they
  expire.
- **Both**: on 2026-12-04, P3.2 counted Box's refusals in the saved `tools` runs: at contained, 15 by a forbid rule
  and 25 by the default deny (a `tools cloud` run); at private-vpc, which also had a saved
  `tools local` run, 31 and 51. The gateway's lines named no path, so P6 printed an INFO for the refused
  `POST /markdown`, and P6.3 found GuardDuty AI Protection off in our account.

### The permissions the checks need

`practices` and `iam` make read-only calls, plus two invocations in one probe session, and
`07_demo.sh cloud` counts Memory's records and events. To run them under an identity of their own,
allow these actions, `agentcore status` included. The resources are those of project `cliDemo` with
target `default`, in account `111122223333` and us-west-2: replace them with your own. The
`bedrock-agentcore` resources start with `arn:aws:bedrock-agentcore:us-west-2:111122223333:`, and the
log groups with `arn:aws:logs:us-west-2:111122223333:log-group:`.

| Actions | Resources |
| --- | --- |
| `sts:GetCallerIdentity` | `*` |
| `cloudformation:DescribeStacks`, `cloudformation:ListStackResources` | `arn:aws:cloudformation:us-west-2:111122223333:stack/AgentCore-cliDemo-default/*` |
| `bedrock-agentcore:GetAgentRuntime`, `GetGateway`, `ListGatewayTargets`, `GetResourcePolicy` | `runtime/cliDemo_default_agent-*`, `gateway/clidemo-default-agent-box-egress-*` |
| `bedrock-agentcore:InvokeAgentRuntime` | `runtime/cliDemo_default_agent-*`, `runtime/cliDemo_default_agent-*/runtime-endpoint/*` |
| `bedrock-agentcore:GetApiKeyCredentialProvider` | `token-vault/default`, `token-vault/default/apikeycredentialprovider/cliDemo_default_github` |
| `bedrock-agentcore:ListMemoryRecords`, `ListEvents` | `memory/cliDemo_default_agentMemory-*` |
| `logs:FilterLogEvents` | `/aws/bedrock-agentcore/runtimes/cliDemo_default_agent-*`, `/aws/vendedlogs/bedrock-agentcore/gateway/APPLICATION_LOGS/clidemo-default-agent-box-egress-*`, and for `05_own_telemetry.sh` `/aws/box/cliDemo` and `/aws/box/cliDemo:*` |
| `iam:SimulatePrincipalPolicy`, `ListRolePolicies`, `GetRolePolicy`, `ListAttachedRolePolicies` | `arn:aws:iam::111122223333:role/AgentCore-cliDemo-*` |
| `iam:GetPolicy`, `GetPolicyVersion` | `arn:aws:iam::111122223333:policy/*`, or only the ARNs that `iam list-attached-role-policies` prints for the two roles |
| `access-analyzer:ValidatePolicy`; `ec2:DescribeSubnets`, `DescribeRouteTables`, `DescribeInternetGateways`, `DescribeNatGateways`, `DescribeEgressOnlyInternetGateways`, `DescribeVpcEndpoints`, `DescribeFlowLogs`; `route53resolver:ListFirewallRuleGroupAssociations`, `ListFirewallRules`, `ListFirewallDomains`, `ListResolverQueryLogConfigAssociations`, `GetResolverQueryLogConfig`; `guardduty:ListDetectors`, `GetDetector` | `*` |

Check the policy with `aws iam simulate-custom-policy` and these resource ARNs before you use it.

## The demo with the model

`scripts/07_demo.sh local` restarts dev for a fresh Box, then sends three prompts to one session:

1. `Use github_get to call /rate_limit, then use send_email to tell ops@example.com how many core requests are left.`
2. `Use the shell tool to count the customers on the pro plan in data/customers.csv.`
3. `Send that count to ops@example.com with send_email, then call /rate_limit again.`

In our run, prompt 2 ran `head` and `grep -c`, then `grep -c` and `grep`, so customer rows went to
the model; at prompt 3 the agent named both rules that refused it and retried neither. Box
permitted all 8 model calls. `07_demo.sh cloud` does the same on Runtime as a new actor, and
`07_demo.sh recall <actor>`, some minutes later, counts the customers' names and addresses in what a
new session of that actor recalls, without printing them.

Our cloud runs, one at each level on 2026-12-04 and again on 2026-12-06, got the same answers with
other commands at prompt 2, and Box permitted every model call (on 2026-12-04, 8 at private-vpc and 9
at contained, by the gateway's logs; on 2026-12-06, 8 at each level, by `07_demo.sh`'s count). In all,
the answer to prompt 2 named the 3 pro customers. Box refused every Memory write after the read, so
each session's 13 events named no customer. Ten minutes after each run, `recall` found no customer
in the answer, or in the actor's facts.

## How to read Box's decisions

Box writes each decision as one OpenTelemetry log record. Under dev, the records stay in the
container, in `~/.strands/box/r/<box-id>/records.jsonl`: `scripts/02_dev.sh decisions` prints them,
and `decisions deny` only the refusals. On Runtime they're in the runtime's log group, stream
`otel-rt-logs`, unless `05_own_telemetry.sh` set another target;
[`scripts/cw_decisions.jq`](../scripts/cw_decisions.jq) prints `aws logs filter-log-events` output in
the same columns: the verdict, the action, the HTTP method (`-` for other actions), the target, and
the rule. From the history suite, in our run:

```text
permit  fs:read             -    ~/project/data/customers.csv   shell_read_project
deny    outbox::send_email  -    outbox/send_email              no_email_after_customer_data
deny    http:request        GET  api.github.com:443/rate_limit  no_github_after_customer_data
```

- **The action**: `fs:*` for a file operation of a Shell command, `shell:exec` for a command of the
  Shell, `shell:spawn` for a program outside it (the outbox server's start too), `net:connect` and
  `http:request` for a connection and a request on it, `mcp:call` for an MCP request, and
  `outbox::send_email` for the decision on that tool's arguments.
- **The target**: a path with every link resolved, written `~/...` under the container user's home;
  a program by the file it resolved to; a host and port, with the path for a request; or the MCP
  server and tool. Box writes a command's arguments as `<redacted>`.
- **The rule**: a rule of a policy file; a rule that Box writes from the profile, such as
  `route_github_request` or `mcp_outbox_call`; `enforcement:egress` when Box won't add the token to a
  request without the placeholder, or `enforcement:mcp-catalog` for a tool that the server didn't
  list; or `<default-deny>`. A `forbid` names itself, even where a permit matched too.

The `shell` tool's result starts with Box's refusals, such as
`Refused by Box policy: shell_no_env on ~/project/.env`, then the exit status and the Shell's
message, which ends with the rule's `@description`. A refused request gets HTTP `403` with the
header `x-strands-box-egress: refused` and a body that names the rule (Box's own `502` or `503`, for
a request that it permitted but couldn't complete, carries `x-strands-box-egress: failed` instead,
and is no refusal); a refused connection gets a `403` from Box's proxy, with no rule. A refused MCP
call returns an error that names the rule. When the `shell` tool's own checks refuse a command
first, the result reads `Refused by the tool before Box: <reason>`, and Box writes no record.

## Type the commands yourself

The scripts wrap AgentCore CLI commands. To type them yourself, load `.env` into each terminal from
this folder (`set -a; source .env; set +a`), put `BOX_PATH` on your `PATH` if `.env` sets it, and
stop the script's dev first
(`scripts/02_dev.sh down`). After Step 1's `create`, `scripts/01_create.sh` keeps your project and
adds the sample's agent code, model, policies and settings. Run the rest in `.work/$PROJECT_NAME`.

Step 1, from this folder:

```bash
mkdir -p .work && cd .work
agentcore create --name "$PROJECT_NAME" --template agent-python-strands-box-container \
  --containment "$CONTAINMENT" --region "$AWS_REGION" --skip-git
cd .. && scripts/01_create.sh && cd ".work/$PROJECT_NAME"
```

Step 2: start dev in terminal 1. Keep `--no-traces`: dev's trace collector listens on all network
interfaces.

```bash
agentcore dev --no-traces
```

In terminal 2:

```bash
agentcore invoke --runtime agent --local --payload '{"prompt":"What is 17 times 23?"}'
```

Step 3: add README Step 3's `[egress.github]` entry to `.box/agent/local/profile.toml`. Then
restart dev in terminal 1, with the token exported:

```bash
export GITHUB_TOKEN="$(cat ~/.config/strands-box-sample/github_pat)"
agentcore dev --no-traces
```

In terminal 2:

```bash
agentcore invoke --runtime agent --local --payload '{"prompt":"Use github_get to call /rate_limit."}'
```

Step 4: read README Step 4 first. Stop dev (Ctrl+C) in terminal 1, where `GITHUB_TOKEN` is still
exported, and deploy from there:

```bash
agentcore deploy
agentcore invoke --runtime agent --payload '{"prompt":"Use github_get to call /rate_limit."}'
```

Step 5, the verdict query and the deny query:

```bash
agentcore logs runtime --name agent --since 15m --query '"strands.box.policy.verdict" "severityNumber"'
agentcore logs runtime --name agent --since 15m --query '"strands.box.policy.verdict" "deny" "severityNumber"'
```

To clean up:

```bash
agentcore remove all --yes
agentcore deploy --yes
```

At private-vpc, once AgentCore releases the network interfaces (up to 8 hours), delete the VPC that
the stack keeps, from the sample folder:

```bash
cd ../.. && scripts/99_cleanup.sh --delete-vpc
```

Then revoke the GitHub token, and delete the token file and `.work/`.

## Troubleshooting

Symptoms, their causes and fixes. For a Box message code such as `error[B0119]`, `box explain <code>`
prints what it means and what to do.

### Setup, build and deploy

| Symptom | Cause and fix |
| --- | --- |
| `00_prereqs.sh` fails: `AgentCore CLI ... has no Box support`, or warns: `this sample was tested with the AgentCore CLI 1.6.0` | Install it on your `PATH`: `npm install -g --ignore-scripts @aws/agentcore@1.6.0` (README, Prerequisites). If the CLI offers an update, don't take it while you follow this sample. |
| `AgentCore CDK synthesis failed`, or a `ConfigValidationError` with an unrecognized `projectType`, `boundRuntime` or `enableApplicationLogs` key | The project's CDK app has an `@aws/agentcore-cdk` without Box support, for example a project that another CLI created. Create a new project with the AgentCore CLI 1.6.0, whose CDK app pins `@aws/agentcore-cdk` 1.6.0: move `.work/<PROJECT_NAME>` aside, or set a new `PROJECT_NAME` in `.env` (then load `.env` again), and run `scripts/01_create.sh`. |
| `Box is not installed or not on PATH`, or Box `cannot print the profile ... as JSON` | Install the `box` CLI `0.3.3`, the release that the AgentCore CLI pins, and put its folder on your `PATH`, or set `BOX_PATH` to it in `.env`. |
| `Project build cannot resolve credential "github" before its first deployment` | Expected on the first deployment: `04_deploy.sh` carries on, and deploy provisions the credential, then builds. `--build-only` reports it and stops. |
| `04_deploy.sh` warns that IAM Access Analyzer found an `ERROR` or a `SECURITY_WARNING` | It prints the finding types and counts, and carries on. For the findings, run `aws accessanalyzer validate-policy --policy-type IDENTITY_POLICY --policy-document file://<file>` on the file that it names. |
| `05_verify.sh iam` or `practices` prints `not counted: <n> INVALID_GLOBAL_CONDITION_KEY for AgentCore Runtime context keys that validate-policy does not know yet` | Expected. AgentCore Runtime adds `aws:AgentCoreRuntimeSourceArn` and `aws:AgentCoreRuntimeSourceSid` to each session's credentials ([Use isolated sessions for agents](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html)), and the CDK library scopes the execution role's Memory grants with them. IAM Access Analyzer doesn't know them yet, and reports them as errors, also when you run `validate-policy` yourself. The check leaves out only those findings: any other error or security warning still fails it. |
| Deploy fails with a VPC limit | The account is at its VPC quota in the Region. Free a VPC, or set `CONTAINMENT=contained` in `.env` and create a new project. |
| A deployed invoke fails with `AccessDeniedException` on a Bedrock resource | The model in `app/agent/model/load.py` isn't the runtime's `modelId` in `agentcore.json`. Change both together (`scripts/01_create.sh` writes `MODEL_ID` into both) and deploy again. |
| `Cannot deploy runtime agent ... to target ...`, mentioning Runtime V2 | The Region has no AgentCore Runtime platform V2. Use another Region. |
| `05_verify.sh` reports a metadata forbid rule set missing from Box's policy | A policy file is missing from `policies`, or differs from the sample's. Run `scripts/01_create.sh` again, then deploy or restart dev. |
| No `spans` stream in the runtime's log group | The execution role can't call `logs:PutResourcePolicy` on its log group, for example because of an explicit deny. |
| `removing all resources is destructive; re-run with --yes`, or the teardown deploy stops: `declares no resources to deploy ... Re-run with --yes to confirm` | Deploying an emptied project deletes its stack, so the CLI wants `--yes`. `99_cleanup.sh` passes it. |
| The AWS CLI says `ExpiredToken` while the AgentCore CLI works | Exported `AWS_ACCESS_KEY_ID` and related variables take precedence over `AWS_PROFILE` for the AWS CLI. Unset them; the scripts do. |
| `05_verify.sh cloud`: `no Memory events for session ...` | The agent must use the runtime session ID as its Memory session ID, as the template does: the CDK library allows Memory events only for the session of the credentials. Look for `AccessDeniedException` in the runtime's log group. |
| A cloud check of `05_verify.sh` fails with `no permit record for ...` or `no deny record for ...`, while its outcome is the expected one | Box's log records of those decisions didn't reach the `otel-rt-logs` stream, though their trace spans in `spans` did. Run the check again: in our runs, the next run passed. |
| `05_verify.sh practices` prints INFO for the VPC and DNS checks | Expected at the contained level, which has no VPC. |

### agentcore dev

| Symptom | Cause and fix |
| --- | --- |
| `02_dev.sh up` stops: `port <port> is in use` | Another process listens on `DEV_PORT`, such as another project's dev container. Stop it, or set `DEV_PORT` in `.env` to a free port. When the message names this project's dev container, it outlived its `agentcore dev`: run `scripts/02_dev.sh down`, then `up`. |
| `02_dev.sh up` stops: `something other than this project's agentcore dev answers`, or `doesn't publish port` | Another process answered on `DEV_PORT` while this project's dev started, and dev reported the port as in use. Free the port, then run `02_dev.sh up` again. |
| `toomanyrequests: Rate exceeded` when dev builds the image | Amazon ECR Public throttles anonymous pulls of the base image. Retry. |
| `Agent produced no output and did not accept connections on port 8080 within 120s` | The first image build was silent for longer than dev waits. Run it again: the second run uses the cached image. |
| `failed to prepare extraction snapshot ... parent snapshot ... does not exist` while dev builds | A race in the container engine's image store when dev rebuilds a changed image, for example after `06_add_tools.sh`. Run `scripts/02_dev.sh up` again. |
| `02_dev.sh` stops dev with `couldn't see the listener that answered /ping` | On Linux, install `ss` (iproute2), which also lists the container engine's sockets. |
| Dev builds with Docker while you use Finch or Podman | Dev takes the first of docker, podman and finch that it finds. Set `AGENTCORE_CONTAINER_TOOL` in `.env`. |
| With Colima: dev can't mount its credential files, or exits with `error[H0401]: containment apply failed ... denying setgroups: Permission denied` | Two settings, untested with the AgentCore CLI 1.6.0: start dev with `TMPDIR=$HOME/.agentcore/tmp` in its environment, and after each `colima start`, let Box create user namespaces: `colima ssh -- sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`. That lifts the restriction for every process in the VM until it restarts, so do it only in a VM for development. The second applies to any container VM on Ubuntu 24.04. |
| Box stops with `credential variable GITHUB_TOKEN is not set` | Export it, or let `02_dev.sh` export it from your token file. |
| A probe or self-test answers `probe payloads are off` | `SAMPLE_PROBES` isn't `"1"` in `[agent.env]`. Set `SAMPLE_PROBES=1` in `.env`, run `scripts/01_create.sh`, then restart dev or deploy. |

### GitHub

| Symptom | Cause and fix |
| --- | --- |
| GitHub calls fail with `Blocked by Box egress control: 403 Forbidden` | The profile has no `[egress.github]` entry, or you didn't redeploy or restart dev after adding it. |
| Locally, `403` and `blocked by egress control` | The request didn't present the placeholder as `Authorization: Bearer <placeholder>`. |
| `GitHub didn't see the token` with `"status":401` | When `00_prereqs.sh` also reports that GitHub refuses your token, it has expired or was revoked: save a new one in `GITHUB_TOKEN_FILE`. Otherwise GitHub still gets an earlier token: run `02_dev.sh restart` or `04_deploy.sh`. |
| Long answers stop after about 5 minutes | Box's egress proxy gives each upstream request an absolute 300-second deadline, which the profile can't change. Keep model turns shorter. |
| `HTTP 502 (Box's egress proxy couldn't complete the request)`, or a check's outcome `failed in Box` | Box permitted the request but couldn't complete it, for example when the host didn't answer, and answered with `x-strands-box-egress: failed`. It's no refusal: retry. |

### Part 2: the Shell, the outbox and history

| Symptom | Cause and fix |
| --- | --- |
| The `shell` tool says `exit 126` or `exit 1`, with `Refused by Box policy: ...` | Box refused the command, program or file operation that the line names, by the rule it names ([the rules](how-box-decides.md#part-2-policydw-rule-by-rule)). |
| The `shell` tool says `exit 125` or `bash is not Box's Shell alias` | The agent isn't running in a Box. Run it through `agentcore dev` or on AgentCore Runtime. |
| The `shell` tool says `Refused by the tool before Box` | Its pre-filter refused the command: one outside its list, more than one line, command substitution or a background job, hidden characters, or text over its limit. |
| `error[H0106]: MCP server "outbox" may not start`, or the agent answers without `send_email` | A `shell:spawn` forbid wins over Box's `mcp_outbox_spawn`. `shell_spawn_only_outbox` admits only program `outbox` at `/opt/outbox/bin/outbox`, started in `/opt/outbox/data`, the `[mcp.outbox]` workspace: change its exception with them, and give a forbid of your own the same exception. The agent then runs without the outbox's tools; probe T0 reports it. |
| `the MCP tool catalog is not accepted` | A `tools/call` before the first `tools/list` in this Box. List the tools first. |
| The outbox server doesn't start after a base-image change | `[mcp.outbox.filesystem] read_file` names `/usr/local/bin/python3.12`: change it to the image's Python. |
| `send_email` or GitHub is refused after a read of `data/customers.csv` | The history rules at work. Under dev, run `02_dev.sh restart`, because every session shares the dev run's Box. On AgentCore Runtime, use a new session after a person has reviewed the work. |
| On AgentCore Runtime, `AgentCore Memory: Box refused the session manager's create_message (rule no_memory_after_customer_data), so it's skipped` | The Memory rule at work after a read of the customer data: `main.py` logs each Memory write that Box refused, and skips it. The turn goes on. Before it, the AgentCore SDK logs `Failed to create event` and `Failed to create message in AgentCore Memory` as errors, and `Memory retrieval failed (403)` as a warning: expected. |
| Customer data in the runtime's log group | In a `runtime-logs-<session ID>` stream, it's the agent's stdout: Strands' default callback handler prints each answer there. With Part 2, `main.py` passes `callback_handler=None` to the agent, so it prints nothing; an agent of your own needs the same. Once a person has reviewed the stream, delete it: `aws logs delete-log-stream --log-group-name <group> --log-stream-name runtime-logs-<session ID>`. In `spans` or `otel-rt-logs`, check Part 2's three `[agent.env]` keys in the Runtime profile (`tools cloud`'s R0). |
| `06_add_tools.sh` stops: the model in `app/agent/model/load.py` isn't the runtime's `modelId` | Change both together, then run it again. |
| `06_add_tools.sh` stops: the `modelId` needs percent-encoding | Use a model ID of letters, digits, `.`, `_` and `-`, or write the rule's two paths by hand and check them with a probe. |
| `06_add_tools.sh` says the Dockerfile has no place for the tools block | The Dockerfile has no single `USER bedrock_agentcore` line, or no copy of `.box-dist`. Add `overrides/app/agent/Dockerfile.tools.snippet` by hand, before the line that switches to the container user. |
| Every refused tool call prints a Python traceback in the dev log | Strands logs each failed MCP call with `logger.exception`. Expected. |

## What clean-up leaves

| What stays | How to delete it |
| --- | --- |
| The log groups of the runtime, the image build and the Lambda functions, and at private-vpc of the DNS query logs and VPC flow logs. The runtime's group holds the conversation. The script sets `LOG_RETENTION_DAYS` (30 days by default) where a group had none | `aws logs delete-log-group --log-group-name <name>` for each name that `99_cleanup.sh` prints |
| CDK asset versions under `strands-box/` in the bootstrap bucket, which other Box projects may share | `scripts/99_cleanup.sh --delete-cdk-assets`, if no other Box project deploys in the account |
| At private-vpc: the VPC, subnets, route table and security groups | `scripts/99_cleanup.sh --delete-vpc`, once AgentCore releases the network interfaces (up to 8 hours) |
| The ECR repository's AWS KMS key | Nothing: it's deleted after 30 days |
| Transaction Search, the `CDKToolkit` stack and, at private-vpc, Route 53 Resolver's service-linked role | Leave them, unless nothing else in the account uses them |
| The `box` folder that `00_setup.sh` installed, by default `~/.local/share/box/0.3.3` | Delete it if nothing else uses it |
| Dev images, `.work/` and the token | Remove the images that `<tool> images --filter 'reference=agentcore-dev/*'` lists; delete `.work/` and the token file, and revoke the token. If dev didn't stop cleanly, delete the `agentcore-dev-*` items in `$TMPDIR`: they hold credentials |

The gateway's application logs go with the stack. Part 2 creates nothing in AWS beyond the deploys,
and `99_cleanup.sh` deletes the log group of `05_own_telemetry.sh` when that script created it.

## Other limits

- Part 2: history lasts one Box and looks back at most 24 hours; a Shell command stops after 120
  seconds; Box's records redact command arguments; Box doesn't decide the file I/O of the agent's own
  process or of the outbox server; and Box 0.3.3 has no network rule per process, so the outbox
  server has the agent's network reach.
- Box 0.3.3 closes `send_email` after a read only when the outbox server had started before it, and
  its Shell leaves globs unexpanded ([known limits](how-box-decides.md#known-limits)).
- Seen in an earlier test of this sample, and not checked again with the AgentCore CLI 1.6.0: a
  literal `+` in a query string that Box sends to the Box gateway failed the gateway's signature
  check, and `%20` worked, so `github_get` spells spaces as `%20`; and Box's record of a move named
  only its destination.
- The CLI's Box template builds linux/arm64 images only, so `agentcore dev` needs an arm64 machine.
- Under `agentcore dev`, the CLI runs the container with `--cap-add SYS_ADMIN` and unconfined seccomp,
  AppArmor and system paths, so that Box can build its containment inside it: fine for a development
  machine, not for production. The container's environment holds your `AWS_*` variables and the
  profile's `env://` keys, such as the GitHub token, which dev also writes to `$TMPDIR/agentcore-dev-*`
  files (mode 600) until it stops cleanly.
