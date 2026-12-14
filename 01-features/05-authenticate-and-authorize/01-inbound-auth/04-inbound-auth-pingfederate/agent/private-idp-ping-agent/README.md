# PrivateIdpPingAgent (AgentCore CLI project)

This is an [AgentCore CLI](https://github.com/aws/agentcore-cli) v1 project (`agentcore/agentcore.json` schema version 2). It deploys one runtime, `PrivateIdpPingAgent`, which obtains a token from the private IdP through the AgentCore Identity credential provider `ping-private-idp` and calls the AgentCore Gateway with it. Deploy it as described in steps 3–7 of the [sample README](../../README.md).

## Project structure

```text
.
├── .gitignore              # keeps .env.local, agentcore/aws-targets.json and agentcore/.cli/ out of Git
├── agentcore/
│   ├── agentcore.json      # runtime config: CodeZip, Python 3.12, PUBLIC network mode, no credentials
│   └── cdk/                # CDK app vended by CLI 1.3.0 (@aws/agentcore-cdk 1.3.0)
│       └── lib/cdk-stack.ts  # adds grantCredentialAccess() for the externally created provider
└── app/
    └── PrivateIdpPingAgent/
        ├── main.py         # BedrockAgentCoreApp with @requires_access_token
        └── pyproject.toml
```

The credential provider is created outside this project, with a `privateEndpoint` into the IdP's VPC, so `agentcore.json` declares no credentials. `lib/cdk-stack.ts` grants the runtime's execution role the same AgentCore Identity access a declared credential would.

## Commands

From this directory, with AgentCore CLI 1.3.0 or later 1.x:

| Command | What it does |
| --- | --- |
| `agentcore build` | Validate `agentcore.json`, package the runtime, and synthesize the CDK app |
| `agentcore deploy` | Deploy the `AgentCore-PrivateIdpPingAgent-default` stack |
| `agentcore status --json` | Show the deployed runtime's ARN |
| `agentcore invoke --runtime PrivateIdpPingAgent --payload '{"prompt": "test"}'` | Invoke the runtime |
| `agentcore logs runtime --name PrivateIdpPingAgent --since 15m` | Read the runtime's logs |

The first deploy records the account and Region of your AWS credentials in `agentcore/aws-targets.json` unless the sample's deploy script has written it already.
