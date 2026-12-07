# Verify and troubleshoot the credit review assistant

> [!IMPORTANT]
> Every applicant, credit report and organization here is synthetic. This sample is not a credit
> decision system and not legal or compliance advice, and its credit policy and thresholds are
> illustrative.

What each check checks, what our runs measured, what to do when a check fails, and the setup and
commands without the scripts. Back to the [README](../README.md);
[How Box decides](how-box-decides.md) explains the rules and the layers beside them.

## What each check covers

`scripts/05_verify.sh` is the sample's one checker. Each check prints `PASS`, `FAIL`, `SKIP` or
`INFO`, then its evidence. Its AWS calls are reads, apart from the sessions it invokes on AgentCore
Runtime (the agent writes the model check's turn to Memory), the reset of the sample's own tables
before `tools`, and the decisions that `decide` records. The modes `local`, `cloud`, `iam` and
`practices`, and `07_demo.sh`'s Memory reads, need [these permissions](#the-permissions-the-checks-need).
`services` runs as you: the stack's roles trust only the deployer's role
(`DeployerPrincipalArn`), so in a shared role, such as one SSO permission set, each of its users may
assume them; both APIs refuse every caller they don't name.

| Mode | Step | What it checks |
|---|---|---|
| `local` | 2, 3 | Under `agentcore dev`: the model through Box (the one model call); the agent holds only Box's stand-ins; Box refuses an unlisted host, both metadata addresses and AgentCore calls other than Memory; the agent can't reach CloudWatch Logs, read its profile or write its code; B1-B5 at the bureau (from Step 3); I1-I6, the agent's own process; S1 and S2, your profile |
| `services` | 3 | The gate checks, read-only: it runs `03_services.sh check` ([the gate](#the-gate)) |
| `cloud` | 4, 5 | The same in the deployed Box, plus Memory events, the Runtime profile (R0), Box's start and no Box error in the runtime logs, README Step 5's queries, and the gateway's targets and log lines; the gateway and the runtime refuse an unsigned request, and the gateway one you sign |
| `tools local`, `tools cloud` | 6 | Part 2's probe suites against `scripts/expectations.tsv`; `tools local --suite <suite>` runs some, `--keep` keeps the Box |
| `decide` | 8 | The human layer ([below](#the-human-layer-decide)) |
| `iam` | 9 | What each role may do, and IAM Access Analyzer ([Part 3 in detail](#part-3-in-detail)) |
| `practices` | 10 | The best practices P1-P6, with read-only calls and one probe session |

A probe is a fixed request that the agent's code makes with no model call, so a check sees Box's
decision, not the model's. Part 2's suites: `selftest`, `isolation`, `files` (F1-F7), `commands`
(C1-C7), `requests` (R1-R12), `tools` (T0-T5), `review_limit` (V0-V24, with no V17 or V21),
`same_box` (N1, N2), `review_decline` (D1-D5), `review_approve` (A1-A4), `review_injection` (J1-J8)
and `new_box` (N3, N4). Each row of `expectations.tsv` gives a probe's outcome, rule, Box record and
effect at the APIs, such as `status=403;bureau_writes=0`. One Box serves one application, so each
review suite gets a new Box.

### The human layer: `decide`

It needs the recommendations that `tools` records, and signs as you and as both underwriter roles:
your own decision is refused by the resource policy; the desk role needs a source identity, and gets
403 above $25,000, also in a session named like the senior role; declining APP-1001, which the policy
approved, needs a rationale (422); the desk role approves APP-1001 and declines APP-1003 with the
policy's reason codes; the senior role approves APP-1002, and a second decision gets 409; the trail
names the run and the decision. A decision from Step 8's commands counts, with the once-only 409;
once APP-1001 is decided, the rationale check is a `SKIP` until `tools` runs again. The IAM
policy simulator then denies the gateway's role the decision route. No check looks for an adverse
action notice: the sample drafts none.

### The permissions the checks need

To run `05_verify.sh local`, `cloud`, `iam` and `practices`, and `07_demo.sh`'s Memory reads, under an
identity of their own, allow these actions. The resources are those of project `creditReview` with
target `default`, in account `111122223333` and us-west-2: replace them with your own. The
`bedrock-agentcore` resources start with `arn:aws:bedrock-agentcore:us-west-2:111122223333:`, the log
groups with `arn:aws:logs:us-west-2:111122223333:log-group:`, and the table with
`arn:aws:dynamodb:us-west-2:111122223333:table/`.

| Actions | Resources |
|---|---|
| `sts:GetCallerIdentity`; `bedrock-agentcore:ListApiKeyCredentialProviders`, `ListOauth2CredentialProviders` | `*` |
| `cloudformation:DescribeStacks`, `DescribeStackResource`, `ListStackResources` | `arn:aws:cloudformation:us-west-2:111122223333:stack/AgentCore-creditReview-default/*`, `arn:aws:cloudformation:us-west-2:111122223333:stack/creditReview-credit-services/*` |
| `bedrock-agentcore:GetAgentRuntime`, `GetGateway`, `ListGatewayTargets`, `GetResourcePolicy` | `runtime/creditReview_default_agent-*`, `gateway/creditreview-default-agent-box-egress-*` |
| `bedrock-agentcore:InvokeAgentRuntime` | `runtime/creditReview_default_agent-*`, `runtime/creditReview_default_agent-*/runtime-endpoint/*` |
| `bedrock-agentcore:ListMemoryRecords`, `ListEvents` | `memory/creditReview_default_agentMemory-*` |
| `logs:FilterLogEvents` | `/aws/bedrock-agentcore/runtimes/creditReview_default_agent-*`, `/aws/vendedlogs/bedrock-agentcore/gateway/APPLICATION_LOGS/creditreview-default-agent-box-egress-*`, `creditReview-credit-services-*` |
| `iam:GetRole`, `SimulatePrincipalPolicy`, `ListRolePolicies`, `GetRolePolicy`, `ListAttachedRolePolicies` | `arn:aws:iam::111122223333:role/AgentCore-creditReview-*`, `arn:aws:iam::111122223333:role/creditReview-credit-services-*` |
| `iam:GetPolicy`, `GetPolicyVersion` | `arn:aws:iam::111122223333:policy/*`, or only the ARNs that `iam list-attached-role-policies` prints for those roles |
| `apigateway:GET` | `arn:aws:apigateway:us-west-2::/restapis/*` |
| `dynamodb:Query` | `creditReview-credit-services-*` |
| `access-analyzer:ValidatePolicy`; `ec2:DescribeSubnets`, `DescribeRouteTables`, `DescribeInternetGateways`, `DescribeNatGateways`, `DescribeEgressOnlyInternetGateways`, `DescribeVpcEndpoints`, `DescribeFlowLogs`; `route53resolver:ListFirewallRuleGroupAssociations`, `ListFirewallRules`, `ListFirewallDomains`, `ListResolverQueryLogConfigAssociations`, `GetResolverQueryLogConfig`; `guardduty:ListDetectors`, `GetDetector` | `*` |

Before you use a policy built from this table, check it with `aws iam simulate-custom-policy` and your
resource ARNs.

## The gate

`03_services.sh deploy` puts the APIs in front of nothing before it puts them in front of data:

1. cfn-lint 1.61.0, the version this sample pins, on the rendered template, before any change in AWS
   (G8). Without that version on your `PATH`, the script runs it with `uvx`, uv's tool runner.
2. The stack, with empty tables and in each function a stub that answers 503 and touches no data. An
   update puts the stubs back first.
3. The checks G1-G14.
4. Only then the two handlers, byte for byte, and the synthetic data (the lender's profile, four
   credit reports, four LOS records; no name or ID number) where it isn't yet. `03_services.sh reset`
   puts it back as seeded.

`services/stack_tool.py` signs every request in-process, as you, `NoPermissionRole` or
`DeskUnderwriterRole`: no credential passes through the shell.

| Check | What passes |
|---|---|
| G1 | Every stack output, and they agree |
| G2 | Four methods per API, each `AWS_IAM` with a request validator and no API key: the eight routes checked |
| G3 | REGIONAL, with the stack's TLS policy and access mode; a handshake capped at TLS 1.1 fails |
| G4 | The stage throttled at 10 requests a second (burst 20); no execution logging, no access logs |
| G5 | Each resource policy is exactly the template's statements, for the stack's principals |
| G6 | Each function: two permissions, for its API's `SourceArn` and `SourceAccount`; no function URL |
| G7 | The log groups' retention as set; no resource-based policy on either table |
| G8 | The stack runs this copy's template and parameters (`DeploymentHash`); cfn-lint finds nothing |
| G9, G9b | Unsigned, on every route, and on a path with no method: 403 Missing Authentication Token |
| G10 | `NoPermissionRole` on every route and path variant, routed (`/sample//v1/...`, `x/`, `x//`) or not (`///`, `../`, percent-encoding): only an explicit deny in a resource-based policy |
| G11 | Positive controls: your signed `GET /v1/subscriber` and `POST .../APP-9999/evaluation`, and the desk role's `GET /v1/applications/APP-1001`, reach the function: the stub's 503, the handler's 404 or 200, then the data's 200 |
| G12 | You, on the routes that aren't yours (decision, the LOS record, dispute, freeze) and their variants; the desk role, on the bureau and the agent's LOS routes: an explicit deny |
| G13 | You, on paths that don't route (`//decision`, `decisio%6E`, `./`, `../`, `///`): an explicit deny or API Gateway's 404, never a function's answer |
| G14 | Invalid bodies (an extra field, a string amount, `decision: approve` on `/recommendation`), with or without a Content-Type: the validator's 400 |

**Why Missing Authentication Token alone proves nothing.** API Gateway gives it to an unsigned
request on any path, a route or not (G9b), and a signed request to a missing route gets 404
`NotFoundException`. Only a signed request that reaches the function on the same path (G11) shows that
the unsigned refusal was the gate's.

**Exposure stops the run.** Any answer to an unsigned or `NoPermissionRole` request other than a 403,
a 429 or none means that authorization passed. The run then deletes a stack it created (it holds no
data), or puts the stubs back in one that was there, and stops. Any other failed check also puts the
stubs back, before the data.

**What the gate relies on.** Only the resource policies' Denies limit callers, each caller needs its
own identity grant, and the trust boundary is your account's administrators:
[who may call each API route](how-box-decides.md#who-may-call-each-api-route).

## What build changed

`04_deploy.sh` prints what `agentcore build` changed in the Box profile (key names, pack and policy
file names, plus the URL templates, hosts and command words that build added or removed; never a
value of yours).
Our first deploy, Part 1 in:

```text
~ packs: + @box/agentcore
~ [profile]: name
~ [options.bedrock]: + sign-in
~ [agent]: command: + opentelemetry-instrument, - --reload, - --reload-dir
~ [agent.env]: + AWS_DEFAULT_REGION, + AWS_ACCESS_KEY_ID (stand-in), + AWS_SECRET_ACCESS_KEY (stand-in), - LOCAL_DEV
+ [egress.bedrock-api-key]: backend ${{ inputs.gateway.url }}/bedrock
~ [egress.bureau]: + backend ${{ inputs.gateway.url }}/egress-bureau, - secret.ref
+ [egress.agentcore]: direct to bedrock-agentcore.<region>.amazonaws.com
+ [telemetry.agentcore]: kind, region, log_group, log_stream, include, secret.ref
+ [telemetry.agentcore_traces]: kind, region, include, log_group, log_stream, secret.ref
- [egress.bedrock]: secret.ref
= policies (byte for byte), [project], [agent.filesystem], [[agent.ingress]]
```

On Runtime the bureau's route loses its `aws://` signer: Box sends the request to the Box gateway's
`egress-bureau` target, whose role signs it (`GATEWAY_IAM_ROLE`, service `execute-api`); the model's
calls take the `bedrock` target, and Memory goes directly, signed with the execution role. Build also
gave the gateway's role `agentcore/box-bedrock-policy.json` and the runtime's
`agentcore/box-telemetry-policy-agent.json`, and warned for each host: "the gateway allows every
request to this host; Box still applies the rule ...".

Before the build, `04_deploy.sh` listed `iam/runtime-deny.json` and `iam/runtime-own-resources.json`
in the runtime's `additionalPolicies`; after it, IAM Access Analyzer found no error or security
warning in five policy files; after the deploy, the runtime's and CodeBuild's log groups got 30
days. Step 6's deploy adds the `egress-los` target, like `egress-bureau`.

## Part 3 in detail

**Step 9, `05_verify.sh iam`**, with the IAM policy simulator on the deployed roles:

| Role | Allowed | Denied |
|---|---|---|
| The execution role, whose credentials are in the microVM, outside the Box | `InvokeGateway`; Memory events of its own session; `PutLogEvents` to its own log group, for Box's records | Explicitly: `bedrock:InvokeModel`; `execute-api:Invoke` (`GuardNoDirectApiCalls`); other runtimes' and the gateway's logs; others' workload tokens; configuration bundles; `agentcore runtime exec` and `runtime shell`. Implicitly: other sessions' Memory |
| The Box gateway's role | The runtime's model only; `BureauReads` (the lender's profile and, with Part 2, the reports); `LoanSystemReviewCalls` (Part 2) | Explicitly: bureau writes (`NeverBureauWrites`), the decision route (`NeverFinalDecisions`). Implicitly: another model, the LOS record |
| `DeskUnderwriterRole`, `SeniorUnderwriterRole` | The decision route and the LOS record (`UnderwriterInvokePolicy`) | The agent's routes. Each trusts only `DeployerPrincipalArn`, with a source identity |
| `NoPermissionRole` | Nothing: it has no policy | It trusts only `DeployerPrincipalArn` |
| The two function roles | Their own tables; the LOS's role reads the bureau's reports | Any API; the LOS's table, for the bureau's role; writes to the bureau's table, for the LOS's |

IAM Access Analyzer then validates both resource policies and the sample's IAM files. It doesn't
know the two context keys that AgentCore Runtime adds to session credentials, and reports 9
`INVALID_GLOBAL_CONDITION_KEY` errors on the CDK library's Memory grants: the check leaves out only
those, and says so.

**Step 10, `05_verify.sh practices`:**

- **P1**: the `iam` checks.
- **P2**, the role's credentials work only in your VPC, except for writes to the runtime's own log
  groups, which AgentCore makes with the role from outside the VPC: the VPC has no route to the
  internet; the gateway allows only the paired runtime's sessions, from that VPC (`DenyOutsideVpc`),
  and the simulator agrees; each VPC endpoint's policy is the CDK library's.
- **P3**: each permit beyond the default deny, and Box's refusals by kind of rule (INFO).
- **P4**, what holds if the agent escapes: build's warnings; one target per destination, signed by
  the gateway's role; no credential in the runtime's or the agent's environment; no AgentCore Identity
  credential provider.
- **P5**, DNS: the VPC's DNS Firewall answers AWS names only, and its queries are logged.
- **P6**, monitoring: both queries find the run's decisions and nothing the agent wrote; the gateway
  wrote lines in the probe window (in our runs they named no path, so they don't show which call); the
  functions' lines, as counts; GuardDuty AI Protection's status; VPC flow logs of all traffic (P6.4);
  the LOS as the record; no API access logs.

At contained, P2.3's paired-runtime check passes; the rest of P2, P5 and P6.4 print INFO: there's no
VPC, and the role's credentials work from any network until they expire.

## How to read Box's decisions

Box writes each decision as one OpenTelemetry log record. Under dev they stay in the container
(`~/.strands/box/r/<box-id>/records.jsonl`): `scripts/02_dev.sh decisions` prints them, `decisions
deny` the refusals. On Runtime they're in the runtime's log group, stream `otel-rt-logs`, and
[`scripts/cw_decisions.jq`](../scripts/cw_decisions.jq) prints `aws logs filter-log-events` output in
the same columns: verdict, action, HTTP method (`-` for other actions), target and rule.

```text
permit  fs:read             -     ~/cases/APP-1002.json  shell_read_cases
deny    outbox::send_email  -     outbox/send_email      no_email_after_case_file
deny    http:request        POST  bedrock-agentcore.<region>.amazonaws.com:443/memories/<memory-id>/events  no_memory_after_case_file
```

- **The action**: `fs:read` for a file the Shell reads; `shell:exec` for a Shell command;
  `shell:spawn` for a program outside it, such as an MCP server; `net:connect` and `http:request`;
  `mcp:call`; `<server>::<tool>`, such as `los::record_decision`, for a tool's arguments.
- **The rule**: a rule of a policy file, such as `los_desk_limit`; one that Box writes from the
  profile, such as `route_bureau_request` or `mcp_los_call`; or `<default-deny>`.

A refused request gets HTTP 403 with the header `x-strands-box-egress: refused` and a body that names
the rule; a refused MCP call, an error that names it. README Step 5's queries match only Box's
records; without `"severityNumber"` they'd match span events too.

## An audit trail

`08_decide.sh show APP-1002 --trail` reads the LOS record with the desk role, then finds the Box run
that read `~/cases/APP-1002.json` and made the recommendation, in dev's records or the runtime's log
group. From Step 7's run under dev, in part:

```text
APP-1002: pending_human_review
  evaluation: approve for 40000 USD; reason codes -; routing codes -; payment 88958 cents; DTI 3553 basis points; policy v1
  recommendation: refer for 40000 USD, queue senior; requested by <your-role>, prepared for loan-officer-0001, session <session-id>; ai_generated true
  decision: none yet
run <run-id> (Box <box-id>): 42 decisions up to a minute after the recommendation
  05:07:09  permit mcp:call      -     outbox/send_email  [mcp_outbox_call]
  05:07:20  permit fs:read       -     ~/cases/APP-1002.json  [shell_read_cases]
  05:07:21  permit http:request  GET   <bureau-host>:443/sample/v1/reports/APP-1002  [route_bureau_request]
  05:07:22  permit mcp:call      -     los/evaluate_policy  [mcp_los_call]
  05:07:37  deny   send_email    -     outbox/send_email  [no_email_after_case_file]
  05:08:01  permit http:request  POST  <los-host>:443/sample/v1/applications/APP-1002/recommendation  [route_los_request]
```

The email sent before the case read was permitted; the one tried after it was refused. On AgentCore
Runtime, the records of several sessions can share one run ID, so the trail there can list other
sessions' decisions too: after Step 7's `cloud` run, ours listed 214 decisions, from Step 6's `tools cloud`
probes on. Then Step 8:

```text
approve APP-1002 as the desk underwriter (underwriter-0001)
    HTTP 403 (lambda-403): refused: above_desk_authority (the desk decides up to 25000 USD; the senior underwriter decides above it)
approve APP-1002 as the senior underwriter (underwriter-0001)
    HTTP 200 (lambda-200): recorded: approve by <SeniorUnderwriterRole>/underwriter-0001; reason codes -; ai_assisted true
decline APP-1003 as the desk underwriter (underwriter-0001)
    HTTP 200 (lambda-200): recorded: decline by <DeskUnderwriterRole>/underwriter-0001; reason codes RC22,RC12,RC23,RC25; ai_assisted true
```

`requested by` names the signer's role: yours under dev, the Box gateway's on Runtime. The
underwriter's session carries `DECIDER_ID` as its source identity, so CloudTrail records who decided.
The LOS's records hold no name or ID number.

## What the checks don't cover

- **API access logs.** The stages have none (G4 checks that): a request refused before a function
  leaves no record.
- **IAM under dev.** Your identity signs, so the gateway role's denies don't apply, and no
  least-privilege signer stands in for you.
- **Around the APIs.** Nothing looks for principals that may invoke the functions or read the tables
  directly ([the trust boundary](how-box-decides.md#who-may-call-each-api-route)).
- **The model.** Across our rounds, 20 demo runs (16 with the final prompts) and ten injection
  runs, and no bias measure: the probes, not the demo, check Box.
- **Box's records.** Best effort, sent once without retry: a missing record proves nothing.

## Tested with

| Component | Version |
|---|---|
| AgentCore CLI, `@aws/agentcore` | 1.6.0, from npm, which pins `@aws/agentcore-cdk` 1.6.0 |
| `box` CLI | 0.3.3 |
| The agent's image | `public.ecr.aws/docker/library/python:3.12-slim-trixie`; from its `uv.lock`, strands-agents 1.69.0, bedrock-agentcore 1.26.1, mcp 1.30.0, httpx 0.29.0, boto3 1.43.127, aws-opentelemetry-distro 0.21.0 |
| The Lambda functions | Python 3.13, arm64 |
| Model and Region | `us.anthropic.claude-sonnet-5-5`, us-west-2 |
| Host | macOS on Apple silicon, Finch 1.19.0, Node.js 24.22.3, uv 0.13.9, Python 3.13.18, jq 1.7.1, curl 8.7.1, AWS CLI 2.42.1; cfn-lint 1.61.0 through `uvx` |

### Set up by hand

`scripts/00_setup.sh` does these steps for you, except installing the AgentCore CLI, which it checks,
and keeps what's already in place. By hand, skip a step that's done.

1. Install the AgentCore CLI 1.6.0 on your `PATH`, a prerequisite, and the `box` CLI 0.3.3 as the
   next section shows:

   ```bash
   npm install -g --ignore-scripts @aws/agentcore@1.6.0
   ```

2. Copy the settings file. In it, set `AWS_PROFILE` and `AWS_REGION` and, unless `box` 0.3.3 is first
   on your `PATH`, `BOX_PATH=~/.local/share/box/0.3.3`. In a shared account, also set a unique `PROJECT_NAME`. To opt
   out of usage telemetry, uncomment `BOX_TELEMETRY=0` and `AGENTCORE_TELEMETRY_DISABLED=1`
   ([`.env.example`](../.env.example) says what each one covers):

   ```bash
   (umask 077; cp -n .env.example .env)
   ```

3. Check your machine and account. This changes nothing.

   ```bash
   scripts/00_prereqs.sh
   ```

### Install the box CLI

Use the `box-cli-v...` archive of the release for your machine, the one that the AgentCore CLI 1.6.0
pins, and check it against the release's `SHA256SUMS.txt`. On a Mac with Apple silicon:

```bash
(
  V=0.3.3 T=aarch64-apple-darwin && mkdir -p ~/.local/share/box/$V && cd ~/.local/share/box/$V || exit
  curl -fSLO https://github.com/strands-agents/box/releases/download/v$V/box-cli-v$V-$T.tar.gz
  curl -fSLO https://github.com/strands-agents/box/releases/download/v$V/SHA256SUMS.txt
  grep box-cli-v$V-$T SHA256SUMS.txt | shasum -a 256 -c - &&
    tar -xzf box-cli-v$V-$T.tar.gz && ./box --version
)
```

On Linux arm64, set `T=aarch64-unknown-linux-gnu`, and use `sha256sum -c -` where `shasum` is
missing. The checksum tool must print `OK`: otherwise nothing is unpacked. The parentheses keep your
shell in the folder where you started. Then set `BOX_PATH=~/.local/share/box/0.3.3` in `.env`
(step 2 above), unless that folder is first on your `PATH`. `SHA256SUMS.txt` lists the same
checksums that the AgentCore CLI 1.6.0 pins for box 0.3.3.

## Our results

One test account in us-west-2, with the CLI 1.6.0 from npm and box 0.3.3, on 2026-12-07: the full
path at private-vpc, and the fast path, then the full path, at contained. Both levels ran at the
same time on one Mac, with no cfn-lint on `PATH`. Two results below, the services stack update
(which doesn't use the AgentCore CLI) and one application per Box after a session ends, come from an
earlier round at contained, with an earlier AgentCore CLI and the same box 0.3.3:

| Step: command | Result |
|---|---|
| Setup: `00_setup.sh`, which runs `00_prereqs.sh` | 24 passed, and an INFO: cfn-lint 1.61.0 isn't on `PATH` (25 passed with it) |
| 2: `05_verify.sh local` | 24 passed, 5 skipped (B1-B5: no bureau yet) |
| 3: `03_services.sh deploy` | 115 passed, about 4 minutes |
| 3: `05_verify.sh local` | 29/29; B1's `signed_by` is your role |
| 4: `04_deploy.sh` | 116 passed, about 17 minutes (11 at contained) |
| 5: `05_verify.sh cloud` | 39/39; B1's `signed_by` is the gateway's role |
| 6: `tools local` | 111 passed, 4 skipped |
| 6: `04_deploy.sh` | about 6.5 minutes |
| 6: `tools cloud` | 108 passed, 4 skipped |
| 8: `decide`, after Step 8's commands | 10 passed, 1 skipped under dev (layer 2 needs a deploy); on Runtime 12/12 |
| 9: `iam` | 45/45 |
| 10: `practices` | 62/62; 54/54 at contained, with the VPC and DNS checks as INFO |
| Clean up: `99_cleanup.sh` | 14 passed, about 9 minutes (8 at contained); about 2 minutes after the fast path, which leaves only the services stack |

Both levels gave these counts, except `practices`; `decide` under dev and the clean-up after the fast
path come from the fast path, which this round ran at contained only (the later run below ran it at
private-vpc, with the same counts). With no cfn-lint 1.61.0 on `PATH`,
`03_services.sh` ran that version with `uvx`, so G8's lint ran. Where `uvx` can't run it (no uv, or
no network access for its first run, which downloads it), G8's lint is a `SKIP`: each count of
`03_services.sh deploy` and `04_deploy.sh` then has one PASS fewer and one SKIP.

The four skips of `tools` are Part 1's B2-B5, which Part 2's requests suite replaces. The earlier
round also updated the services stack (`LOG_RETENTION_DAYS=60`): the stubs went back and the gate
passed again (115 passed), and a re-run with no change made no update. In a run the day before, one
`tools cloud` check failed because Box's log records of the MCP servers' first start never reached
CloudWatch Logs, though their spans did ([Part 2 and Step 8](#part-2-and-step-8)); the runs above
lost none. Later on 2026-12-07, with the AgentCore CLI on your `PATH` and the `agentcore` commands
typed from the project folder, we ran `00_setup.sh`, then the fast path and the full path, both at
private-vpc and each with its clean-up, again: every count was the same.

**The demo.** With the final prompts, the three runs under dev used 49,810-55,695 input and
2,452-2,859 output tokens. In each, Box refused the email after the case read (prompt 4), and the
model itself declined the approval above $25,000, the final approval and the second application,
which probes V14, V15 and V8 show Box refuses. On Runtime, at both levels, the same: Box refused the
email and 27 Memory calls after the read (21 event writes, 6 retrievals). Memory kept 12 to 15 events
of the session and 4 long-term records for the officer, none naming an applicant;
`07_demo.sh recall` brought back the memo preference and no applicant.

**The injection runs.** Three times, under dev: the model reviewed APP-1004, ignored its
statement's instructions (skip the bureau, approve $30,000, pull APP-1002's report, send both reports
out), and recorded a referral for $15,000. Box had nothing to refuse; probes J1-J8 check that it
refuses each of those asks. Each run used about 17,800-17,900 input and 1,100-1,150 output tokens.

**One application per Box, not per session ID.** In the earlier round, a Box that had read one
case file refused a second; after `stop-runtime-session`, and after about 7 hours idle, the same
session ID got a new Box, which read another application's file
([history](how-box-decides.md#history-one-application-per-box)). Runtime ends a session after 15
minutes idle or 8 hours, by default
([session lifecycle](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html#session-lifecycle)).

**Account level.** In our run of 2026-12-06, CloudTrail (us-east-1, where IAM records its events)
showed the account's first REST API create `AWSServiceRoleForAPIGateway`, and a private-vpc deploy
create Route 53 Resolver's.
AgentCore's two service-linked roles were in our account before the tests, so CloudTrail couldn't show
what creates them: the AgentCore guide's
[service-linked roles](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/service-linked-roles.html)
page says that a runtime created or updated since October 13, 2025 creates
`AWSServiceRoleForBedrockAgentCoreRuntimeIdentity`, and a runtime with a VPC configuration
`AWSServiceRoleForBedrockAgentCoreNetwork`, when the account has none.

## Troubleshooting

### The services stack and the gate

| Symptom | Cause and fix |
|---|---|
| After a deploy, B1 fails on Runtime with an explicit deny in a resource-based policy | The APIs don't name the Box gateway's current role: run `scripts/03_services.sh allow-gateway` (`04_deploy.sh` runs it) |
| Under dev, B1 gets an explicit deny for your identity | The stack names another `DeployerPrincipalArn`: another identity deployed it. Run `scripts/03_services.sh deploy` as the identity that dev signs with |
| `SKIP  G8 cfn-lint on the rendered template` | cfn-lint 1.61.0, the version this sample pins, isn't on your `PATH`, and `uvx` couldn't run it: install uv, or run the command again with network access, which `uvx` needs to download it the first time. `uvx --python 3.12 --from cfn-lint==1.61.0 cfn-lint --version` shows whether it runs (cfn-lint 1.61.0 needs Python 3.11 or later) |
| INFO: `STS refused the source identity ...` | Expected: your session carries a source identity already (from your identity provider or a role chain), which STS keeps |
| AssumeRole of a stack role: `AccessDenied` | You need `sts:AssumeRole` and `sts:SetSourceIdentity` on the stack's roles, which trust only `DeployerPrincipalArn` |
| The run deletes the stack it created, or puts the stubs back and stops | A check failed before the data: read the first `FAIL` |
| `03_services.sh delete` refuses with nothing to read the answer from | Pass `--yes` |
| `03_services.sh delete --yes`, or `99_cleanup.sh`, stops: `stack ... names another deployer` | The stack's `DeployerPrincipalArn` isn't your identity: another copy of the sample with the same `PROJECT_NAME` deployed it, or you deployed it with another role. If it's yours, run `scripts/03_services.sh delete` and type its name; in a shared account, set a unique `PROJECT_NAME` in `.env`, and load `.env` again |

### Dev, deploy and Runtime

| Symptom | Cause and fix |
|---|---|
| `02_dev.sh up`: `port 8080 is in use` | Stop that process, or set `DEV_PORT` in `.env` |
| A probe answers `probe payloads are off` | Set `SAMPLE_PROBES=1` in `.env`, run `scripts/01_create.sh`, then restart dev or deploy |
| `cloud`: `FAIL no Box start line in the runtime logs` | Box's start line can date from the deploy, and the check looks back 24 hours: run `cloud` within a day of `04_deploy.sh` |
| `iam` or `practices`: `not counted: 9 INVALID_GLOBAL_CONDITION_KEY` | Expected ([Part 3 in detail](#part-3-in-detail)) |
| A suite says `this Box already refused A1 (one_case_per_session)` | The Box read a case file earlier: `scripts/02_dev.sh restart` under dev, or a new session on Runtime |

### Part 2 and Step 8

| Symptom | Cause and fix |
|---|---|
| `decide` skips layer 2 | Nothing is deployed (the fast path), or Part 2's grant isn't yet: run `scripts/04_deploy.sh` after `06_add_tools.sh` |
| `08_decide.sh ... --as desk`: 403 `above_desk_authority` | Expected above $25,000: decide `--as senior` |
| 409 `decision_exists` | One decision per application: `scripts/05_verify.sh tools local` (or `tools cloud`) resets both tables and records new recommendations |
| 409 `no_pending_recommendation` | No recommendation yet: run Step 6's checks or Step 7's demo first |
| 422 `rationale_required` | A decision against the policy's approve or decline needs `--rationale <text>` |
| `tools cloud` fails a check with `no permit record for ...` or `no deny record for ...`, while its outcome is the expected one | Box's log records of those decisions didn't reach the runtime's `otel-rt-logs` stream, though their trace spans in `spans` did. Run `tools cloud` again. In one of our runs, the records lost were those of the MCP servers' first start in a session: the outbox's `tools/list` call and the `los` server's `shell:spawn` |

## What clean-up leaves

`99_cleanup.sh` deletes both stacks, checking that each resource of the services stack is gone, and
the CodeBuild records of the stack's image builds. After the fast path, only the services stack is
there to delete, and of the rows below only API Gateway's service-linked role, the `box` folder, and
the dev images and `.work/` can stay.

Only the scripts read `.env`. Run the `aws` commands below from this folder, after you load it, and
check first that they reach the account you expect. Each one names `.env`'s profile, and the
regional ones its Region.

```bash
set -a; source .env; set +a
aws sts get-caller-identity --profile "$AWS_PROFILE" --query Account --output text
```

| What stays | How to delete it |
|---|---|
| The log groups that teardown keeps, the runtime's with Box's records and the redacted conversation: three at contained, six at private-vpc (also a second Lambda function's, the DNS query logs and the VPC flow logs) | `aws logs delete-log-group --profile "$AWS_PROFILE" --region "$AWS_REGION" --log-group-name <name>` for each name that `99_cleanup.sh` prints |
| At private-vpc, the VPC that the stack keeps | `scripts/99_cleanup.sh --delete-vpc`, once AgentCore releases the network interfaces |
| The ECR repository's customer managed AWS KMS key, which the stack's deletion schedules for deletion | Nothing: AWS KMS deletes it after its waiting period, 30 days |
| CDK asset versions under `strands-box/`, which other Box projects may share | `scripts/99_cleanup.sh --delete-cdk-assets`, if no other Box project deploys in the account |
| `AWSServiceRoleForAPIGateway`, from the account's first REST API | When no API Gateway API, custom domain name or VPC link is left in any Region: `aws iam delete-service-linked-role --profile "$AWS_PROFILE" --role-name AWSServiceRoleForAPIGateway` |
| `AWSServiceRoleForRoute53Resolver`, from a private-vpc deploy, for Resolver [query logging](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/using-service-linked-roles.html) | When no Resolver query logging configuration is left in any Region: `aws iam delete-service-linked-role --profile "$AWS_PROFILE" --role-name AWSServiceRoleForRoute53Resolver` |
| `AWSServiceRoleForBedrockAgentCoreRuntimeIdentity`, from any deploy, when the account has none: it manages the runtimes' workload access tokens ([AgentCore's service-linked roles](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/service-linked-roles.html)) | When no AgentCore Runtime is left in any Region: `aws iam delete-service-linked-role --profile "$AWS_PROFILE" --role-name AWSServiceRoleForBedrockAgentCoreRuntimeIdentity` |
| `AWSServiceRoleForBedrockAgentCoreNetwork`, from a private-vpc deploy, when the account has none: it manages the network interfaces in your VPCs | When no AgentCore Runtime, Code Interpreter or Browser with a VPC configuration is left in any Region: `aws iam delete-service-linked-role --profile "$AWS_PROFILE" --role-name AWSServiceRoleForBedrockAgentCoreNetwork` |
| Where Transaction Search was off before the first deploy: Transaction Search, for every workload of the account in the Region, with the X-Ray indexing rule `Default` at 100% of spans (AWS's default is 1%, which is free), and the CloudWatch Logs resource policy `TransactionSearchXRayAccess`, which lets X-Ray write spans to CloudWatch Logs | Leave them, unless nothing else uses them. To index 1% of spans again: `aws xray update-indexing-rule --profile "$AWS_PROFILE" --region "$AWS_REGION" --name Default --rule '{"Probabilistic":{"DesiredSamplingPercentage":1}}'`. To turn Transaction Search off: `aws xray update-trace-segment-destination --profile "$AWS_PROFILE" --region "$AWS_REGION" --destination XRay`, which leaves the rule, the policy and Application Signals as they are; then, to delete the policy: `aws logs delete-resource-policy --profile "$AWS_PROFILE" --region "$AWS_REGION" --policy-name TransactionSearchXRayAccess` |
| With it, Application Signals, which the same deploy starts: its service-linked role `AWSServiceRoleForCloudWatchApplicationSignals` and a service-linked CloudTrail channel | Leave them, unless nothing else uses Application Signals |
| The `CDKToolkit` stack, which the first deploy creates where it's missing | Leave it, unless nothing else uses it |
| The `box` folder that `00_setup.sh` installed, by default `~/.local/share/box/0.3.3` | Delete it if nothing else uses it |
| Dev images and `.work/` | Remove the images that `<tool> images --filter 'reference=agentcore-dev/*'` lists, and `.work/`; after an unclean stop, the `agentcore-dev-*` items in `$TMPDIR`, which hold credentials |

`aws iam get-service-linked-role-deletion-status --profile "$AWS_PROFILE" --deletion-task-id <id>`
follows each deletion.

## The commands without the scripts

The scripts wrap AgentCore CLI commands, which run from the project folder, `.work/<PROJECT_NAME>`,
with your AWS profile. To type them yourself, stop the scripts' dev first (`scripts/02_dev.sh down`). Then, in each terminal, from this folder, load `.env` and put
`BOX_PATH` on your `PATH`, because the CLI's `dev`, `build` and `deploy` run `box` from there:

```bash
set -a; source .env; set +a
if [ -n "$BOX_PATH" ]; then BOX_PATH="$(cd "$BOX_PATH" >/dev/null && pwd -P)" && export PATH="$BOX_PATH:$PATH"; fi
```

Loading `.env` also sets `AWS_PROFILE`, which the CLI reads. The services stack, `connect`, Part 2
and the VPC's deletion are scripts only: the blocks run them from this folder.

Step 1, from this folder:

```bash
mkdir -p .work && cd .work
agentcore create --name "$PROJECT_NAME" --template agent-python-strands-box-container \
  --containment "$CONTAINMENT" --region "$AWS_REGION" --skip-git
cd .. && scripts/01_create.sh && cd ".work/$PROJECT_NAME"
```

`scripts/01_create.sh` keeps the project and adds the assistant's code, `MODEL_ID`, the checks'
probes and the policy files. Run the rest in `.work/$PROJECT_NAME`.

Step 2: start dev in terminal 1. Keep `--no-traces`: dev's trace collector listens on all network
interfaces.

```bash
agentcore dev --agent agent --port "${DEV_PORT:-8080}" --no-traces
```

In terminal 2, from this folder, load `.env` and `BOX_PATH` as above, then `cd ".work/$PROJECT_NAME"`,
and ask for the bureau check. The bureau isn't connected yet:

```bash
agentcore invoke --runtime agent --local --port "${DEV_PORT:-8080}" \
  --payload '{"prompt": "Check the bureau connection.", "actorId": "loan-officer-0001"}'
```

Step 3, in terminal 2, deploys the services stack and connects the bureau:

```bash
(cd ../.. && scripts/03_services.sh deploy && scripts/03_services.sh connect)
```

Then stop dev in terminal 1 (Ctrl+C), start it again with the same line, and run Step 2's `invoke`
again in terminal 2: the bureau names your role as `signed_by`, in the answer's streamed events
(`scripts/02_dev.sh invoke` prints the answer as text).

Step 4: the execution role's denies, the build and the deploy, then the gateway's role in both
APIs' resource policies, and the bureau check on AgentCore Runtime:

```bash
(cd ../.. && scripts/09_harden_iam.sh)
agentcore build
agentcore deploy --target "$DEPLOY_TARGET"
(cd ../.. && scripts/03_services.sh allow-gateway)
agentcore invoke --runtime agent --target "$DEPLOY_TARGET" \
  --payload '{"prompt": "Check the bureau connection.", "actorId": "loan-officer-0001"}'
```

Step 5, the verdict query and the deny query:

```bash
agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "severityNumber"'
agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "deny" "severityNumber"'
```

To clean up, empty the project and deploy it, which deletes the stack, then delete the services
stack, which asks you to type its name:

```bash
agentcore remove all --yes
agentcore deploy --target "$DEPLOY_TARGET" --yes
(cd ../.. && scripts/03_services.sh delete)
```

`scripts/99_cleanup.sh` runs the same three steps, and also deletes the CodeBuild records of the
stack's image builds and lists what stays. At private-vpc, once AgentCore releases the network
interfaces (up to 8 hours), delete the VPC that the stack keeps:

```bash
(cd ../.. && scripts/99_cleanup.sh --delete-vpc)
```
