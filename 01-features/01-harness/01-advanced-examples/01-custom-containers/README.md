# Custom Containers

| Information         | Details                                                          |
|:--------------------|:-----------------------------------------------------------------|
| Tutorial type       | Advanced Example                                                 |
| Agent type          | Coding assistant                                                 |
| Agentic Framework   | None (direct boto3)                                              |
| LLM model           | Anthropic Claude Haiku 4.5                                       |
| Tutorial components | AgentCore harness — Custom Container, ExecuteCommand             |
| Example complexity  | Intermediate                                                     |

## Overview

Attach any custom container image to a harness so the agent runs in your own environment.
Demonstrates Node.js, Go, and Python container presets, plus cross-compilation on Go.

## What is a Custom Container?

By default, harness runs on Amazon Linux 2023 with Python. Custom containers let you bring any Linux ARM64 image:

- Specific language runtimes (Node.js, Go, Rust, Java, Ruby)
- System libraries (Chromium, FFmpeg, ImageMagick)
- Pre-installed dependencies and source code
- A locked-down environment that matches production

## Architecture

```
[harness resource]
    │
    └── update_harness(environmentArtifact.containerConfiguration.containerUri)
                │
                ▼
        [Custom container image]
        e.g. public.ecr.aws/docker/library/node:slim
                │
                ▼
        [Firecracker microVM]
        - Whatever the image ships (e.g. node + npm, or the Go toolchain)
        - Agent can install packages and run servers
        - Same session ID = same VM state persists
```

> **Only what the image ships is available.** Minimal base images omit tools you
> may take for granted: `python:3.12-slim` has neither `curl` nor `wget`, and
> `golang:1.24` has no `file`. Prefer language built-ins (Node's `http`, Python's
> `urllib`) over shelling out, or install the tool first.

## Sample Prompts

**Prompt (node)**: "Write a Node.js HTTP server on port 3000 that returns JSON with the current time. Test it, then kill the server."
**Expected Behavior**: Agent creates `server.js`, starts it in background, makes an HTTP request, shows JSON output, kills server.

**Prompt (go)**: "Write a Go HTTP server, build it, run it, and curl it."
**Expected Behavior**: Agent initializes a Go module, writes `main.go`, runs `go build`, starts binary, curls it, shows response.

**Prompt (node/npm)**: "Install chalk and write a colorful banner script."
**Expected Behavior**: Agent runs `npm install chalk`, writes `colors.js`, executes it showing colored output.

**Prompt (python)**: "Write a Python HTTP server on port 3000 that returns JSON with the current time. Test it, then kill the server."
**Expected Behavior**: Agent creates `/tmp/server.py` using `http.server`, starts it in background, makes a request with `urllib` (the `python:3.12-slim` image has no `curl` or `wget`), shows JSON output, kills server.

**Prompt (go/cross-compile)**: "Cross-compile for linux/amd64 and show the file info."
**Expected Behavior**: Agent sets `GOOS=linux GOARCH=amd64`, runs `go build -o goserver_linux_amd64`, shows the size with `ls -lh` and the architecture with `readelf -h` (the `golang:1.24` image has no `file` binary).

## Key Concepts

**Container update timing**: After `update_harness`, wait for the harness to return to `READY` status before invoking (the update is async).

**Session isolation**: Each `runtimeSessionId` gets a fresh VM. After updating the container, use a new session ID to get a VM with the updated image.

**ARM64 requirement**: Container images must support `linux/arm64`. All `public.ecr.aws/docker/library/` official images include ARM64 variants.

## Troubleshooting

### Issue: Agent can't find `node` command
**Solution**: The container update may not be complete yet. Ensure `get_harness` returns `READY` before invoking. Also use a new session ID after the container update.

### Issue: `npm install` fails with network errors
**Solution**: Outbound internet access from the microVM depends on your account's network configuration. If using VPC, ensure appropriate routes exist.

### Issue: Go compilation fails with "module not found"
**Solution**: Ensure the agent initializes a Go module (`go mod init`) before writing source files. The script prompt explicitly asks for this.

## AgentCore CLI

Custom container configuration is supported via the AgentCore CLI:

```bash
npm install -g @aws/agentcore@^1.3.0
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"
agentcore create --name containeragent
cd containeragent
agentcore add harness --name containeragent \
  --container-uri public.ecr.aws/docker/library/node:slim
```

`agentcore create` writes a `.gitignore` that re-includes `agentcore/.cli/deployed-state.json` (account ID and ARNs). Delete the `!agentcore/.cli/deployed-state.json` line before you commit the project anywhere.

`--container-uri` writes `environmentArtifact.containerConfiguration.containerUri` to `app/containeragent/harness.yaml`. Use `--dockerfile <path>` instead to build the image from a local Dockerfile. After configuring:

```bash
agentcore deploy
agentcore invoke --harness containeragent \
  --session-id "$(uuidgen)" \
  --prompt "Write a Node.js HTTP server and test it."
```

## Clean Up

Clean up with the same path you used to create the resources.

### CLI project (`containeragent`)

Run these from the `containeragent` project directory that created the resources. They remove only this project's harness:

```bash
cd containeragent
agentcore remove harness --name containeragent
agentcore deploy --yes
```

> **Warning:** once nothing is left in the project, `agentcore deploy --yes` deletes the project's CloudFormation stack. Run it only in the project you want to tear down.

### Python/boto3 helper (`custom_container.py`)

`custom_container.py` deletes its harness and IAM role when it finishes. If you ran it with `--skip-cleanup`, delete them with the harness ID it printed (run from `01-features/01-harness/` so `utils` imports):

```python
from utils.client import get_agentcore_control_client
from utils.iam import delete_harness_role

get_agentcore_control_client().delete_harness(harnessId="<harness-id>")
delete_harness_role()
```

## Running the Python Scripts

```bash
pip install -r ../../requirements.txt
```

```bash
# Node.js preset (default)
python custom_container.py

# Go preset
python custom_container.py --language go

# Python preset
python custom_container.py --language python

# Any container image
python custom_container.py --container public.ecr.aws/docker/library/rust:slim

# Keep resources for inspection
python custom_container.py --skip-cleanup
```
