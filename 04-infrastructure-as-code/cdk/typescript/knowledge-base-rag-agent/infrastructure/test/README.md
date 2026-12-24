# Infrastructure Tests

Jest tests for the CDK app and the Lambda code. The agent's Python tests are in
[`../agent/tests`](../agent/tests).

## Layout

| Path             | What the tests cover                                                       |
| ---------------- | -------------------------------------------------------------------------- |
| `test/*.test.ts` | Synthesize the whole app and check properties across stacks (see below)    |
| `test/stacks/`   | One stack at a time: its resources and their settings                      |
| `test/unit/`     | Lambda handler logic, the agent bundling helper and the deployment scripts |
| `test/helpers/`  | Shared setup, such as synthesizing the app                                 |

The top-level suites cover IAM least privilege, encryption and logging, request
security, stack dependencies and behaviour. They synthesize the app without
bundling assets or calling AWS, but need the web console build, whose files the
web console stack packages.

## Running the tests

From the sample folder:

```bash
npm ci
npm test               # builds the web console, then runs these suites and the web console's

# Only these suites (after building the web console once)
npm run build --workspace=web-console
npm run test --workspace=infrastructure

# Agent unit tests (Python 3.13, uv)
cd infrastructure/agent
uv run --no-project --python 3.13 --with-requirements requirements.txt --with pytest python -m pytest -q tests
```

## CI

`.github/workflows/kb-rag-agent-checks.yml` runs these checks on pull requests
that change the sample. The [sample README](../../README.md#development-checks)
lists the full set.
