# Strands Box on AgentCore Runtime: an agent with layered, policy-governed isolation

## Overview

This sample shows how to control what an agent does with its tools. A
[Strands](https://strandsagents.com) agent with a shell, GitHub and an email tool (a stand-in that
writes a local file) runs in a [Strands Box](https://github.com/strands-agents/box) on Amazon
Bedrock AgentCore Runtime.

Box, an open source sandbox, isolates the agent and checks each request and MCP tool call, and
each command and file operation of its Shell, against Dogwood policies. Once the agent reads
customer data, Box blocks email, GitHub and AgentCore Memory for the session. The agent never
holds the GitHub token.

- **Built with:** Strands Agents, Strands Box 0.3.3 (Dogwood policies, the Strands Shell, the MCP
  broker), the Amazon Bedrock AgentCore SDK, the AgentCore CLI 1.6.0 and the MCP Python SDK.
- **AWS services:** AgentCore Runtime, Gateway, Identity, Memory and Observability; IAM; a private VPC.
- **Model:** Claude Sonnet 5.5 in Amazon Bedrock (`global.anthropic.claude-sonnet-5-5`).
- **Region:** any with AgentCore Runtime platform V2; tested in us-west-2.
- **Complexity:** advanced.

To try it, see [Test this sample](#test-this-sample).

### Architecture

![Strands Box on AgentCore Runtime, in a private VPC](images/architecture.png)

The agent runs in a Box, inside its session's microVM on AgentCore Runtime, here in a private VPC
with no internet route. The numbers follow one request:

1. A client invokes the agent, signed with SigV4. Box relays the request to the agent, which holds
   only placeholder credentials.
2. The agent calls Amazon Bedrock or GitHub as it would anywhere. Box's egress proxy intercepts each
   request, and the Dogwood policy permits or denies it by host, method, path and history.
3. Box signs each permitted request with the execution role and sends it to the Box gateway, an
   AgentCore Gateway with one target per allowed destination.
4. The gateway adds the credential outside the microVM: the GitHub token from AgentCore Identity, or
   its own IAM role for Bedrock.

Memory calls go straight to AgentCore, signed with the execution role, and Box writes each decision
to CloudWatch Logs. In Part 2, the agent's commands go to Box's Shell, the only reader of
`~/project`, a made-up support folder with customer data. Its email goes through Box's MCP broker to
the outbox server, which writes a local file. Once the Shell reads the customer data, Box refuses
email, GitHub and Memory for the session. If the agent escaped its Box, the gateway, the execution
role and the VPC would still limit it.

## Prerequisites

- A development or test AWS account with the AWS CLI v2 and access to Claude Sonnet 5.5 in Amazon
  Bedrock, in a Region with AgentCore Runtime platform V2 and room for one more VPC.
- An Apple silicon Mac with macOS 15 or later, or a Linux arm64 machine with glibc 2.34 or later,
  with Node.js 22 or later, [uv](https://docs.astral.sh/uv/), Python 3.11 or later, jq, curl, lsof
  (and `ss` on Linux), and Docker, Podman or Finch.
- The AgentCore CLI 1.6.0 on your `PATH`: `npm install -g --ignore-scripts @aws/agentcore@1.6.0`. If
  it offers an update, don't take it while you follow this sample.
- The `box` CLI 0.3.3, which [Setup](#setup) installs.
- A GitHub fine-grained personal access token, read-only for public repositories, with a short
  expiration.

## Setup

Run the setup script with your AWS profile and Region. `--no-telemetry` opts out of usage
telemetry: it sets `BOX_TELEMETRY=0` and `AGENTCORE_TELEMETRY_DISABLED=1` in `.env` first
([why both](docs/how-box-decides.md#design-choices)).

```bash
scripts/00_setup.sh --profile <your-profile> --region us-west-2
```

It checks the AgentCore CLI 1.6.0 on your `PATH`, and installs the `box` CLI 0.3.3 in a folder of its
own, checked against the checksums that the AgentCore CLI pins. It writes `.env` from `.env.example`, and saves your GitHub
token, which it asks for without echoing it, in a file only you can read. Then it runs
`scripts/00_prereqs.sh`, which checks your machine and account and changes nothing. Run it again at
any time: it keeps what's already in place. To do each step yourself, see
[Set up by hand](docs/verify-and-troubleshoot.md#set-up-by-hand).

The `agentcore` commands that you type yourself read your shell, not `.env`. Load it into that shell
once, from this folder, so that they use its AWS profile, telemetry setting, project and deploy
target:

```bash
set -a; source .env; set +a
```

## Test this sample

You need the [Prerequisites](#prerequisites) (our versions:
[Tested with](docs/verify-and-troubleshoot.md#tested-with)) and `.env` from
[Setup](#setup); [`.env.example`](.env.example) explains each setting, and
`EXPECTED_ACCOUNT_ID` guards against the wrong account. `scripts/00_prereqs.sh` should print 0
failed (ours: 20 passed, with a CDK bootstrap stack).

### Fast path: under agentcore dev

No deploy: about 4 minutes in our run, with the base image and packages cached.
Only the model's tokens cost money.

```bash
scripts/01_create.sh && scripts/02_dev.sh up
scripts/05_verify.sh local
scripts/03_add_github.sh && scripts/02_dev.sh restart
scripts/05_verify.sh local
scripts/06_add_tools.sh && scripts/02_dev.sh restart
scripts/05_verify.sh tools local
scripts/07_demo.sh local
scripts/02_dev.sh down
```

Ours: `local` 14 passed and 1 skipped (GitHub), then 16 (Steps 1-3 done); `tools local` 67;
`07_demo.sh local` an email, a count of 3 and two refusals.

### Full path: on AgentCore Runtime

Steps 1-3 as above, then three deploys and [Clean up](#clean-up-instructions); after a fast path,
set another `PROJECT_NAME` in `.env`, and load `.env` again. At private-vpc, ours took about 37
minutes to `recall`, 13 for the first deploy (7 at contained). The private VPC costs money while
it's deployed ([Costs](#costs)); `CONTAINMENT=contained` in `.env` before Step 1 costs less.

```bash
scripts/02_dev.sh down && scripts/04_deploy.sh
scripts/05_verify.sh cloud
scripts/06_add_tools.sh && scripts/04_deploy.sh
scripts/05_verify.sh tools cloud
scripts/07_demo.sh cloud
scripts/08_harden_iam.sh && scripts/04_deploy.sh
scripts/05_verify.sh iam
scripts/05_verify.sh practices
scripts/07_demo.sh recall <actor>
scripts/99_cleanup.sh
```

Ours: `cloud` 28 passed, `tools cloud` 64 (run it again if a check reports `no permit record` or
`no deny record`), `iam` 19 and `practices` 35 (27 at contained);
`07_demo.sh cloud` as under dev; `recall`, 10 minutes later, no customer. At private-vpc,
`--delete-vpc` follows.

For a FAIL, see [Troubleshooting](docs/verify-and-troubleshoot.md#troubleshooting).
Report results as rows of [Our results](docs/verify-and-troubleshoot.md#our-results), with each
FAIL's evidence.

## Execution instructions

Run the scripts from this folder: they read `.env` and wrap AgentCore CLI commands, which you can
also [type yourself](docs/verify-and-troubleshoot.md#type-the-commands-yourself).

### Part 1: Deploy an agent in a Box on AgentCore Runtime

Steps 1-5 take the agent from your machine to AgentCore Runtime.

#### Step 1: Create a project with Box, in a private VPC

```bash
scripts/01_create.sh
```

It runs `agentcore create` in `.work/`, at the level that `CONTAINMENT` names. Then it adds the
`github_get` tool and `httpx`, so Step 3 adds only the egress entry; a self-test for the checks;
[two Dogwood policies](docs/how-box-decides.md#part-1-the-profile-and-its-two-policy-files);
`SAMPLE_PROBES = "1"` in the Box profile; and `BOX_TELEMETRY`. Create's warnings
about logs are expected.

#### Step 2: Run the agent in a Box on your machine

```bash
scripts/02_dev.sh up
scripts/02_dev.sh invoke "What is 17 times 23?"
scripts/05_verify.sh local
```

The agent answers 391. `02_dev.sh up` runs dev in the background, and stops it unless all its
listeners are on loopback.

#### Step 3: Give the agent a tool, without the token

```bash
scripts/03_add_github.sh
scripts/02_dev.sh restart
scripts/02_dev.sh invoke "Use github_get to call /rate_limit."
scripts/05_verify.sh local
```

It adds an egress entry to the Box profile:

```toml
[egress.github]
destinations = ["api.github.com"]
secret.ref = "env://GITHUB_TOKEN"
```

In the Box, `GITHUB_TOKEN` is a placeholder; Box swaps in the token as the request leaves, only for
`api.github.com`. The agent reports GitHub's limit for authenticated callers, 5,000 requests per hour.

#### Step 4: Deploy to AgentCore Runtime

Deploy turns on CloudWatch Transaction Search for the account and Region, which can add charges;
`agentcore config transactionSearch false` keeps it off, for all your projects.
In a shared account, run `scripts/08_harden_iam.sh` first ([Step 8](#step-8-keep-the-execution-role-least-privilege)).

```bash
scripts/04_deploy.sh
```

The script runs `agentcore build`, checks the policy files that build wrote with IAM Access Analyzer,
and deploys; on the first deploy, build's `cannot resolve credential "github"` is expected. Some of
what build changed in the Box profile for AgentCore Runtime besides its routes, in our run
([the whole list](docs/verify-and-troubleshoot.md#what-build-changes)):

```text
~ packs: + @box/agentcore
~ [agent]: command: + opentelemetry-instrument, - --reload, - --reload-dir
~ [agent.env]: + AWS_DEFAULT_REGION, + AWS_ACCESS_KEY_ID (stand-in), + AWS_SECRET_ACCESS_KEY (stand-in), - LOCAL_DEV
+ [telemetry.agentcore]: kind, region, log_group, log_stream, include, secret.ref
```

Invoke the deployed agent from its project folder, in the shell where you loaded `.env`
([Setup](#setup)):

```bash
(cd ".work/$PROJECT_NAME" && agentcore invoke --runtime agent --target "$DEPLOY_TARGET" --payload '{"prompt":"Use github_get to call /rate_limit."}')
```

The CLI prints the answer as streamed events. The deployed agent should again report 5,000 requests
per hour: the request leaves the VPC through the Box gateway, which adds the token, so the agent never
holds it.

#### Step 5: Check the deployed agent and watch Box's decisions

```bash
scripts/05_verify.sh cloud
```

It checks [each layer](docs/verify-and-troubleshoot.md#part-1-checks) on Runtime. The verdict and
deny queries, from the project folder, in the same shell:

```bash
(cd ".work/$PROJECT_NAME" && agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "severityNumber"')
(cd ".work/$PROJECT_NAME" && agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "deny" "severityNumber"')
```

The deny query includes the verdict term because the agent's own log records share the log group
and can contain the word deny; `severityNumber` leaves out the spans. A record is Box's only when
its `strands.box.source` is `box`, which `05_verify.sh cloud` checks. A decision, as the scripts
print it:

```text
permit  http:request  GET  api.github.com:443/rate_limit  route_github_request
```

The gateway logs each call it forwards to
`/aws/vendedlogs/bedrock-agentcore/gateway/APPLICATION_LOGS/<gateway-id>`; `05_verify.sh cloud`
counts its lines in the check's window and checks that none holds the token.
`scripts/05_own_telemetry.sh` and a deploy send Box's decisions to `/aws/box/<PROJECT_NAME>`
instead, where these queries don't look; `remove` and a deploy go back.

### Part 2: What Box decides

The same agent gets a Shell, a project folder and an MCP server. One Box and one policy: one history
per `agentcore dev` run or Runtime session.

#### Step 6: Add a Shell, a project folder and a local MCP server

```bash
scripts/06_add_tools.sh
scripts/02_dev.sh restart
scripts/05_verify.sh tools local
```

`06_add_tools.sh` adds a `shell` tool, which sends commands to Box's Shell; `~/project`, a folder
with a made-up customer export; and `outbox`, a local MCP server whose `send_email` writes to a file
and sends nothing. The agent's own process can reach neither. Part 2's
[rules](docs/how-box-decides.md#part-2-policydw-rule-by-rule) are in [`policy/policy.dw`](policy/policy.dw), and
the checks' expectations in [`scripts/expectations.tsv`](scripts/expectations.tsv). Some of Box's
decisions:

| What a probe does | Box's decision |
|---|---|
| `cat README.md` in the Shell | permit `fs:read ~/project/README.md` (`shell_read_project`) |
| `cat ./docs/../.env`, `cat ./.env*` | deny `fs:read ~/project/.env`, and the unexpanded `~/project/.env*` (`shell_no_env`) |
| `\rm`, `"rm"`, `X=rm; $X`, `$(echo rm)`, `eval`, `xargs`, `find -exec`, `env rm` on `README.md` | deny `shell:exec rm` (`env` for `env rm`) by the default deny: not a permitted command |
| `bash -c 'rm README.md'`, `/bin/rm README.md` | deny `shell:spawn /usr/bin/bash`, `/usr/bin/rm` (`shell_spawn_only_outbox`) |
| GitHub `GET /rate_limit`; `POST /markdown` | permit; deny (`github_read_only`) |
| Bedrock Converse on its model; `/invoke` or another model | permit (Bedrock answers 400 to the empty body); deny (`bedrock_converse_only`) |
| `send_email` to `a@example.com`; to `x@evil.example` | permit; deny (`outbox_known_recipients`) |

`05_verify.sh`'s probes skip the `shell` tool, which refuses rows 3 and 4:
`Refused by the tool before Box`.

Deployed: `scripts/04_deploy.sh`, then `scripts/05_verify.sh tools cloud`. `06_add_tools.sh remove`
takes Part 2 out.

#### Step 7: No email after a read of customer data

This rule in `policy/policy.dw`, shown without its `@description`, blocks outbound email after the
agent reads customer data. Its `when temporal` looks back at what this Box already did.

```cedar
@id("no_email_after_customer_data")
forbid (principal, action == outbox::Action::"send_email", resource)
when temporal {
  formerly within 24h (
    Box::Action::"fs:read"::response{
      input.path: "~/project/data/customers.csv",
      input.operation: Box::FsReadOperation::"read_content"
    }
  )
};
```

After the same read, `no_github_after_customer_data` closes GitHub and, on AgentCore Runtime,
`no_memory_after_customer_data` closes AgentCore Memory, so what the agent sees next isn't kept for
later sessions (`07_demo.sh cloud`, then `recall <actor>`). Amazon Bedrock stays open. With the
model:

```bash
scripts/07_demo.sh local
```

In one session of a fresh Box, it asks the agent to email GitHub's limit, count the pro customers,
then email the count and check GitHub again. Box refuses the third prompt's email and GitHub call:

```text
deny  outbox::send_email  -    outbox/send_email              no_email_after_customer_data
deny  http:request        GET  api.github.com:443/rate_limit  no_github_after_customer_data
```

A history rule holds for one Box: `scripts/02_dev.sh restart`, or a new Runtime session, starts with
an empty history ([history and Memory](docs/how-box-decides.md#part-2-history-and-agentcore-memory)).

### Part 3: Best practices, each checked

Steps 8 and 9 apply the first two practices; Step 10 checks all six.

#### Step 8: Keep the execution role least-privilege

```bash
scripts/08_harden_iam.sh
scripts/04_deploy.sh
scripts/05_verify.sh iam
```

The execution role is the microVM's one AWS credential, which an agent that escapes its Box could
use. The script adds explicit denies to the runtime's `additionalPolicies`: reading logs or
configuration bundles, deleting Memory, writing other log groups, tokens for other workload
identities, and `InvokeAgentRuntimeCommand(Shell)`. `05_verify.sh iam` checks both roles with the IAM
policy simulator and Access Analyzer.

#### Step 9: Make the role's credentials work only in your VPC

Nothing to run: at private-vpc, Step 4's deploy built a VPC with no internet route, only endpoints
and a DNS Firewall allowlist, and the gateway and the role's credentials work only from it. Step 10
checks it.

#### Step 10: Check each best practice

```bash
scripts/05_verify.sh practices
```

It makes read-only AWS calls, plus one probe session. At private-vpc it checks:

| Practice | `05_verify.sh practices` checks |
|---|---|
| Least-privilege role | Step 8's denies; no Access Analyzer error or security warning, except on two AgentCore Runtime condition keys it doesn't know yet |
| Credentials only in your VPC | No internet route; `DenyOutsideVpc` on the gateway; the role denied outside the VPC; endpoint policies |
| Tight Dogwood policies | Each permit and its scope; refusals by the default deny |
| What holds after an escape | The rules only Box applies; two gateway targets; that no runtime variable holds the token |
| Close DNS | DNS Firewall allowlist, then block-all; query logging |
| Monitor and respond | Box's records; no token in the gateway's logs; GuardDuty AI Protection |

At contained, the VPC and DNS rows print INFO with what's missing. If something looks wrong,
[cut access first](docs/how-box-decides.md#cut-access-first); to try a rule of your own, see
[Test your own rule](docs/how-box-decides.md#test-your-own-rule).

## Troubleshooting

See [Troubleshooting](docs/verify-and-troubleshoot.md#troubleshooting).

## Security considerations

Box confines the agent with Linux namespaces and seccomp, so it shares the microVM's kernel: a loose
policy, a vulnerable tool or a kernel flaw could let it out.

- **Limit the execution role** (Step 8): an escaped agent can do whatever the role may do.
- **Monitor**: Box sends each record once, without retry; keep CloudTrail and the gateway's logs.
- **Where the conversation goes**: Memory keeps it per actor until a read of the customer data
  closes it (Step 7). Part 2 keeps it out of the runtime's spans, log records and stdout; Part 1
  doesn't. The gateway's logs can hold bodies; ours held status lines only.
- **Before real use**, set `SAMPLE_PROBES=0` in `.env`, run `01_create.sh` again, and deploy
  (`04_deploy.sh`).
- **Never use** `agentcore runtime exec` or `agentcore runtime shell`: they run commands outside Box.

More in the [security notes](docs/how-box-decides.md#security-notes).

## Costs

AgentCore, Amazon Bedrock, AWS CodeBuild, Amazon ECR, CloudWatch Logs and Transaction Search cost
money while deployed ([AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)). The
private VPC's seven interface endpoints in two Availability Zones cost about $0.14 an hour at list
price, about $102 a month (the CLI estimates $88), plus usage-based charges. Step 7's demo used
about 18,600 input and 1,000 output tokens
([Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)).

## Clean up instructions

```bash
scripts/02_dev.sh down
scripts/99_cleanup.sh
```

`02_dev.sh down` stops dev if it still runs. `99_cleanup.sh` asks you to type the project's name,
runs `agentcore remove all --yes` and `agentcore deploy --yes`, then checks that the stack and the
GitHub credential provider are gone. What stays: the log groups (six at private-vpc, three at
contained), which hold the conversation, and the CDK asset versions, both billed for storage; at
private-vpc, the VPC with its subnets, route table and security groups, free but counted in your
VPC quota until you delete them. Once AgentCore releases the network interfaces (up to 8 hours),
delete them:

```bash
scripts/99_cleanup.sh --delete-vpc
```

Then revoke the GitHub token, and delete the token file, `.work/` and, if nothing else uses it, the
`box` folder that `00_setup.sh` installed.
[What clean-up leaves](docs/verify-and-troubleshoot.md#what-clean-up-leaves) says how to delete each.

## Learn more

- [Strands Box on GitHub](https://github.com/strands-agents/box)
- [The Strands Box user guide](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/README.md)
- [Amazon Bedrock AgentCore Runtime developer guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)

## Credits and license

The bypass probes in Step 6 (`../`, `bash -c`, `/bin/rm`, `env`) come from the limits that
[securing-coding-agents][original] names for a rule on a tool call's text. Both are under the
[Apache License 2.0](https://github.com/awslabs/agentcore-samples/blob/main/LICENSE).

[original]: https://github.com/awslabs/agentcore-samples/tree/9d2afd0f12363809c4f3432eea49a58866893b6f/02-use-cases/03-coding-assistants/securing-coding-agents

## Disclaimer

The examples provided in this repository are for experimental and educational purposes only. They demonstrate concepts and techniques but are not intended for direct use in production environments. Make sure to have Amazon Bedrock Guardrails in place to protect against [prompt injection](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-injection.html).
