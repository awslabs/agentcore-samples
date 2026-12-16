# Add a DynamoDB table to the CLI-generated stack

Start with a minimal AgentCore CLI v1 project. Add an `Orders` table to the generated stack, grant the runtime access, and give it the table name. Two invocations demonstrate the result. The first marks the fictional order `DEMO-001` as shipped, and the second reads its status from DynamoDB.

```mermaid
flowchart LR
    Caller["agentcore invoke"] -->|IAM authenticated| Agent
    subgraph Stack["CloudFormation stack"]
        Agent["AgentCore Runtime"] -->|"PutItem / GetItem"| Orders["DynamoDB Orders table"]
    end
```

## Create the project

From this sample directory, run the following with AgentCore CLI v1, Node.js 20.12 or later, npm, and `uv` installed. This walkthrough was tested with CLI 1.7.0.

```sh
sample_dir="$PWD"
work_dir=$(mktemp -d)
cd "$work_dir"
agentcore create --name OrderStatus --template agent-python-minimal --skip-install
cd OrderStatus
cp "$sample_dir/main.py" app/agent/main.py
uv add --directory app/agent --no-sync 'boto3>=1.43,<2'
```

## Extend the generated stack

Open `agentcore/cdk/lib/cdk-stack.ts`. The CLI has already created `this.application`. Immediately after that line, the sample creates a `dynamodb.Table`, looks up the generated runtime with `this.application.runtime('agent')`, and calls `grantReadWrite(orders)` and `addEnvironmentVariable('ORDERS_TABLE', orders.tableName)`. CDK supplies the physical table name when CloudFormation deploys the stack.

For the fresh project above, copy the completed [stack file](./cdk-stack.ts). In an existing project, apply the additions to your own stack file and use the runtime name from `agentcore/agentcore.json`. [Developer guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/customize-project-cdk-code.html)

```sh
cp "$sample_dir/cdk-stack.ts" agentcore/cdk/lib/cdk-stack.ts
```

## Build and try it

Choose a test account and Region where the stack name `AgentCore-OrderStatus-dev` is available. Set `agentcore/aws-targets.json` to that target. Replace the example account ID with your own.

```json
[{ "name": "dev", "account": "123456789012", "region": "us-west-2" }]
```

Run `agentcore build`. Open `agentcore/cdk/cdk.out/AgentCore-OrderStatus-dev.template.json` and find `AWS::DynamoDB::Table`. The runtime's `ORDERS_TABLE` references that table, and its role policy grants `dynamodb:PutItem` and `dynamodb:GetItem` on the table ARN.

With AWS credentials for the configured target, deploy the project and invoke the [runtime handler](./main.py) twice.

```sh
agentcore deploy --target dev
agentcore invoke --target dev --runtime agent --payload '{"action":"ship"}'
agentcore invoke --target dev --runtime agent --payload '{"action":"lookup"}'
```

Both calls return `{"order":"DEMO-001","status":"shipped"}`. The second call uses a strongly consistent DynamoDB read. A lookup before the first write returns `unknown`.

## Clean up

Before cleanup, `agentcore status --target dev` shows the runtime ARN. Its final component is the runtime ID. Run these commands in the generated `OrderStatus` project. The demo table uses `RemovalPolicy.DESTROY`, so deleting the stack also deletes the fictional order.

```sh
agentcore remove all --yes
agentcore deploy --target dev
```

Runtime invocation logs are stored separately in CloudWatch Logs. To remove the demo logs as well, delete the log group named `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT` in the target Region. CDK also caches deployment assets in the account's bootstrap bucket.
