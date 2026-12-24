# Agent and workload identity on Amazon Bedrock AgentCore Runtime

> **Preview.** Agent and workload identity is a preview feature of AWS Identity and Access Management (IAM) and is subject to change.

## Introduction

Every agent runtime that shares an execution role looks the same to AWS services: a resource policy can only allow or deny *the role*. With **agent and workload identity** (IAM for agents), you choose a *workload identity template* when you create an AgentCore Runtime, and every AWS call the agent makes then carries its own identifier, such as

```
spiffe://111122223333.aws.internal/us-west-2/bedrock-agentcore/runtime/reportReader/reportReader-a1b2c3d4e5
```

Resource owners can allow or deny **one agent** with the `aws:OriginIdentity/Subject` and `aws:OriginIdentity/Issuer` condition keys, and CloudTrail records **which agent the role acted for** in `userIdentity.onBehalfOf`. The agent code doesn't change: the AgentCore SDK gets the identity-carrying credentials and puts them on boto3's default credential chain.

This tutorial builds the whole chain from scratch and proves each link. It runs two agent runtimes from the same code and the same execution role, one with a template and one without, and shows that only the one with the agent's identity can read an S3 object.

| Information | Details |
|:------------|:--------|
| Tutorial type | Feature tutorial (Jupyter notebook) |
| AgentCore components | Runtime, Identity |
| AWS services | IAM (agent and workload identity), AWS STS, Amazon S3, AWS CloudTrail |
| Agent framework | None (a minimal `BedrockAgentCoreApp` agent, no model calls) |
| Deployment | Direct code deployment (.zip), no Docker |
| Complexity | Intermediate |
| SDK | `boto3` ≥ 1.44.17, `bedrock-agentcore` ≥ 1.30.0 |

## Architecture

![Architecture](images/architecture.png)

1. A caller invokes the agent runtime with `InvokeAgentRuntime`, exactly as today.
2. AgentCore Runtime attests the runtime to AWS STS. STS checks the template's attestation policy, builds the identifier from the template's path pattern and the provider's trust domain, and returns a signed identity context.
3. The runtime passes the context to the agent with the request.
4. The AgentCore SDK exchanges the context at AgentCore Identity for execution-role credentials that carry the agent's identity.
5. The agent reads Amazon S3 with a plain boto3 client. The bucket policy allows the role only with this agent's identity.
6. CloudTrail records the agent's identity on the `AssumeRole` event for the execution role.

## Prerequisites

- An AWS account and credentials with permission to manage IAM, Amazon S3 and AgentCore Runtime, and to read CloudTrail events. The IAM actions specific to this feature are `iam:CreateWorkloadIdentityProvider`, `iam:CreateWorkloadIdentityTemplate`, `iam:PutWorkloadIdentityTemplateAttestationPolicy` and `iam:PassWorkloadIdentityTemplate` (see [Permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-agent-workload-identity.html#runtime-agent-workload-identity-permissions)).
- Python 3.10+ with Jupyter, and **boto3 1.44.17 or later** (the first release with the IAM agent and workload identity APIs).
- An AWS Region where AgentCore Runtime platform version V2 is available.
- The agent needs **`bedrock-agentcore` 1.30.0 or later** (pinned in `agent/requirements.txt`). The notebook packages it for you with `pip`, so Docker is not required.

## Usage

```bash
pip install --upgrade "boto3>=1.44.17" jupyter
export AWS_REGION=us-west-2          # any Region with AgentCore Runtime platform version V2
jupyter lab agent_workload_identity.ipynb
```

Run the cells in order. Every step explains **what** it creates, **why** it's needed and **what to notice**, and checks its own result:

| Step | You create | Proof |
|:----:|:-----------|:------|
| 1 | Workload identity provider (IAM) | the trust domain at the start of every identifier |
| 2 | Workload identity template from the AgentCore Runtime definition `runtime/account-provider-default:1` | the path pattern, and the attestation policy that only lets `bedrock-agentcore.amazonaws.com` request identities |
| 3 | Execution role | a normal AgentCore role; nothing identity-specific |
| 4 | S3 bucket with an identity-gated bucket policy | `Allow` the role only with this agent's identity, `Deny` it otherwise |
| 5 | A minimal agent ([`agent/main.py`](agent/main.py)) packaged as a .zip | `import bedrock_agentcore` before boto3, then a plain `boto3.client("s3")` |
| 6 | Two runtimes from the same code and role, one with `workloadIdentityTemplateArn`, one without | opting in is one field |
| 7 | Invoke both | the runtime with the template reads the object; the control runtime gets `AccessDenied` |
| 8 | CloudTrail lookup | the `AssumeRole` event carries `userIdentity.onBehalfOf.subject` |
| 9 | (optional) Delete the template | once the deletion propagates (about 30 seconds), invocations fail with `AccessDeniedException` |
| 10 | Clean up | everything the notebook created is deleted |

The run takes 10 to 15 minutes, mostly waiting for the runtimes to become ready and for CloudTrail to deliver events. It costs cents: two runtimes invoked a few times and one S3 object.

## Sample prompts

The agent doesn't call a model, so the prompt doesn't change its behavior. The notebook sends `{"prompt": "read the report"}`, and the agent answers with the result of its S3 read:

```json
{"object": "s3://<bucket>/data/report.txt", "access": "allowed", "content": "Quarterly report: ..."}
{"object": "s3://<bucket>/data/report.txt", "access": "denied", "error": "AccessDenied"}
```

The first answer comes from the runtime with the template, the second from the control runtime without it.

## Clean up

Step 10 of the notebook deletes everything the notebook created, in reverse order: both runtimes, the bucket and its objects, the execution role, the template and the provider. If a step fails, run Step 10 anyway. Every resource name carries the random suffix printed in the setup cell, so you can also find and delete leftovers by that suffix.

## Key points

- **Opting in is one field**: `workloadIdentityTemplateArn` on `CreateAgentRuntime`. Callers and the execution role don't change.
- **The identity lives in the credentials, not in your code.** Import `bedrock_agentcore` before you create any boto3 client, use plain clients, and never configure credentials yourself inside the agent.
- **Resource policies must match subject and issuer**, and need a `Deny` for the role without the identity, because an `Allow` can't narrow a role whose own policy already grants access. During the preview the agent also holds the role's plain credentials, so this `Deny` is what makes the identity mandatory.
- **Identifiers are predictable** (Region, runtime name, runtime ID), so policies can be written before the first invocation.

## Learn more

- [Agent and workload identity for AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-agent-workload-identity.html), Amazon Bedrock AgentCore Developer Guide
- [Amazon Bedrock AgentCore and agent and workload identity](https://docs.aws.amazon.com/IAM/latest/UserGuide/workload-identity-agentcore.html), IAM User Guide (organization-level providers, custom path patterns, revocation)
- [Direct code deployment for Python](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started-code-deploy-python.html)
