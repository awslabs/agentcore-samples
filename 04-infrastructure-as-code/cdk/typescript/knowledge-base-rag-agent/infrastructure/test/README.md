# Infrastructure Tests

Jest tests for the CDK app and the Lambda code. The agent's Python tests are in
[`../agent/tests`](../agent/tests).

## Layout

| Path             | What the tests cover                                                    |
| ---------------- | ----------------------------------------------------------------------- |
| `test/*.test.ts` | Synthesize the whole app and check properties across stacks (see below) |
| `test/stacks/`   | One stack at a time: its resources and their settings                   |
| `test/unit/`     | Lambda handler logic and the agent bundling helper                      |
| `test/helpers/`  | Shared setup, such as synthesizing the app                              |

The top-level suites cover IAM least privilege, encryption and logging, request
security, stack dependencies and behaviour, and `deploy-preflight.test.ts` runs
the deployment scripts' checks against a stand-in `aws` command. They synthesize
the app without bundling assets or calling AWS, but need the web console build,
whose files the web console stack packages.

## Running the tests

From the sample folder:

```bash
npm ci
npm test               # builds the web console, then runs these suites and the web console's

# Only these suites (after building the web console once)
npm run build --workspace=web-console
npm run test --workspace=infrastructure

# Agent unit tests: pytest with uv and Python 3.13, against the locked versions
./scripts/test-agent.sh
```

## CI

`.github/workflows/kb-rag-agent-checks.yml` runs these checks on pull requests
that change the sample. The [sample README](../../README.md#development-checks)
lists the full set.
