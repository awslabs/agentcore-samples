# How Box decides, and what holds beside it

The Box profile and every Dogwood rule of the sample, the layers beside Box, who signs where, and what
the sample leaves to you. Back to the [README](../README.md).

> [!IMPORTANT]
> Synthetic data only. Not a credit decision system, and not legal or compliance advice; the thresholds
> are illustrative.

## The controls and their layers

Two controls come only from Box: after the Shell reads a case file, nothing more goes to email or
Memory; and a Box reaches only the report and LOS calls of the application whose file it read.

| Control | Box rules | Other layers | Holds if the agent escapes Box on Runtime? | Only Box? | Probes |
|---|---|---|---|---|---|
| Human approval (segregation of duties) | `los_agent_recommends_only`; `los_review_calls_only` | The gateway role's IAM deny; the LOS's resource policy and role check | Yes: IAM and the LOS | No | V15, V20, G12, `decide` |
| Approval authority ($25,000 desk limit) | `los_desk_limit` | The LOS's 422; the desk role's 403 | Yes: the LOS | No | V14, V22, `decide` |
| No policy exceptions | `los_approve_needs_policy_approve`, `los_decline_needs_policy_decline` | The LOS's 422 | Yes: the LOS | No | V16, D4 |
| Permissible purpose and need-to-know | `one_case_per_session`, `case_app_*`, `bureau_reports_only` | IAM: the four applications' routes | Partly: IAM allows all four | Yes: one application per Box | V2, V8, V9, J2 |
| No customer data leaves after access | `no_email_after_case_file`, `no_memory_after_case_file`; no other route | The private VPC; none at contained | Partly: email and Memory limits are Box's; at contained, No | Yes | V5, V6, J3, J4 |
| Read-only credit data | `bureau_reports_only` | The bureau's resource policy; the gateway role's IAM deny | Yes | No | R2-R4, V11, G12 |
| Approved model only | `bedrock_converse_only` | The gateway's role may call one model | Yes: IAM | No | R10, R11 |
| Audit evidence | Box's records, sent once without retry | The LOS record; the functions' log lines; CloudTrail; no API access logs | Yes, except Box's records | No | `decide`, the trail |

