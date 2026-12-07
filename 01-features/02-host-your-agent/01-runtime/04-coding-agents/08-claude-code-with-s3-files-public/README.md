# Claude Code on AgentCore Runtime with S3 Files in PUBLIC network mode

Deploys Claude Code as an HTTP agent on Amazon Bedrock AgentCore Runtime, with an
Amazon S3 Files access point mounted at `/mnt/s3files`. Claude Code keeps its
**skills** on that mount, so a skill written in one session is available to every
other session of the Runtime.

The Runtime uses **`PUBLIC` network mode**: no VPC, subnets, NAT gateway, security
group, or S3 Files mount targets. The Runtime mounts the access point through the
regional S3 Files endpoint over TLS, authorized by its execution role.

> [!WARNING]
> `PUBLIC` describes the network path of the mount, not anonymous access to the
> Runtime. Invoking it still requires AWS credentials allowed to call
> `bedrock-agentcore:InvokeAgentRuntime`. The agent runs Claude Code with
> `--dangerously-skip-permissions` on a writable mount shared by every session, so use
> this sample only with trusted invokers and trusted prompts.

It also uses a **build warmup hook**, so the Claude Code CLI is already in memory
when a session starts on Runtime V2, which `PUBLIC` mode requires.

## Architecture

```
   Session A (Claude Code)                    Session B (Claude Code)
   ~/.claude/skills → /mnt/s3files/skills     ~/.claude/skills → /mnt/s3files/skills
            │                                          │
            └────────────── PUBLIC mount ──────────────┘
                 (TLS to the regional S3 Files endpoint, no VPC)
                                   │
                    S3 Files access point (uid/gid 1000, /claude-code)
                                   │
                    S3 Files file system  ──  S3 bucket (agentcore-<account-id>-<region>)
```

```
setup.sh       S3 bucket, cfn-s3files.yaml (S3 Files role, file system, access point),
               arm64 image in ECR
deploy.py      IAM execution role, Runtime (V2, PUBLIC, S3 Files mount, warmup hook)
```

## Prerequisites

- An AWS account and Region where AgentCore Runtime supports S3 Files in `PUBLIC`
  network mode.
- Docker with `buildx` (the image is `linux/arm64`).
- Amazon Bedrock access to the model in `AGENTCORE_CLAUDE_MODEL` (default
  `global.anthropic.claude-sonnet-5-5`).
- boto3 **1.44.15 or newer**.

```bash
uv venv --python 3.13 .venv
source .venv/bin/activate
uv pip install "boto3>=1.44.15" awscli
```

## Step 1: Create the infrastructure and image

```bash
./setup.sh us-east-1
```

This creates the bucket, the S3 Files file system and access point, and the image.
All values are saved to `envvars.config`.

## Step 2: Deploy the Runtime

```bash
python deploy.py
```

The key part of the request:

```python
platformVersion="V2",
networkConfiguration={"networkMode": "PUBLIC"},
filesystemConfigurations=[{
    "s3FilesAccessPoint": {"accessPointArn": AP_ARN, "mountPath": "/mnt/s3files"}
}],
hooksConfiguration={"build": {"warmup": {"action": {"httpPost": {"path": "/warmup", "port": 8080}}}}},
environmentVariables={"WARMUP_MODE": "pin", ...},
```

After you change the image, run `./setup.sh` and then `python deploy.py` again. The
script updates the same Runtime. An update replaces the whole configuration, so
`deploy.py` sends every field each time. If an update leaves out
`hooksConfiguration`, the hook is removed.

## Step 3: Share a skill between sessions

**Session A** creates a skill on the shared mount:

```bash
python invoke.py "Create a Claude Code skill named python-review in ~/.claude/skills that reviews Python code for bugs and style."
```

Check that the skill is on the S3 Files mount, using the session ID printed above:

```bash
python exec_cmd.py --session <session-a-id> "ls -R /mnt/s3files/skills && mount | grep s3files"
```

**Session B** is a new session on a new microVM. It finds the skill and uses it:

```bash
python invoke.py "What skills do you have? Use python-review on: def add(a, b): return a+b"
```

## Step 4: Clean up

```bash
python cleanup.py
```

This deletes the Runtime, the execution role, and the S3 Files stack. It keeps the S3
bucket and the ECR repository.

## How the warmup hook works

PUBLIC mode requires Runtime **V2**. V2 starts every session from a memory snapshot of
the Runtime, and the first read of each file from the image is slow. The Claude Code
CLI is about 290 MB, so a new session would pay that cost every time it starts
`claude`. With the hook, `claude --version` in a new session takes about 10 ms.

While building the Runtime, the platform calls `POST /warmup` twice. The
`X-Amzn-Bedrock-AgentCore-Runtime-Warmup-Type` header says which call it is:

| Call | Where | What `server.py` does |
|---|---|---|
| `memory` | on the build VM, just before the snapshot every session restores | maps every file under `/opt/claude-code`, touches each page, keeps the mappings open |
| `disk` | on a validate VM that is not snapshotted | reads the same files and runs `claude --version` once |

Mapped pages are RAM, so they are captured in the snapshot. A restored session's
`claude` finds them already in memory. Reading the files on the validate VM alone is
not enough, because that VM is not snapshotted.

- Both calls share a fixed 120 s budget, and a non-2xx answer fails the build, so the
  handler always answers 200.
- The hook never touches `/mnt/s3files`. The file system is mounted per session, not
  during the build. Skills are read from the mount when Claude Code needs them, and
  they are small files.
- `GET /warmup-state` inside a session shows the `memory` call when the session
  restored the warmed snapshot:
  `python exec_cmd.py --session <id> "python3 -c \"import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8080/warmup-state').read().decode())\""`

## Troubleshooting

| Symptom | Cause |
|---|---|
| `HTTP 400 ... in PUBLIC network mode require platformVersion V2` | The request did not set `platformVersion: "V2"`. |
| `HTTP 400 ... require VPC network mode` | The Region does not support file systems in `PUBLIC` network mode yet. Use a supported Region. |
| `HTTP 400` on an access point ARN | The access point is in another account or Region, or it does not exist. |
| `HTTP 424 ... mount failed: access denied` | The execution role lacks a PUBLIC mount action (`CreateMountSession` or `s3files-endpoint:ClientMount`), its `s3files:AccessPointArn` condition does not match the configured access point, or a file system policy requires access through a mount target. |
| Writes fail with `Read-only file system` | The execution role lacks `s3files:ClientWrite` / `s3files-endpoint:ClientWrite`. |
