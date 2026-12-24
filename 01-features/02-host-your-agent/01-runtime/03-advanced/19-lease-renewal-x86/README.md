# x86-only tool agent on AgentCore Runtime X86_64

A sample agent for the **X86_64 architecture** of Amazon Bedrock AgentCore Runtime (platform version V2).

The agent is a lease renewal assistant. A property manager asks, in plain language, to renew the leases
that are due, and the agent answers by running **`ratecalc`**, the company's renewal tool. Only the
compiled x86-64 binary of that tool exists in production; rebuilding it isn't an option. The agent itself
is ordinary Python (Strands, Claude on Amazon Bedrock) and runs on any architecture. The tool doesn't: on
an ARM64 runtime every call to it fails with `Exec format error`.

The same agent is deployed three ways, so the only differences are the architecture and the artifact:

| Variant | Architecture | Artifact | Expected |
|---|---|---|---|
| `x86-container` | X86_64 | container image built for `linux/amd64` | the tool runs |
| `x86-zip` | X86_64 | code zip on the managed `PYTHON_3_13` runtime | the tool runs |
| `arm-container` | ARM64 | container image built for `linux/arm64` | the agent runs, the tool fails |

## Layout

```
x86-tool/                   the x86-only tool
  ratecalc.c                its source (C): lease renewal rules, CSV in, CSV out
  Makefile                  builds bin/ratecalc for linux/x86_64 in a Debian container: static, stripped
  bin/ratecalc              the compiled binary the agent uses (ELF 64-bit x86-64, statically linked)
  sample-leases.csv         eight sample leases

agent/                      the agent, packaged both ways
  app.py                    BedrockAgentCoreApp + Strands agent + the calculate_renewals tool + a selftest
  requirements.txt          strands-agents, bedrock-agentcore
  Dockerfile                container image; build context is this folder's parent (it copies x86-tool/)
  package_zip.py            code zip for the managed runtime: agent + dependencies for the target + the tool

infra/                      deployment and tests
  config.py                 region, names, model
  cfn.yaml                  S3 bucket (code zips), ECR repository (images), execution role
  deploy.py                 stack -> images and zip -> the three runtimes
  check.py                  architecture and tool check on all three, no model call
  invoke.py                 ask the agent a question on one variant
  cleanup.py                deletes everything (dry run by default)

requirements.txt            what the infra scripts need (boto3 1.44.15 or later)
pyproject.toml              ruff settings (lint, including its security rules)
```

## How it works

### The x86-only tool

`ratecalc` reads leases as CSV on stdin (`lease_id,tenant,unit,monthly_rent,lease_end`) and writes one
renewal per lease as CSV on stdout. For leases that end within the renewal window (`--window`, 90 days by
default, after `--as-of`), the increase is the rent times `--index` percent, capped at `--cap` percent and
at least `--min-increase` dollars; the new rent is rounded to the nearest $5. Other leases are `not_due`
or `expired`. A summary goes to stderr.

```
$ ratecalc --index 3.5 --cap 5 --min-increase 25 --as-of 2026-01-01 < sample-leases.csv
lease_id,tenant,unit,lease_end,current_rent,new_rent,increase_usd,increase_pct,status
L-1001,Hudson Bakery,4B,2026-01-31,3150.00,3260.00,110.00,3.49,renew
L-1004,Riverside Dental,1F,2026-06-30,6200.00,6200.00,0.00,0.00,not_due
...
ratecalc: 8 leases, 6 due for renewal, total monthly increase $760.00
```

The binary is linked statically, so it depends on no system library and runs unchanged in the container
image and in the managed Python runtime. The source is here so the sample is transparent and
reproducible; the scenario it stands for is a binary whose source is gone.

### The agent

`agent/app.py` gives the model one tool, `calculate_renewals`, and tells it to use the tool for every
number. The tool validates every argument (ranges, a `YYYY-MM-DD` date, input size), writes the leases to
a temporary file, and runs `ratecalc` with each argument shell-quoted: the model never writes a command
line.

