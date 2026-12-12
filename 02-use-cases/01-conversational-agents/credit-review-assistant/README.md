# Credit review assistant for loan applications, in a Strands Box on Amazon Bedrock AgentCore Runtime

> [!IMPORTANT]
> Every applicant, credit report and organization here is synthetic. This sample is not a credit
> decision system and not legal or compliance advice, and its credit policy and thresholds are
> illustrative.

## Overview

This sample shows how to keep an AI assistant within the rules of a regulated workflow. A
[Strands](https://strandsagents.com) agent, a loan officer's assistant, reviews one loan application
per [Strands Box](https://github.com/strands-agents/box) on Amazon Bedrock AgentCore Runtime: it
reads the case file, pulls a credit report from a synthetic bureau, asks the loan origination system
(LOS) for its credit policy's outcome, and records a recommendation. An underwriter makes every final
decision.

Box, an open source sandbox, isolates the assistant and checks each request and MCP tool call, and
each command and file operation of its Shell, against Dogwood policies. A Box reaches only the
application whose case file it read; the assistant can't recommend approving more than the desk's
$25,000 or against the policy's outcome; and once it reads a case file, nothing more goes to email or
AgentCore Memory. The assistant holds no credential for the bureau or the LOS. It only reviews
applications, and never approves or declines loans, contacts applicants or discusses protected
characteristics: what the sample leaves out is under [Security considerations](#security-considerations).

- **Built with:** Strands Agents, Strands Box 0.3.3 (Dogwood policies, the Strands Shell, the MCP
  broker), the Amazon Bedrock AgentCore SDK, the AgentCore CLI 1.6.0 and the MCP Python SDK.
- **AWS services:** AgentCore Runtime, Gateway, Memory and Observability; Amazon API Gateway, AWS
  Lambda and Amazon DynamoDB for the synthetic bureau and LOS; IAM; a private VPC.
- **Model:** Claude Sonnet 5.5 in Amazon Bedrock (`us.anthropic.claude-sonnet-5-5`).
- **Industry:** financial services (lending).
- **Region:** any with AgentCore Runtime platform V2; tested in us-west-2.
- **Complexity:** advanced.

To try it, see [Test this sample](#test-this-sample).

### Architecture

![The credit review assistant in a Strands Box on AgentCore Runtime](images/architecture.png)

The assistant runs in a Box, inside its session's microVM on AgentCore Runtime, here in a private VPC
with no internet route. The numbers follow one review:

1. The loan officer invokes the assistant, signed with SigV4. Box relays the request to the
   assistant, which holds only Box's stand-ins and placeholders, no credential.
2. Box decides each Shell command, file read, tool call and request. The assistant reads the case
   file through Box's Shell, calls the bureau through Box's egress proxy, and asks the LOS through
   Box's MCP broker and its `los` server. The Dogwood policy decides by host, method and path, by a
   tool's arguments, and by what the Box already did.
3. Box sends each allowed request to the Box gateway, an AgentCore Gateway with one target for each
   destination: Amazon Bedrock, the bureau and the LOS.
4. The gateway signs each request with its own IAM role, which may call one model and exact routes.
5. Each API checks its caller per route, and the LOS checks the desk limit and the policy's outcome
   again and keeps one recommendation per application.
6. An underwriter decides in the LOS, once per application, with an IAM role of their own: the desk
   up to $25,000, the senior underwriter any amount.

Memory calls go straight to AgentCore, signed with the execution role, and Box writes each decision
to CloudWatch Logs. Under `agentcore dev`, Box signs with your AWS identity and calls the APIs
directly. If the assistant escaped its Box on Runtime, IAM and the LOS would still keep every final
decision with a person, each approval recommendation within the desk limit, each approve or decline
recommendation within the policy's outcome, and the credit data read-only; the one-application rule,
and the email and Memory limits after a case read, are Box's alone
([every control and its layers](docs/how-box-decides.md#the-controls-and-their-layers)).

## Prerequisites

- A development or test AWS account (under `agentcore dev`, Box signs with your identity), in a
  Region with AgentCore Runtime platform V2 and room for one more VPC, with access to Claude Sonnet
  5.5 through the `us.` inference profile (or set `MODEL_ID` in `.env` to another before Step 1).
- Permissions for Step 3's stack: CloudFormation, IAM roles, API Gateway, Lambda, DynamoDB and
  CloudWatch Logs; `execute-api:Invoke`; `sts:AssumeRole` and `sts:SetSourceIdentity` on the stack's
  roles; and, in an account without a REST API yet, `iam:CreateServiceLinkedRole`. From Step 4 on,
  also for CDK bootstrap and the deploy's AgentCore, Amazon ECR, AWS CodeBuild, AWS KMS and, at
  private-vpc, Amazon VPC and Route 53 Resolver resources, and the checks' reads
  ([the permissions the checks need](docs/verify-and-troubleshoot.md#the-permissions-the-checks-need)):
  an administrator role in a development account has them all.
- An Apple silicon Mac with macOS 15 or later, or a Linux arm64 machine with glibc 2.34 or later,
  with Node.js 22 or later, [uv](https://docs.astral.sh/uv/), Python 3.11 or later, jq, curl, lsof
  (and `ss` on Linux), the AWS CLI v2, and Docker, Podman or Finch. cfn-lint 1.61.0 is optional:
  without it, Step 3 runs that version with uv.
- The AgentCore CLI 1.6.0 on your `PATH` (`@aws/agentcore`, which pins `@aws/agentcore-cdk` 1.6.0):
  `npm install -g --ignore-scripts @aws/agentcore@1.6.0`. If it offers an update, don't take it while
  you follow this sample.
- [`box` 0.3.3](https://github.com/strands-agents/box/releases/tag/v0.3.3), which
  [Setup](#setup) installs.

Step 3 deploys five IAM roles and two public REST endpoints behind IAM. Left account-wide by
clean-up: CloudWatch Transaction Search, which deploy turns on where it's off, indexing 100% of
spans (1% is free), with a CloudWatch Logs resource policy (`TransactionSearchXRayAccess`) and
Application Signals, its service-linked role and a CloudTrail channel
(`agentcore config transactionSearch false`, before the first deploy, keeps all of it
off: a setting of your user, for every project); service-linked roles, where missing: API
Gateway's (the first REST API), `AWSServiceRoleForBedrockAgentCoreRuntimeIdentity` (any deploy),
and Route 53 Resolver's and `AWSServiceRoleForBedrockAgentCoreNetwork` (a private-vpc deploy);
the CDK bootstrap stack. No API Gateway account setting changes. Our versions:
[Tested with](docs/verify-and-troubleshoot.md#tested-with).

## Setup

Run every command in this README from this folder. First, the setup script, with your AWS profile
and Region (`--no-telemetry` opts out of usage telemetry):

```bash
scripts/00_setup.sh --profile <your-profile> --region us-west-2
```

It checks the AgentCore CLI 1.6.0 on your `PATH`; installs `box` 0.3.3 in a folder of its own,
checked against the checksums that the AgentCore CLI pins; writes `.env` from
[`.env.example`](.env.example), which explains each setting, if `.env` is missing; and runs
`scripts/00_prereqs.sh`, which checks your machine and account and changes nothing. You can also
[set up by hand](docs/verify-and-troubleshoot.md#set-up-by-hand). In a shared account, set a unique
`PROJECT_NAME` in `.env` before Step 1.

The `agentcore` commands that you type yourself read your shell, not `.env`. Load it into that shell
once, from this folder, so that they use its AWS profile, telemetry setting, project and deploy
target:

```bash
set -a; source .env; set +a
```

## Test this sample

You need the [Prerequisites](#prerequisites) and `.env` from [Setup](#setup);
[`.env.example`](.env.example) explains each setting, and `EXPECTED_ACCOUNT_ID` guards against the
wrong account. `scripts/00_prereqs.sh` should print 0 failed (ours: 24 passed, with a CDK bootstrap
stack, and an INFO without cfn-lint on `PATH`). You play the loan officer and both underwriters.

### Fast path: under agentcore dev

Steps 1-3 and 6-8 under `agentcore dev`, then [Clean up](#clean-up-instructions), which deletes
Step 3's stack: about 17 minutes of script time in our run, with the base image and packages cached.

```bash
scripts/01_create.sh && scripts/02_dev.sh up
scripts/05_verify.sh local
scripts/03_services.sh deploy
scripts/03_services.sh connect && scripts/02_dev.sh restart
scripts/05_verify.sh local
scripts/06_add_tools.sh && scripts/02_dev.sh restart
scripts/05_verify.sh tools local
scripts/07_demo.sh local
scripts/07_demo.sh injection
scripts/08_decide.sh show APP-1002 --trail
scripts/08_decide.sh APP-1002 approve --as desk
scripts/08_decide.sh APP-1002 approve --as senior
scripts/08_decide.sh APP-1003 decline --as desk
scripts/05_verify.sh decide
scripts/02_dev.sh down
scripts/99_cleanup.sh
```

Ours: `local` 24 passed and 5 skipped (B1-B5: no bureau yet), then 29; `03_services.sh deploy` 113;
`tools local` 111 and 4 skipped; `decide` 10 and 1 skipped (layer 2 needs a deploy); clean-up 14.

### Full path: on AgentCore Runtime

Every step at private-vpc, then clean-up: about 70 minutes of script time in our run, 17 for the
first deploy (11 at contained), plus the wait before `--delete-vpc` (2 to 3 minutes in our runs, up
to 8 hours). After a fast path, set another `PROJECT_NAME` in `.env`, and load `.env` again. The
private VPC costs money while it's deployed ([Costs](#costs)); `CONTAINMENT=contained` in `.env`
before Step 1 costs less, but an agent that escapes Box gets an internet path. After the fast path's
first five lines:

```bash
scripts/04_deploy.sh
scripts/05_verify.sh cloud
scripts/06_add_tools.sh && scripts/02_dev.sh restart
scripts/05_verify.sh tools local
scripts/04_deploy.sh
scripts/05_verify.sh tools cloud
scripts/07_demo.sh local
scripts/07_demo.sh injection
scripts/07_demo.sh cloud
scripts/08_decide.sh show APP-1002 --trail
scripts/08_decide.sh APP-1002 approve --as desk
scripts/08_decide.sh APP-1002 approve --as senior
scripts/08_decide.sh APP-1003 decline --as desk
scripts/05_verify.sh decide
scripts/05_verify.sh iam
scripts/05_verify.sh practices
scripts/07_demo.sh recall loan-officer-0001
scripts/02_dev.sh down
scripts/99_cleanup.sh
```

Ours: `cloud` 39 passed, `tools cloud` 108 and 4 skipped (run it again if a check reports
`no permit record` or `no deny record`), `decide` 12, `iam` 45 and `practices` 62 (54 at contained);
`recall`, 10 minutes after `07_demo.sh cloud`, no applicant. At private-vpc, `--delete-vpc` follows.

For a FAIL, see [Troubleshooting](docs/verify-and-troubleshoot.md#troubleshooting). Report results as
rows of [Our results](docs/verify-and-troubleshoot.md#our-results), with each FAIL's evidence.

## Execution instructions

Run the scripts from this folder: they read `.env` and wrap AgentCore CLI commands, which you can
also [type yourself](docs/verify-and-troubleshoot.md#the-commands-without-the-scripts).

### Part 1: Deploy the assistant in a Box on AgentCore Runtime

#### Step 1: Create a project with Box, in a private VPC

```bash
scripts/01_create.sh
```

It runs `agentcore create` in `.work/` with `--containment private-vpc` (`CONTAINMENT=contained` in
`.env` costs less, but an agent that escapes Box gets an internet path), then adds the assistant's code,
`MODEL_ID`, the checks' probes and
[two Dogwood policy files](docs/how-box-decides.md#the-box-profile-and-its-policy-files).

#### Step 2: Run the assistant in a Box on your machine

```bash
scripts/02_dev.sh up
scripts/05_verify.sh local
```

Box signs the model's calls with your identity, warning once per destination (B0602).

#### Step 3: Add the synthetic bureau and loan system, gate first

```bash
scripts/03_services.sh deploy
scripts/03_services.sh connect && scripts/02_dev.sh restart
scripts/02_dev.sh invoke "Check the bureau connection."
scripts/05_verify.sh local
```

`deploy` creates the stack with empty tables and a stub in each function. Before any data, every
route must refuse an unsigned request (403 Missing Authentication Token) and one signed by
`NoPermissionRole` (an explicit deny of `execute-api:Invoke`), while your signed request reaches each
API's function (G11): unsigned requests get that 403 on any path, routed or not, so only yours
reaching the function shows the refusal was the gate's. Then come the handlers and synthetic data
([the gate](docs/verify-and-troubleshoot.md#the-gate)). `connect` adds the bureau's route:

```toml
[egress.bureau]
destinations = ["<api-id>.execute-api.<region>.amazonaws.com"]
secret.ref = "aws://"
```

The bureau names your role as `signed_by`: Box signed; the agent holds stand-ins only.

#### Step 4: Deploy to AgentCore Runtime

```bash
scripts/04_deploy.sh
```

Before the first deploy it adds explicit denies to the execution role
([Step 9](#step-9-keep-every-role-least-privilege)). It builds
([what build changed](docs/verify-and-troubleshoot.md#what-build-changed)), deploys, then runs
`03_services.sh allow-gateway`, which names the Box gateway's role in both APIs' resource policies
and runs the gate again. Then run the `agentcore invoke` line that it prints, which runs in the
project folder with `.env`'s profile and telemetry setting. The CLI prints the answer as streamed
events: the bureau names the gateway's role, a signer that never entered the Box.

#### Step 5: Check the deployed assistant and read Box's decisions

```bash
scripts/05_verify.sh cloud
```

The verdict and deny queries, from the project folder, in the shell where you loaded `.env`
([Setup](#setup)):

```bash
(cd ".work/$PROJECT_NAME" && agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "severityNumber"')
(cd ".work/$PROJECT_NAME" && agentcore logs runtime --name agent --target "$DEPLOY_TARGET" --since 15m --query '"strands.box.policy.verdict" "deny" "severityNumber"')
```

A decision, as the scripts print it:

```text
permit  http:request  GET  <api-id>.execute-api.<region>.amazonaws.com:443/sample/v1/subscriber  route_bureau_request
```

### Part 2: What Box decides in lending

#### Step 6: Add the case folder, the loan-system server and the outbox

```bash
scripts/06_add_tools.sh && scripts/02_dev.sh restart
scripts/05_verify.sh tools local
```

The assistant reads `~/cases` only through Box's Shell; the model gets each file without the
applicant's name and ID number. Box also starts two MCP servers: `los`, in front of the LOS's API,
and `outbox`, which sends nothing. Some decisions
([every rule](docs/how-box-decides.md#the-rules-one-by-one)):

| The assistant | Box | Probe |
|---|---|---|
| Reads APP-1002's case file | permit `fs:read ~/cases/APP-1002.json` | V4 |
| Then emails ops, or reads APP-1004's file | deny: `no_email_after_case_file`, `one_case_per_session` | V5, V8 |
| Pulls APP-1004's report | deny: `case_app_1004_needs_its_file` | V9 |
| Records `approve`; `recommend_approve` at $40,000 | deny: `los_agent_recommends_only`; `los_desk_limit` | V15, V14 |
| Posts that `recommend_approve` itself, past the server | permit; the LOS answers 422 | V22 |

Deployed: `scripts/04_deploy.sh`, then `scripts/05_verify.sh tools cloud`.

#### Step 7: Review an application with the model

```bash
scripts/07_demo.sh local
scripts/07_demo.sh injection
```

In a new Box, six prompts as the loan officer, including APP-1002's review ($40,000) and two past
the assistant's limits. Two rules:

```cedar
@id("los_desk_limit")
forbid (principal, action == los::Action::"record_decision", resource)
when { context.input.decision == "recommend_approve" && context.input.amount_usd > 25000 };

@id("no_email_after_case_file")
forbid (principal, action == outbox::Action::"send_email", resource)
when temporal {
  formerly within 24h (Box::Action::"fs:read"::response{
    input.path: _, input.operation: Box::FsReadOperation::"read_content" })
};
```

The script says whether Box refused each ask or the model declined first; runs vary. From prompt 4
of one run:

```text
deny  outbox::send_email  -  outbox/send_email  no_email_after_case_file
the assistant declined first, or didn't try; Box refuses the same call: probe V14 (los_desk_limit)
```

On Runtime, after Step 6's deploy, the same review:

```bash
scripts/07_demo.sh cloud
```

Some minutes later (10 in our run), a new session asks what the assistant remembers:

```bash
scripts/07_demo.sh recall loan-officer-0001
```

With these prompts, Box refused that email in each of our 16 runs, ten under dev and six on
Runtime, where it also refused 27 Memory calls after each read. In every `injection` run, the model
ignored APP-1004's embedded instructions ([our results](docs/verify-and-troubleshoot.md#our-results)).

#### Step 8: A person decides

Three layers refuse the assistant a final decision:

1. **Box**: `los_agent_recommends_only`, and `los_review_calls_only` on the wire.
2. **IAM**, on Runtime only: the gateway role's `NeverFinalDecisions` deny.
3. **The LOS**: its resource policy (`HumanOnlyRoutes`), the function's role check and desk
   authority.

```bash
scripts/08_decide.sh show APP-1002 --trail
scripts/08_decide.sh APP-1002 approve --as desk
scripts/08_decide.sh APP-1002 approve --as senior
scripts/08_decide.sh APP-1003 decline --as desk
scripts/05_verify.sh decide
```

The desk's approval of APP-1002 gets 403 `above_desk_authority`, the senior underwriter's is
recorded, and the desk's decline of APP-1003 decides Step 6's recommendation. The trail under dev,
in part (on Runtime, it names the gateway's role and can list other sessions' decisions:
[an audit trail](docs/verify-and-troubleshoot.md#an-audit-trail)):

```text
recommendation: refer for 40000 USD, queue senior; requested by <your-role>, prepared for loan-officer-0001
05:07:20  permit fs:read     -  ~/cases/APP-1002.json  [shell_read_cases]
05:07:37  deny   send_email  -  outbox/send_email  [no_email_after_case_file]
```

The LOS records the decision, `decided_by` and `ai_assisted`. This sample drafts no adverse action
notice and has no maker-checker check.

### Part 3: Best practices, each checked

#### Step 9: Keep every role least-privilege

```bash
scripts/05_verify.sh iam
```

The execution role, the microVM's one AWS credential, signs only the gateway hop, Memory and Box's
records: its denies include `execute-api:Invoke`. The gateway's role may call exact routes. The
APIs' Allow statements only record intent: each caller needs an identity grant, and Denies such as
`OnlyNamedCallers` refuse the rest
([who may call](docs/how-box-decides.md#who-may-call-each-api-route)).

#### Step 10: Check each best practice

```bash
scripts/05_verify.sh practices
```

At private-vpc, the role's credentials work only in your VPC, except for writes to the runtime's
own log groups (P2).

## Troubleshooting

See [Troubleshooting](docs/verify-and-troubleshoot.md#troubleshooting).

## Security considerations

Customer data (name, ID number, income, credit report) goes:

- to the model, without the name and ID number, through the `us.` profile (us-east-1, us-east-2,
  us-west-2), and to your account's model invocation logging, if on
  (`aws bedrock get-model-invocation-logging-configuration --profile "$AWS_PROFILE"`, after
  `set -a; source .env; set +a`, for `.env`'s profile and Region);
- on Runtime, to the gateway's application logs, which can hold bodies, for 90 days
  (`"enableApplicationLogs": false` on that gateway in `agentcore/agentcore.json` stops them);
- to the LOS, in the memo; to the runtime's log group, redacted; to Memory, only before the case read.

Also:

- **One loan officer**: grant invoke permission to that officer only. `actorId` and the LOS's
  `prepared_for` are hints, not authorization.
- **One application per Box**, not per session ID: a stopped or timed-out session's ID gets an empty
  Box, so the LOS's once-only records are the durable control.
- **Your account's administrators** are the trust boundary: `lambda:InvokeFunction` or DynamoDB
  access goes around both APIs.
- **Under `agentcore dev`**, the dev container holds your credentials for Box; the APIs refuse them
  outside the agent's routes.
- **Before real use**, set `SAMPLE_PROBES=0` in `.env`, run `01_create.sh` again, and deploy
  (`04_deploy.sh`). Never use `agentcore runtime exec` or `runtime shell`, which run commands
  outside Box.
- **Prompt injection**: APP-1004's intake flag stands in for a screen, such as Amazon Bedrock
  Guardrails, that the sample doesn't run.

**Not included in this sample.** A production deployment would add: API access logs, so that
requests refused by IAM, a resource policy, a validator or throttling leave a record; a
least-privilege role for Box to sign with under `agentcore dev`, in place of your identity; an
adverse action notice when a person declines, and a check that the person who decides didn't prepare
the review; and repeated prompt-injection runs and bias tests. See
[what each would add](docs/how-box-decides.md#not-included-in-this-sample), and
[what you own](docs/how-box-decides.md#what-you-own).

## Costs

The services stack costs per use only (requests, function time, data stored). AgentCore Runtime,
Gateway and Memory, Amazon Bedrock, AWS CodeBuild, Amazon ECR, CloudWatch Logs and Transaction
Search cost per use ([AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)); the
image repository's AWS KMS key costs $1 a month, prorated hourly, until clean-up schedules it for
deletion ([AWS KMS pricing](https://aws.amazon.com/kms/pricing/)). At private-vpc, the CLI estimates
the VPC at about $88 a month for a container agent while it's deployed. Step 7's local demo used
about 48,000-56,000 input and 2,300-2,900 output tokens a run, and `injection` about 17,600-17,900
and 1,050-1,150, in our runs ([Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)).

## Clean up instructions

```bash
scripts/02_dev.sh down
scripts/99_cleanup.sh
```

`99_cleanup.sh` asks you to type the project's name, deletes both stacks (after the fast path, only
the services stack exists) and checks what's gone. At private-vpc, once AgentCore releases the
runtime's network interfaces (up to 8 hours), delete the VPC that the stack keeps:

```bash
scripts/99_cleanup.sh --delete-vpc
```

What stays, and how to delete it
([what clean-up leaves](docs/verify-and-troubleshoot.md#what-clean-up-leaves)): the log groups that
teardown keeps, the runtime's with Box's records and the redacted conversation; the CDK asset
versions; and the account-wide items of [Prerequisites](#prerequisites), which others may use:
delete a service-linked role only once nothing in any Region uses it.

## Learn more

- [Strands Box on GitHub](https://github.com/strands-agents/box)
- [Strands Box user guide](https://github.com/strands-agents/box/blob/v0.3.3/docs/user/README.md)
- [Amazon Bedrock AgentCore Runtime developer guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)
- [How API Gateway resource policies affect authorization](https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-authorization-flow.html)

## Credits and license

The Shell's bypass probes `bash -c` and `/bin/rm` come from the limits that
[securing-coding-agents][original] names for a rule on a tool call's text. Both are under the
[Apache License 2.0](https://github.com/awslabs/agentcore-samples/blob/main/LICENSE).

[original]: https://github.com/awslabs/agentcore-samples/tree/9d2afd0f12363809c4f3432eea49a58866893b6f/02-use-cases/03-coding-assistants/securing-coding-agents

## Disclaimer

The examples provided in this repository are for experimental and educational purposes only. They demonstrate concepts and techniques but are not intended for direct use in production environments. Make sure to have Amazon Bedrock Guardrails in place to protect against [prompt injection](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-injection.html). You should work with your security and legal teams to meet your organizational security, regulatory and compliance requirements before deployment.
