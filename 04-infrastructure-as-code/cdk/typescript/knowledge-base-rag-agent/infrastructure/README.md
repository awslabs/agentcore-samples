# Infrastructure

The CDK app for the Knowledge Base RAG Agent sample. See the
[sample README](../README.md) for what it deploys and how to deploy it, and
[docs/](../docs/) for the guides.

## Layout

| Path              | What it holds                                                                 |
| ----------------- | ----------------------------------------------------------------------------- |
| `bin/app.ts`      | The CDK app: reads the settings and defines the stacks and their dependencies |
| `lib/stacks/`     | One file per stack                                                            |
| `lib/constructs/` | Shared constructs (CloudFront CORS configuration)                             |
| `lib/utils/`      | Helpers: cdk-nag suppressions, the agent's arm64 bundling, shared resources   |
| `src/functions/`  | Lambda code: the chat handler, the initial-user custom resource and a layer   |
| `agent/`          | The Strands agent deployed to AgentCore Runtime, with its Python tests        |
| `test/`           | Jest tests (see [test/README.md](test/README.md))                             |

The stacks, in deploy order: `AgentCoreSharedResourcesStack`,
`AgentCoreStorageStack`, `AgentCoreCognitoStack`, `AgentCoreDatabaseStack`,
`AgentCoreKnowledgeBaseStack`, `AgentCoreMemoryStack`, `AgentCoreRuntimeStack`,
`AgentCoreApiStack`, `AgentCoreMonitoringStack` and `AgentCoreWebConsoleStack`.
The [Architecture Guide](../docs/ARCHITECTURE.md#stacks) says what each holds.

## Settings

`bin/app.ts` reads settings from the environment and from `.env` in this folder
(copy `.env.example`). The
[Deployment Guide](../docs/DEPLOYMENT.md#13-deployment-settings) lists them.

## Deploy

Deploy with `./scripts/deploy.sh` from the sample folder, not from here. It
installs dependencies, builds the web console, checks the model, checks for an
earlier version of the sample, checks Transaction Search and deploys the stacks
in order. `npx cdk deploy --all` skips the web console build and the model,
earlier-version and Transaction Search checks.

## Tests

From the sample folder:

```bash
npm ci
npm test               # builds the web console, then runs the Jest suites
npm run type-check
npm run lint:check
npm run format:check

# Agent unit tests: pytest with uv and Python 3.13, against the locked versions
./scripts/test-agent.sh
```

After editing `agent/requirements.txt` or `agent/requirements-test.txt`,
regenerate the locks with `./scripts/lock-agent-requirements.sh` from the sample
folder. The CDK bundler installs only from `agent/requirements.lock`.