Every run of the tool goes through one object, a [Strands sandbox](https://strandsagents.com)
(`strands.sandbox.Sandbox.execute`). Here it's the local implementation, because the session's own
microVM is the isolation boundary. To run the tool in a managed sandbox instead, replace that one object
(`SANDBOX` in `app.py`) with another `Sandbox` implementation; nothing else in the agent changes.

A `{"action": "selftest"}` payload skips the model: it returns the machine type the agent sees and the
result of `ratecalc --version`. `infra/check.py` uses it.

### Container vs. code zip

| | Container (`x86-container`, `arm-container`) | Code zip (`x86-zip`) |
|---|---|---|
| Built with | `docker buildx build --platform linux/amd64` (or `linux/arm64`) | `agent/package_zip.py` |
| Dependencies | `pip install` inside the image, for the image's platform | downloaded for the target (`pip install --platform manylinux2014_x86_64`, or `uv pip install --python-platform` in a venv without pip), not for the build machine |
| The tool | `/opt/ratecalc/bin/ratecalc` | `ratecalc/bin/ratecalc` inside the zip |
| Runtime | the image's own Python | AgentCore's managed `PYTHON_3_13` |

A code zip doesn't keep the executable bit, so the agent copies the tool into a private temporary
directory and sets it before the first run, in both variants.

### The architecture setting

The architecture is the `cpuConfigurations` field of `CreateAgentRuntime`, available in boto3 1.44.15 and
later:

```python
boto3.client("bedrock-agentcore-control").create_agent_runtime(
    agentRuntimeName="...",
    platformVersion="V2",
    cpuConfigurations=[{"architecture": "X86_64"}],
    ...
)
```

- Values `X86_64` or `ARM64`, at most one entry; omitting it means ARM64.
- Platform version `V2` only.
- Set at create: `UpdateAgentRuntime` can't change it.

## Prerequisites

- An AWS account with Amazon Bedrock AgentCore Runtime in a Region that offers the X86_64 architecture
  (`us-west-2` by default; set `AWS_REGION` for another), and access to the model in `infra/config.py`
  (`MODEL_ID`, Claude Opus 5.5 through its `us.` cross-region inference profile; override with `MODEL_ID`).
- Python 3.10+ and Docker with `buildx`. On Apple silicon, Docker builds the `linux/amd64` image and the
  x86-only tool through emulation, which is slower but works.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
source .venv/bin/activate
```

## Build the x86-only tool (optional)

`x86-tool/bin/ratecalc` is already built. To rebuild it from source and try it:

```bash
make -C x86-tool          # bin/ratecalc for linux/x86_64, static and stripped
make -C x86-tool check    # runs it on sample-leases.csv
```

## Deploy

```bash
python infra/deploy.py                   # all three variants (~10 min the first time)
python infra/deploy.py --only x86-zip    # one variant
```

1. **Stack** (`cfn.yaml`): the bucket, the ECR repository, and the execution role.
2. **Artifacts:** the two images (`linux/amd64`, `linux/arm64`) and the x86_64 code zip. Each is tagged
   with a hash of its sources, so an unchanged one isn't rebuilt.
3. **Runtimes:** creates or updates the three runtimes with their `cpuConfigurations` and waits for
   `READY`.

## Test

### Architecture and tool check (no model)

```bash
python infra/check.py
```

Each variant gets a new session. The table shows what the control plane reports, what the agent sees,
what the microVM's kernel says (`uname -m`, through `InvokeAgentRuntimeCommand`), and whether the x86-only
tool runs:

```
variant        control plane  agent sees  uname -m  python   ratecalc --version
x86-container  X86_64         x86_64      x86_64    3.13.18  ratecalc 2.3.2
x86-zip        X86_64         x86_64      x86_64    3.13.16  ratecalc 2.3.2
arm-container  ARM64          aarch64     aarch64   3.13.18  fails: sh: 1: /tmp/ratecalc-feex29o2/ratecalc: Exec format error
```

The x86-zip variant runs on the managed `PYTHON_3_13` runtime's Python; the container variants use the
image's own.

### Ask the agent

```bash
python infra/invoke.py --variant x86-container \
  "Run the renewals as of 2026-01-01 with a 3.5% index, a 5% cap and a \$25 minimum. Which leases renew, and by how much?"
python infra/invoke.py --variant x86-zip --leases x86-tool/sample-leases.csv "What changes with a 6% index?"
python infra/invoke.py --variant arm-container "Run the renewals with a 3.5% index."
```

On the two X86_64 variants the agent runs the tool and explains the result. On ARM64 the tool fails, and
the agent reports the failure instead of inventing numbers.

The second question also surfaces a quirk of the x86-only tool: `ratecalc` applies the cap *before*
rounding to the nearest $5, so a capped rent can end up $2.50 over the cap. The agent finds it from the
tool's output alone. It's left in on purpose: tools you can't change have rules like this, and the point of the
agent is to work with the tool as it is.

## Clean up

```bash
python infra/cleanup.py          # dry run: lists what it would delete
python infra/cleanup.py --yes    # deletes the runtimes, empties the bucket, deletes the stack
```