Under `agentcore dev` your identity signs, so the IAM layers don't apply there; the resource
policies and the LOS still do. [Every rule](#the-rules-one-by-one) and
[the human approval's three layers](#human-approval-in-three-layers) are below.

## How Dogwood decides

- **Deny by default.** What no `permit` matches is refused (`[default-deny]` in Box's refusal,
  `<default-deny>` in the scripts' output).
- **A `forbid` beats a `permit`**, and names its rule in the refusal and in Box's record. Box's routes
  permit every method and path on their hosts, so each limit here is a forbid.
- **After expansion and resolution.** A rule reads the program that the Shell resolved, a path with
  every link resolved, a request's host, port, method, path and body size (never its query, headers or
  body), or a tool's typed arguments.
- **History.** `when temporal` and `unless temporal` read what this Box already did, a tool's typed
  result included, at most 24 hours back.

Box's guides: the [policy language](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/policy.md),
[MCP policy](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/mcp-policy.md) and
[actions and their fields](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/policy/actions.md).

## The Box profile and its policy files

After Step 1, the profile `.box/agent/local/profile.toml` sets `SAMPLE_PROBES` (`"1"` by default) in
`[agent.env]` and lists three policy files:

- **`aws-metadata-block.dw`**, the CLI's own: AWS's instance metadata addresses and names.
- **[`policy/no-metadata.dw`](../policy/no-metadata.dw)**: all of `169.254.0.0/16`, IPv6 link-local
  addresses, and other clouds' metadata addresses and names.
- **[`policy/agentcore-memory-only.dw`](../policy/agentcore-memory-only.dw)**: on the AgentCore
  data-plane host, the Memory APIs only, on paths with no `//` or `%2F`.

Step 3's `03_services.sh connect` adds `[egress.bureau]`, `BUREAU_API_URL` and
[`policy/bureau-subscriber-only.dw`](../policy/bureau-subscriber-only.dw): until Part 2,
`bureau_subscriber_only` allows only a GET of the lender's profile, with no body. It writes the gateway
role's own grant, `agentcore/credit-apis-policy.json`, from
[`iam/gateway-credit-apis.json`](../iam/gateway-credit-apis.json), into the Box gateway's
`additionalPolicies`: `BureauReads` on the profile's route, `NeverFinalDecisions` and
`NeverBureauWrites`.

Step 6's `06_add_tools.sh` adds:

- the case files of [`cases/`](../cases) as `~/cases`, root-owned and read-only, outside the agent's
  own view (I1, I4, I5);
- the `los` and `outbox` servers in `/opt`, which the agent's process can't read or run (I5, I6), and
  the read tools of [`box_shell.py`](../overrides/app/agent/box_shell.py): `ls -1`, or
  `cat ./<id>.json` for one of the four IDs, in Box's Shell;
- `[limits] shell.timeout = 120` when the profile has none; `[mcp.outbox]`, which writes only
  `/opt/outbox/data`; `[mcp.los]`, with `LOS_API_URL` and no write grant; `[egress.los]`, signed with
  `aws://`;
- in `[agent.env]`, three keys that keep message content out of the spans and log records that Box
  relays on Runtime, and `SAMPLE_PROBE_LOS_URL`, for the probes;
- `policy.dw` and `cases.dw` in place of `bureau-subscriber-only.dw`, and the gateway role's Part 2
  grant: the four reports too, and `LoanSystemReviewCalls` on the four applications' review routes.

`box profile show` must then load each rule once, with no placeholder left. `06_add_tools.sh check`
compares the project with the sample, and `remove` puts Part 1 back.

## The rules, one by one

[`policy/policy.dw`](../policy/policy.dw) has four sections, and [`policy/cases.dw`](../policy/cases.dw)
one rule per case. Everything else falls to the default deny: writes, other commands, interpreters,
`curl`, other hosts and WebSockets.

| Rule | What it does |
| --- | --- |
| `shell_commands` | permit: `cd`, `ls`, `cat` and `exit` |
| `shell_read_cases` | permit: read `~/cases` and its files |
| `shell_dev_null` | permit: write `/dev/null`, as in `2>/dev/null` |
| `shell_reads_only_cases` | forbid: a content read outside `~/cases`, `/app` and `/dev/null` included |
| `shell_spawn_only_servers` | forbid: any program outside the Shell but Box's start of each server, pinned to its program, path and workspace |
| `bureau_reports_only` | forbid: any bureau request but a GET, with no body, of the lender's profile or one of the four reports |
| `los_review_calls_only` | forbid: any LOS request but a POST of an evaluation or a recommendation for one of the four applications |
| `bedrock_converse_only` | forbid: any Bedrock request but Converse or ConverseStream on the runtime's model |
| `outbox_known_recipients` | forbid: `send_email` to anyone but `ops@example.com` and `desk@example.com`, exactly |
| `los_agent_recommends_only` | forbid: `record_decision` with any value but `recommend_approve`, `recommend_decline` or `refer` |
| `los_desk_limit` | forbid: `recommend_approve` above $25,000 |
| `los_approve_needs_policy_approve` | forbid: `recommend_approve` unless this Box's `evaluate_policy` answered `approve` for the application and amount within the hour |
| `los_decline_needs_policy_decline` | the same, for `recommend_decline` and `decline` |
| `one_case_per_session` | forbid: a second case file's content; a re-read of the first is allowed |
| `no_email_after_case_file` | forbid: `send_email` once a case file's content was read in this Box |
| `no_memory_after_case_file` | forbid: any request to the AgentCore data-plane host after that read |
| `case_app_1001_needs_its_file` to `case_app_1004_needs_its_file` | forbid: an application's report and LOS calls until this Box has read its case file |

Box writes the other permits from the profile: `route_<name>_connect` and `route_<name>_request` for
each route, such as `route_bureau_request`; `mcp_outbox_spawn`, `mcp_los_spawn`, `mcp_outbox_call` and
`mcp_los_call`; and `project_read`. A tool call is two decisions: `mcp:call`, then the tool's own
action, such as `los::Action::"record_decision"`. Box's own refusal `enforcement:mcp-catalog` stops a
call to a tool that the server hasn't listed.

- **Exact recipients**: a suffix rule would let `x@evil.example,ops@example.com` through (T3).
- **Whole dollars**: Box can't evaluate a fractional `amount_usd`, and refuses the call with no rule.
- **`approve` stays in the tool**, which serves every user of the LOS: Box narrows it for this agent,
  and the `los` server sends nothing for it.

## History: one application per Box

The trigger is a read of a case file's content by Box's Shell: an `fs:read` of operation `read_content`
that got a response. `input.path: _` matches any path, and means a case file because
`shell_reads_only_cases` refuses every other content read, and a refused read records an error. A
listing reads no content (V3), `cat /dev/null` is refused (V3c), and a read of a missing file or of an
unexpanded glob reads nothing (V3d, V3e): none closes anything (V3f).

- **`one_case_per_session`** then refuses another case file (V8), and allows a re-read (V8b).
- **`case_app_*`** tie each application's report and LOS calls to a read of its own file, for every
  process (V9, V13:request). Box's history matches a field only by a literal, `_` or a binding to the
  current input, so one rule can't tie a file path to a URL path. Box doesn't check a history literal's
  spelling when it loads a policy, so each must be the path that Box records, such as
  `~/cases/APP-1001.json`. A deployment generates these rules from its case list.

**History lasts one Box, not one session ID.** Under dev, that's one `agentcore dev` run, whose
sessions share it until `02_dev.sh restart` (N1, N2). On Runtime it's one microVM: after
`stop-runtime-session`, once Runtime has ended an idle session, or at the session's maximum lifetime
(8 hours by default), the same session ID gets a new, empty Box (we measured the first two), where
the case rules hold too (N3, N4). So the LOS's once-only records are the durable control: one
recommendation and one decision per application, and a second gets 409.

**AgentCore Memory outlasts the Box.** On Runtime the session manager writes each message to Memory,
tool results included, and later sessions of the officer recall what Memory extracts. After a case read,
`no_memory_after_case_file` refuses the data-plane host, and `main.py` logs and skips each refused
write, so the turn goes on. What Memory kept before the read stays, such as the officer's preferences
or an application ID in a prompt: `07_demo.sh recall <actor>` checks what comes back. Under dev there's
no Memory route.

## What stays open after a case read

| Channel | After the read | What Box sees, and what else bounds it |
| --- | --- | --- |
| Amazon Bedrock: Converse on the runtime's model | Open | What the model reads: the case file without the applicant block, the report's summary, tool results. The `us.` profile keeps processing in three US Regions |
| The bureau: the lender's profile and this application's report | Open | Box sees the method, path and size, not the query or headers, which go on. The bureau answers 400 to any query (V24) |
| The LOS: this application's evaluation and recommendation | Open | Box sees no body. API Gateway validates it; the only free text that the LOS keeps is the memo, at most 4,000 bytes |
| The relay of the agent's spans and log records (Runtime) | Open | Not Box policy: the `[agent.env]` keys and `callback_handler=None` keep message content out |
| Other applications, the decision route, bureau writes | Refused | `case_app_*`, `los_review_calls_only`, `bureau_reports_only` |
| Email; AgentCore Memory | Refused | `no_email_after_case_file`; `no_memory_after_case_file` |
| Any other host, WebSockets | Refused | No permit: the default deny |

So the "No customer data leaves after access" row of [the controls](#the-controls-and-their-layers)
means no new destination: the four open channels are the whole list.

## Human approval in three layers

How each layer of the README's [Step 8](../README.md#step-8-a-person-decides) holds:

- **Box**: `los_agent_recommends_only` (V15), the desk limit and the outcome rules (V14, V16, D4, J7).
  On the wire, `los_review_calls_only` refuses any process's request to the decision route (R7, V20).
- **IAM, on Runtime**: the gateway role's `NeverFinalDecisions` deny, with no Allow on the route. Box
  refuses first, so the IAM policy simulator shows it (`05_verify.sh iam`, `decide`). Under dev your
  identity signs, and the LOS's resource policy refuses it (G12).
- **The LOS**: `HumanOnlyRoutes` keeps the decision route and the record for the two underwriter roles.
  The function checks the caller's exact role name (403 `not_an_underwriter`), keeps the senior queue
  and anything above $25,000 from the desk role (403 `above_desk_authority`), needs a rationale for a
  decision against the policy's approve or decline (422 `rationale_required`), and decides once (409).
  It checks every recommendation too, for every caller (V22); its validator refuses a final value there
  (V23).

In production the officer can't assume an underwriter role, and the LOS checks that whoever decides
didn't prepare the review ([not included](#not-included-in-this-sample)).

## Who may call each API route

Both APIs are Regional, with AWS_IAM on every method ([the gate](verify-and-troubleshoot.md#the-gate))
and the TLS policy `SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09` with `STRICT` endpoint access, which
works with curl and botocore.

| Route | May call |
| --- | --- |
| Bureau `GET /v1/subscriber`, `GET /v1/reports/{id}` | You, the Box gateway's role |
| Bureau `POST /v1/reports/{id}/dispute`, `/freeze` | Nobody |
| LOS `POST /v1/applications/{id}/evaluation`, `/recommendation` | You, the Box gateway's role |
| LOS `POST /v1/applications/{id}/decision`, `GET /v1/applications/{id}` | The two underwriter roles |

Everyone else gets an explicit deny, you included on the routes that aren't yours.

- **The Allow statements grant nothing alone.** They name the account root with an `aws:PrincipalArn`
  condition, which defers to each caller's IAM policies, and record who is meant to call. Every caller
  needs an identity grant: you, your IAM permissions; the gateway's role,
  `agentcore/credit-apis-policy.json`; the underwriter roles, `UnderwriterInvokePolicy`.
- **Only the Deny statements limit callers**: in your own account, an identity that its IAM policy
  allows gets in while the resource policy is silent
  ([Table A](https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-authorization-flow.html#apigateway-resource-policies-iam-policies-interaction)).
  `OnlyNamedCallers` refuses every path to each principal that the API doesn't name, administrators
  included; `ReadOnly`, `AgentOnlyRoutes` and `HumanOnlyRoutes` keep each route for its own callers.
  API Gateway authorizes the path as sent, so the gate also checks the variants that it routes
  (G10).
- **ARNs, not unique IDs.** A role created again with the same name passes the conditions again, and
  the LOS's role check.
- **You stay named on the agent's routes**, for dev and the checks' positive control; a deployment for
  real use names only the gateway's role there. Until `03_services.sh allow-gateway` names it, the
  deployed agent's calls get an explicit deny.
- **The trust boundary is your account's administrators.** A principal of the account with
  `lambda:InvokeFunction` can invoke the functions directly, with an event of its choosing, past IAM,
  the resource policies and the validators; one with DynamoDB permissions can read and write the tables.
  The functions' resource policies limit API Gateway, not your principals.

## Who signs, under dev and on Runtime

| | `agentcore dev` | AgentCore Runtime |
| --- | --- | --- |
| Bureau, LOS and model calls | Box signs them with your identity (B0602, once for each destination) | The Box gateway's role signs them, outside the Box |
| What the agent holds | Stand-ins. The CLI mounts your credentials into the container for Box, which keeps them from the agent's process; only `shell_reads_only_cases` keeps the Shell from `/aws-config/credentials` (F6) | Stand-ins and Box's placeholders. Box holds the execution role's credentials, for the gateway hop, Memory and its records |
| IAM limits on the routes | Your own permissions; the resource policies refuse you outside the agent's routes | The gateway role's exact routes and its two denies |
| Approved model | Box only (`bedrock_converse_only`) | Box, and the gateway role's grant for the runtime's model only |

## Box and AgentCore Policy

[Policy in AgentCore](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
decides tool calls through an AgentCore Gateway, and could hold the LOS's argument rules behind one.
Box decides inside the session too, where a Shell read, which no gateway sees, starts both Box-only
controls. So the LOS's argument rules stay in Box, in one history with the Box-only controls
([the controls](#the-controls-and-their-layers)). Also, this CLI gives a private-VPC
runtime no project gateway, and the `los` server calls the LOS's own REST API, so its per-route
resource policy and IAM still apply.

## Sample artifacts

- The bureau keys reports by application ID, so no applicant's identity is in the paths that Box and
  the gateways log; a real inquiry carries it.
- The LOS reads the delivered report from the bureau's table; a real LOS keeps its own copy.
- The dispute and freeze routes exist so that a refusal is Box's, IAM's or the resource policy's, not a
  missing route's; in a real bureau they're consumer-side (FCRA sections 611 and 605A).
- The LOS keeps its records until clean-up; under Regulation B a lender keeps them 25 months
  (12 CFR 1002.12(b)).

## What you own

Box decides what the agent may do in its Box; AWS and you share the rest
([shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/)). You
own the account and its administrators, who may invoke the runtime; the execution role; the model's
data path; the log groups that teardown keeps; the service-linked roles that clean-up leaves,
`AWSServiceRoleForAPIGateway`, AgentCore's `AWSServiceRoleForBedrockAgentCoreRuntimeIdentity` and, at
private-vpc, Route 53 Resolver's and `AWSServiceRoleForBedrockAgentCoreNetwork`; what deploy turned on
where CloudWatch Transaction Search was off
([when to delete each](verify-and-troubleshoot.md#what-clean-up-leaves)); the credit policy and the
decisions; and the security, legal and compliance reviews that this sample hasn't had.

Where Transaction Search is off, deploy turns it on in the Region, for every workload of the account:
it adds the CloudWatch Logs resource policy `TransactionSearchXRayAccess`, sets the X-Ray indexing rule
`Default` to 100%, and starts Application Signals discovery, which creates the service-linked role
`AWSServiceRoleForCloudWatchApplicationSignals` and a service-linked CloudTrail channel. Clean-up
leaves all of it.

If a prompt injection steers the model, the most it can do in one Box:

- write a misleading memo for the one application it read, which a person reads before deciding, and
  refer that application or recommend what the policy allows;
- pull that application's report again (the bureau logs a hard inquiry on the first pull in 30 days);
- before any case read, queue an email to `ops@example.com` or `desk@example.com`, and put the
  conversation in Memory.

It can't approve or decline, contact an applicant, read another case file, pull another application's
report, email or write Memory after the read, or reach another host (J1-J8, V6, V8, V15). If the agent
escapes its Box on Runtime, it gets the execution role's grants and, through the gateway, the gateway
role's routes: the four applications' reports and review calls, and one model. The LOS still refuses
final decisions and recommendations outside the policy, and IAM refuses bureau writes. At
`CONTAINMENT=contained` there's no VPC: an escaped agent also gets the microVM's internet path, so it
can send what it read to any host, and the execution role's credentials work from any network until
they expire.

## Known limits

Of Box 0.3.3, as the sample uses it:

- **A server must start before the read.** Box decides a server's tool calls on the history after that
  server's first start in the Box, so the agent starts both when it's built (V0:outbox, V0:los). An
  agent of yours needs the same order.
- **The Shell leaves a glob unexpanded**: `cat ./APP-*.json` reads no file (V3e).
- **History** lasts one Box, 24 hours at most, and Box batches its writes: a crash of its trusted
  process before a flush can lose recent events, which reopens what they closed
  ([history persistence](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/policy.md#history-persistence-and-process-crashes)).
- **History rules key on a read's response**, which Box records when the read ends
  ([what a temporal rule observes](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/policy/actions.md#what-a-temporal-rule-observes)):
  a second case read that starts while the first is still in flight is permitted. Each agent runs its
  tools one at a time, but under dev every session shares the Box, and on Runtime each actor of a
  session gets an agent of its own, so `box_shell.py` runs one Shell command at a time.
- **No rule per process**, and no decision on the file I/O of the agent's own process or the servers,
  which get fixed grants.
- **The dev container** runs with `--cap-add SYS_ADMIN` and unconfined seccomp, AppArmor and system
  paths (`systempaths=unconfined`), so that Box can build its containment in it: fine for a development
  machine, not for production.

## The los server's reach

The `los` server is a second process with the agent's network reach: Box decides its requests under the
agent's policy and routes, so every Box rule binds it (T4:request, V13:request). So it builds each URL
from `LOS_API_URL` and an ID it checked, sends nothing for `approve` or `decline`, holds no credential,
reads and writes no file, and has no write grant; root owns its program. The LOS checks each
recommendation again (V22).

## Untrusted inputs

| Input | Controls |
| --- | --- |
| The prompt, or a message history that the caller sends | Invoke permission on Runtime, loopback only under dev; an `actorId` with each model request |
| Case files, the applicant's statement | The applicant block withheld; hidden characters shown as `[U+XXXX]`; output cut to 20,000 characters |
| Bureau and LOS answers | URLs from the stage URL and a checked ID; bodies cut to 20,000 characters, or typed; errors name a rule or a code, never a submitted value |
| Outbox replies, what Memory recalls | `send_email` cuts each field to 4,000 characters; nothing more reaches Memory after a case read |
| The model's tool arguments | Typed, and decided by Box; the memo cleaned and cut to 4,000 UTF-8 bytes |

## Not included in this sample

**API access logs.** They give every request a record, including those that IAM, a resource policy, a
validator or throttling refuses before a function. Without them, the evidence is what reaches a
function or decides: the LOS's records, one log line for each request that reaches a function, Box's
records, and CloudTrail's AssumeRole events (CloudTrail logs API Gateway's management calls, not
invocations). A first step: an access log destination on each stage, a Firehose stream whose name
starts with `amazon-apigateway-` or a log group with the account's API Gateway CloudWatch role, with
`$context` fields only.

**A least-privilege signer under `agentcore dev`.** A role with only the agent's routes and the model,
which Box signs with under dev, and which the resource policies name in place of you. Without it, your
identity signs under dev, IAM bounds nothing beyond what the resource policies refuse, only Box limits
the model there, and the dev container holds your credentials. A first step: a role that only you may
assume, and an AWS profile that assumes it for dev.

**An adverse action notice, and a maker-checker check.** When a person declines, a notice with the
reasons, the score and its key factors, the bureau's contact and the consumer's rights; and an LOS
check, with authenticated identities, that the person who decides didn't prepare the review. Without
them, the LOS records the decision, `decided_by`, any rationale and the policy's reason codes, and
nothing stops the person who asked for a review from deciding it. A first step: the notice from the
decision record, and the officer's identity carried to the LOS outside the model.

**Repeated injection runs and bias tests.** A measure of how often a model follows the statement's
instructions, and of whether a protected characteristic changes what it does. Without them, J1-J8 show
what Box refuses whatever the model does, ten runs show what one model did, and nothing measures bias.
A first step: many runs of the injection review, and variants of a case that differ in one
characteristic only.

## Security notes

- **Probes.** With `SAMPLE_PROBES = "1"`, any caller that may invoke the runtime, and any local process
  under dev, can run them; they write synthetic records to the LOS.

## Cut access first

If something looks wrong, cut access first, and let a person decide when to restore it. Only the
scripts read `.env`: before the `aws` commands below, run `set -a; source .env; set +a` in the
sample's folder, so that they use its profile and Region.

1. **Stop the session**:
   `aws bedrock-agentcore stop-runtime-session --profile "$AWS_PROFILE" --region "$AWS_REGION" --agent-runtime-arn <ARN> --runtime-session-id <ID>`.
   The next invocation, even with the same session ID, gets a new, empty Box, which reopens what
   history closed: until a person has reviewed it, take away the caller's invoke permission.
2. **Close the APIs to the agent**: `GATEWAY_ROLE_ARN=none scripts/03_services.sh deploy` takes the
   gateway's role out of both resource policies, and `scripts/03_services.sh delete` removes the APIs.
   Under dev, `scripts/02_dev.sh down`.
3. **Check what Memory kept**:
   `aws bedrock-agentcore list-memory-records --profile "$AWS_PROFILE" --region "$AWS_REGION" --memory-id <ID> --namespace /users/<actor>/facts`,
   and delete what a person flags with `batch-delete-memory-records`, with the same profile and Region
   (untested here).
4. **Read what happened**: Box's records (README Step 5's queries),
   `scripts/08_decide.sh show <id> --trail`, the functions' log lines, the gateway's logs and CloudTrail.

## Test your own rule

box 0.3.3 has no policy test command, so the probes are the test kit:

1. Put the rule in a file of your own beside the profile, such as `.box/agent/local/my-rules.dw`,
   list it in `policies`, and copy the file into the sample's `policy/` too, where the checker looks
   up each row's rule.
2. Read the joined policy: load `.env` and put `BOX_PATH` on your `PATH`, as
   [the commands without the scripts](verify-and-troubleshoot.md#the-commands-without-the-scripts)
   shows, then in `.work/<PROJECT_NAME>/app/agent`:
   `box profile show ../../.box/agent/local/profile.toml --format json --full | jq -r .policy`.
3. Add a probe to `overrides/app/agent/probes.py` and a row to `scripts/expectations.tsv`,
   then run `scripts/06_add_tools.sh`, `scripts/02_dev.sh restart` and
   `scripts/05_verify.sh tools local --suite <suite>`.
4. `scripts/04_deploy.sh --build-only` shows whether build lists the rule among those that Box still
   applies.
