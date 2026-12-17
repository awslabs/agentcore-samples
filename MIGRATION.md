# Migrating to AgentCore CLI v1

The samples in this repository target **[AgentCore CLI](https://github.com/aws/agentcore-cli) v1, version 1.3.0 or a later 1.x release**. This guide covers:

- [Installing CLI v1](#install-agentcore-cli-v1)
- [Moving an existing CLI v0 project to v1](#move-a-cli-v0-project-to-v1) with `agentcore migrate`
- [Moving off the deprecated Bedrock AgentCore Starter Toolkit](#move-off-the-starter-toolkit)

CLI v1 changed many commands and flags. Don't mix v0 and v1 commands in one project. Common changes:

| v0 | v1 |
| --- | --- |
| `agentcore add agent ...` | `agentcore add runtime --name <name> --language python` (writes docs only; put your code in `app/<name>/`) |
| `agentcore create --framework ... --model-provider ...` | `agentcore create --name <name> --template <template>` (see `agentcore create --help`) |
| `--env KEY=VAL` | `--environment-variables '{"KEY":"VAL"}'` on `add runtime` and `add harness` |
| `agentcore add gateway-target --type <type> ...` | `agentcore add gateway-target --gateway <gateway> --target-configuration file://target.json` (inline JSON also works) |
| `agentcore validate`, `agentcore package` | `agentcore build` |
| `agentcore invoke "Hello"` | `agentcore invoke --runtime <name> --payload '{"prompt":"Hello"}'`, or `agentcore invoke --harness <name> --prompt "Hello"` |
| `agentcore deploy -y` | `agentcore deploy [--yes]` (`--yes` only confirms removing a stack when nothing is declared) |
| `agentcore import` | removed (see [Move off the Starter Toolkit](#move-off-the-starter-toolkit)) |

v1 has no short flags other than `-V` and `-h`. See the [v1 command reference](https://github.com/aws/agentcore-cli/blob/v1.3.0/command.md) (1.3.0).

## Install AgentCore CLI v1

Prerequisites:

- **Node.js** 20.12 or later
- **uv** for Python agents ([install](https://docs.astral.sh/uv/getting-started/installation/))
- **Git** (`agentcore migrate` requires the project to be committed)

Install a 1.x release (1.3.0 or later) globally:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
```

Install the CLI globally (or anywhere outside your project directory). Untracked files inside the project block `agentcore migrate`.

Both the Python-based Starter Toolkit and the AgentCore CLI provide an `agentcore` command. If the Starter Toolkit is installed, uninstall it:

```bash
# Uninstall using whichever tool you originally used:
pip uninstall bedrock-agentcore-starter-toolkit    # if installed via pip
pipx uninstall bedrock-agentcore-starter-toolkit   # if installed via pipx
uv tool uninstall bedrock-agentcore-starter-toolkit # if installed via uv
```

## Move a CLI v0 project to v1

CLI v1 opens a v0 project in compatibility mode. In this mode, commands that edit or build the project (`add`, `remove`, `remove all`, `export harness`, and `build`) are blocked, and `deploy` runs `npx @aws/agentcore@0 deploy` for you. To use v1 features, migrate the project once.

From the project root (the directory that contains `agentcore/`), commit or stash your changes, then preview the plan:

```bash
git status                  # must be clean
agentcore migrate --json
```

`--json` checks the project and prints the plan without applying it. It does write the full plan to `agentcore/.cli/migrate/plan-<timestamp>.md`. A plan that isn't ready lists what to fix and exits with status 1. For a deployed project, check that the plan names the account, Region, target, and stack you expect.

When the plan is what you expect, apply it:

```bash
agentcore migrate --yes
```

Review the changes and commit them:

```bash
git diff
```

Then deploy with CLI v1:

```bash
agentcore deploy
```

In an interactive terminal, plain `agentcore migrate` prints the plan and asks `Apply these changes? (y/N)`. Answering `y` applies it, so answer `N` or use `--json` when you only want a preview. `--json` together with `--yes` applies the plan.

### Checks that block a migration

| Check | What it requires |
| --- | --- |
| v0 project | `agentcore/agentcore.json` is a valid v0 project (`"version": 1`) |
| git | git is installed, the project is in a git work tree, `agentcore/agentcore.json` is committed, and nothing under the project directory is uncommitted (untracked files count) |
| CDK dependencies | `@aws/agentcore-cdk` in `agentcore/cdk/package.json` is an exact `0.1.0-alpha.N` pin with N of 45 or later (CLI v0.24.2+). A range such as `^0.1.0-alpha.55` or a `file:` reference fails. If the pin is older, run `npx @aws/agentcore@0 deploy` once to update it |
| CDK app | `agentcore/cdk` is unchanged from what a v0 release generated (formatting aside). Migrating replaces the whole directory, so move or remove custom CDK code first |
| Supported resources | no capacity providers. Projects that use them stay in compatibility mode |
| Deployed state | if `agentcore/.cli/deployed-state.json` exists, it is valid v0 deployed state. Without this file, the CLI treats the project as undeployed |

The plan picks the stacks to refactor from the targets recorded in `deployed-state.json`. A fresh clone can lack that file even when its stack is live, for example when the file is gitignored. If the project has ever been deployed, recover the matching `deployed-state.json` (from the machine or branch that deployed it) before you migrate. Without it, the migration skips the stack refactor that keeps your existing resources. Before applying, check that the plan names the account, Region, target, and stack you deployed to.

### What `agentcore migrate` changes

- Rewrites `agentcore/agentcore.json` to the v1 format (`"version": 2`). It adds `"migratedFrom": "v1"` (`"v1"` is the schema version CLI v0 wrote), which keeps the physical names of your deployed resources. Don't remove it from a deployed project: the next deploy can replace those resources.
- Renames `mcpRuntimeTools` to `toolRuntimes`. It removes `unassignedTargets`, `abTests`, `datasets`, `httpGateways`, `knowledgeBases`, and insights-only online evaluations from `agentcore.json`, and reports what it drops or keeps outside the stack. Knowledge bases, datasets, A/B tests, and insights evaluations keep running in AWS outside the stack. Manage A/B tests with `agentcore eval ab-test`.
- Converts each harness's `harness.json` to `harness.yaml`. Fields it can't convert are reported as problems, not dropped.
- Replaces `agentcore/cdk` with the v1 app and runs `npm install` in it. This needs npm registry access.
- **Deployed projects only:** migrates one deployment target per run (use `--target <name>` when the project is deployed to several). The plan reads the deployed stack from AWS, and applying runs a CloudFormation stack refactor so the first v1 deploy keeps your existing resources. Both the preview and the apply need credentials for the target's AWS account; the apply also needs CloudFormation permissions. A project that was never deployed migrates without AWS credentials.

It doesn't touch your agent code, `pyproject.toml`, Dockerfiles, `.env.local`, `agentcore/.gitignore`, or scripts that call v0 commands. Update those yourself.

## Move off the Starter Toolkit

CLI v1 has no Starter Toolkit importer: the v0 `agentcore import --source .bedrock_agentcore.yaml` command was removed.

**Supported path: recreate the project with CLI v1.** Create a project, move your agent code into `app/<name>/`, and deploy. Your existing resources aren't adopted into the new CloudFormation stack: this creates new resources, so update clients to the new runtime ARN, then delete the old Starter Toolkit resources.

```bash
agentcore create --name myproject --template agent-python-strands   # or another template; see agentcore create --help
cd myproject
# Replace app/agent/ with your agent code. Python agents need a pyproject.toml (requirements.txt is not read),
# and the entrypoint is main.py unless pyproject.toml sets [tool.agentcore] entrypoint = "<file>" (or "<file>:<app>").
agentcore deploy
```

**Importing with CLI v0 keeps your resources, but the project can't be migrated to v1.** CLI v0.31.2 can still import a Starter Toolkit project into a CloudFormation-managed v0 project. v0 import records each runtime and memory under the ID the Starter Toolkit gave it (for example `my_agent-AbCdEf1234`). `agentcore migrate` keeps a deployed resource only when its ID is `<project>_<name>-<10-character suffix>`, the name v0 itself would have given it. A Starter Toolkit ID never has the project prefix, so the migrate plan isn't ready and `agentcore migrate --yes` refuses to apply it. The plan reports:

```text
✖ agentcore/agentcore.json runtime my_agent: deployed as 'my_agent-AbCdEf1234', which doesn't match the name 'myproject_my_agent' v0 would have given it, so its name can't be kept safely
```

An imported project stays a v0 project: CLI v1 opens it in compatibility mode, where `agentcore deploy` runs the v0 deploy for you. To use v1 features, recreate the project as shown above. This behavior comes from the CLI 1.3.0 and 0.31.2 source and an offline migrate plan; it hasn't been verified end to end against a real Starter Toolkit deployment.

To import, use AWS credentials for the account and Region of your Starter Toolkit deployment:

```bash
npx --yes @aws/agentcore@0.31.2 create --name myproject --no-agent
cd myproject
npx --yes @aws/agentcore@0.31.2 import --source /path/to/your/starter-toolkit-project/.bedrock_agentcore.yaml
```

Before you stage anything, decide what stays out of git. `agentcore/.cli/deployed-state.json` records your account ID, and `agentcore/aws-targets.json` records your account ID and Region. The CLI needs both locally. v0 `create` already committed both files in its initial commit, so an ignore rule alone doesn't untrack them. If the project goes to a shared repository (including a sample for this repository), keep them on disk but take them out of git:

1. In `agentcore/.gitignore`, delete the `!.cli/deployed-state.json` line, and add an `aws-targets.json` line.
2. Untrack both files and stage the rest:

   ```bash
   git rm --cached agentcore/.cli/deployed-state.json agentcore/aws-targets.json
   git add -A
   git diff --cached --name-status
   git ls-files agentcore/.cli/deployed-state.json agentcore/aws-targets.json
   ```

   `git diff --cached --name-status` lists both files as `D` (removed from git, still on disk). `git ls-files` prints nothing when neither file is tracked.

Commit only when `git ls-files` printed nothing:

```bash
git commit -m "Import Starter Toolkit project (CLI v0)"
```

If you already pushed a commit that contains either file, untracking it doesn't remove it from history. Anyone who can read the repository can still see your account ID and the ARNs in that file. These files hold no credentials, so there's nothing to rotate. Treat the account ID as public, and rewrite the history only if your organization's policy calls for it.

Deploy the imported project with CLI v0:

```bash
npx --yes @aws/agentcore@0.31.2 deploy
```

## Contributing a sample to this repository

Deployed state must stay out of this repository. `agentcore/.cli/deployed-state.json` records your stack and credential provider ARNs, which include your AWS account ID, but the generated ignore files re-include it:

- A v1 project's root `.gitignore` (written by `agentcore create`) has `!agentcore/.cli/deployed-state.json`.
- A v0 project's `agentcore/.gitignore` has `!.cli/deployed-state.json`. `agentcore migrate` leaves this file as it is, so migrated projects keep the rule.

Deleting the line alone isn't enough when the file is already tracked. v0 `create` commits `deployed-state.json` and `aws-targets.json` in its initial commit, and `agentcore migrate` runs only on a committed project, so a migrated project always tracks them. v1 `create` runs `git init` without committing, but a v1 project tracks the file from your first commit after a deploy. `agentcore/aws-targets.json` records your account ID too. This repository's root `.gitignore` ignores it, but that rule doesn't apply to a file that's already tracked. Before you commit a sample:

1. Delete the re-include line: `!agentcore/.cli/deployed-state.json` from the root `.gitignore` of a v1 project, or `!.cli/deployed-state.json` from `agentcore/.gitignore` of a v0 or migrated project.
2. Untrack both files. They stay on disk for the CLI, and `--ignore-unmatch` skips a file that isn't tracked:

   ```bash
   git rm --cached --ignore-unmatch agentcore/.cli/deployed-state.json agentcore/aws-targets.json
   git add -A
   git ls-files agentcore/.cli/deployed-state.json agentcore/aws-targets.json
   ```

Commit only when `git ls-files` prints nothing. If either file was already pushed in an earlier commit, it stays in history: treat the account ID as public, and rewrite the history only if your organization's policy calls for it.

## Further Reading

- [AgentCore CLI](https://github.com/aws/agentcore-cli)
- [AgentCore CLI v1 command reference (1.3.0)](https://github.com/aws/agentcore-cli/blob/v1.3.0/command.md)
- [Amazon Bedrock AgentCore Documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
