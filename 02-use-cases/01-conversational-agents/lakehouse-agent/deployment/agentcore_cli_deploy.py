#!/usr/bin/env python3
"""
Deploy (or destroy) ONE AgentCore Runtime with the AgentCore CLI.

Each runtime is its own AgentCore CLI project, inside its source directory:

    selector         runtime                 CLI project                                   notebook
    lakehouse-mcp    lakehouse_mcp_server    deployment/4a-mcp-lakehouse-server/agentcore/  04
    opensearch-mcp   opensearch_mcp_server   deployment/4b-mcp-opensearch-server/agentcore/ 05b
    lakehouse-agent  lakehouse_agent         deployment/6-lakehouse-agent/agentcore/        06

Each project's agentcore.json is committed with placeholders only: no account ID,
no IdP identifiers, no deployment-specific values. For the selected runtime this script:

  1. finds the npm AgentCore CLI 1.x (1.7.0 or later) on PATH, skipping the pip tool
     of the same name inside a virtual environment, and calls it by absolute path;
  2. checks the runtime's execution role exists (created by
     2-lakehouse-tenant-roles-setup/setup_runtime_roles.py);
  3. reads the IdP flag and the values earlier steps stored in SSM Parameter Store,
     failing with the notebook that produces any value that is missing;
  4. writes the project's aws-targets.json from the caller's identity (gitignored);
  5. injects the authorizer, environment variables and role ARN into agentcore.json,
     runs `agentcore build` (which rejects an invalid agentcore.json) then
     `agentcore deploy --target default`, and restores the placeholders afterwards,
     even on failure;
  6. stores the runtime ARN/ID in SSM under the names the later steps read.

What the CLI deploys: both commands run from the runtime's source directory
(deployment/<runtime>/), which is the project root that agentcore/agentcore.json
refers to with codeLocation "./". `agentcore deploy` hands the project spec to the
CDK app in agentcore/cdk/ (built on @aws/agentcore-cdk; this script runs `npm ci`
there first if node_modules is missing). The app synthesizes and deploys one
CloudFormation stack, AgentCore-<project name>-default, that contains the
AgentCore Runtime: the source directory packaged as a CodeZip, the custom JWT
authorizer and environment variables injected in step 5, and the execution role
from step 2. The stack outputs the runtime ARN and ID, which step 6 reads.

SSM keys written (under /app/lakehouse-agent/):
    lakehouse-mcp    mcp-server-runtime-arn, mcp-server-runtime-id         (gateway target in 05a)
    opensearch-mcp   opensearch-mcp-runtime-arn, opensearch-mcp-runtime-id (gateway target in 05b)
    lakehouse-agent  agent-runtime-arn, agent-runtime-id, agent-name       (invoked by 07 and 08)

`--destroy` deletes that stack, the same SSM keys and the CLI's local
agentcore/.cli/deployed-state.json. The execution role is kept.

Why the CLI binary is chosen explicitly: the older pip-installed starter toolkit
also installs a command named `agentcore`. When it is installed in a virtual
environment and that venv is active, it comes first on PATH. The script
therefore skips any `agentcore` inside a virtual environment and requires `--version` to report at least 1.7.0 and
below 2.0.0. The agentcore.json schema and the generated CDK stack (stack name, output descriptions) this script
depends on were tested with 1.7.0; a newer 1.x is accepted with a warning.

Usage (with the sample's venv Python; an activated venv is fine):
    .venv/bin/python deployment/agentcore_cli_deploy.py lakehouse-mcp
    .venv/bin/python deployment/agentcore_cli_deploy.py opensearch-mcp
    .venv/bin/python deployment/agentcore_cli_deploy.py lakehouse-agent
    .venv/bin/python deployment/agentcore_cli_deploy.py lakehouse-agent --destroy --yes
"""

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import boto3

DEPLOYMENT_DIR = Path(__file__).resolve().parent  # .../lakehouse-agent/deployment
SAMPLE_DIR = DEPLOYMENT_DIR.parent

sys.path.insert(0, str(SAMPLE_DIR))
from utils.iam_roles import LEFT, OK
from utils.idp_config import get_idp_provider
from utils.notebook_init import wait_for

SSM_PREFIX = "/app/lakehouse-agent/"
# AgentCore CLI versions accepted: at least CLI_MIN_VERSION, below CLI_MAX_EXCLUSIVE.
# Newer than the tested minor release is accepted with one warning.
CLI_MIN_VERSION = (1, 7, 0)
CLI_MAX_EXCLUSIVE = (2, 0, 0)
CLI_TESTED = "1.7.0"
TARGET_NAME = "default"
# StackStatus values after a create or update that succeeded. CLEANUP_IN_PROGRESS
# only removes replaced resources; the new ones are already live.
DEPLOYED_STACK_STATES = ("CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS")
PLACEHOLDER_ACCOUNT = "000000000000"
PLACEHOLDER_DISCOVERY_URL = "https://idp.placeholder.invalid/.well-known/openid-configuration"
ROLE_SCRIPT = "deployment/2-lakehouse-tenant-roles-setup/setup_runtime_roles.py"
# Ownership record per runtime stack, same style as the role records:
# /app/lakehouse-agent/stack-ids/<stack name> = the StackId this sample created.
STACK_RECORD_KEY = "stack-ids/"

NB_IDP = "01-deploy-idp.ipynb"
NB_S3TABLES = "03-deploy-s3tables.ipynb"
NB_CLAIMS_GATEWAY = "05a-deploy-claims-gateway.ipynb"
NB_NOTES_GATEWAY = "05b-deploy-notes-gateway.ipynb (OpenSearch collection step)"


@dataclass(frozen=True)
class RuntimeSpec:
    project_dir: str  # runtime source directory under deployment/; the CLI project root
    runtime_name: str  # runtime name in that project's agentcore.json
    caller: str  # "gateway" (validates the M2M client) or "user" (validates the user app client)
    # placeholder -> (SSM key under SSM_PREFIX, notebook that writes it)
    inputs: dict[str, tuple[str, str]]
    # (ARN key, ID key) the later steps read
    ssm_runtime_keys: tuple[str, str]
    extra_ssm_keys: tuple[str, ...] = field(default=())
    next_step: str = ""


RUNTIMES: dict[str, RuntimeSpec] = {
    "lakehouse-mcp": RuntimeSpec(
        project_dir="4a-mcp-lakehouse-server",
        runtime_name="lakehouse_mcp_server",
        caller="gateway",
        inputs={
            "__S3_BUCKET_NAME__": ("s3-bucket-name", NB_S3TABLES),
            "__ATHENA_DATABASE_NAME__": ("database-name", NB_S3TABLES),
            "__CATALOG_NAME__": ("catalog-name", NB_S3TABLES),
        },
        ssm_runtime_keys=("mcp-server-runtime-arn", "mcp-server-runtime-id"),
        next_step="create the claims gateway (05a-deploy-claims-gateway.ipynb)",
    ),
    "opensearch-mcp": RuntimeSpec(
        project_dir="4b-mcp-opensearch-server",
        runtime_name="opensearch_mcp_server",
        caller="gateway",
        inputs={"__OPENSEARCH_COLLECTION_ENDPOINT__": ("opensearch-collection-endpoint", NB_NOTES_GATEWAY)},
        ssm_runtime_keys=("opensearch-mcp-runtime-arn", "opensearch-mcp-runtime-id"),
        next_step="create the notes gateway (rest of 05b-deploy-notes-gateway.ipynb)",
    ),
    "lakehouse-agent": RuntimeSpec(
        project_dir="6-lakehouse-agent",
        runtime_name="lakehouse_agent",
        caller="user",
        inputs={"__GATEWAY_ARN__": ("gateway-arn", NB_CLAIMS_GATEWAY)},
        ssm_runtime_keys=("agent-runtime-arn", "agent-runtime-id"),
        extra_ssm_keys=("agent-name",),
        next_step="run the UI (08-streamlit-ui.ipynb)",
    ),
}


def fail(message: str) -> None:
    print(f"\n❌ {message}")
    sys.exit(1)


class Project:
    """Paths of one runtime's CLI project."""

    def __init__(self, selector: str):
        self.selector = selector
        self.spec = RUNTIMES[selector]
        self.root = DEPLOYMENT_DIR / self.spec.project_dir  # codeLocation "./" resolves here
        self.config_dir = self.root / "agentcore"
        self.config_path = self.config_dir / "agentcore.json"
        self.targets_path = self.config_dir / "aws-targets.json"
        self.cdk_dir = self.config_dir / "cdk"

    @property
    def name(self) -> str:
        return json.loads(self.config_path.read_text())["name"]

    def stack_name(self) -> str:
        # Matches the name resolveTargetStacks() in @aws/agentcore-cdk gives the stack
        # (cdk/bin/cdk.ts): underscores become hyphens. Checked with `agentcore build` on 1.7.0.
        return f"AgentCore-{self.name.replace('_', '-')}-{TARGET_NAME.replace('_', '-')}"

    def deployed_runtime_name(self) -> str:
        # The CDK construct names the runtime "<project>_<runtime>".
        return f"{self.name}_{self.spec.runtime_name}"


# ─────────────────────────────────────────────────────────────────────────
# 1. CLI preflight
# ─────────────────────────────────────────────────────────────────────────

CLI_CLASH_HELP = """
Two different tools install a command named `agentcore`:
  - the AgentCore CLI (npm package @aws/agentcore), which this script needs, and
  - the older Python starter toolkit, if you previously installed it,
    which installs into a Python virtual environment's bin/ directory.
This script skips any `agentcore` inside a virtual environment and uses the first
other one on PATH that reports version 1.7.0 or later (below 2.0.0). None was found.
Fix: install the CLI with `npm install -g @aws/agentcore@1.7.0` and make sure npm's
global bin directory is on PATH (`npm prefix -g` shows it; the CLI is in its bin/).
"""


def _venv_roots() -> list[Path]:
    """Virtual environments to exclude: the active one and the one running this script."""
    roots = []
    if os.environ.get("VIRTUAL_ENV"):
        roots.append(Path(os.environ["VIRTUAL_ENV"]).resolve())
    if sys.prefix != sys.base_prefix:  # this interpreter is itself a venv's Python
        roots.append(Path(sys.prefix).resolve())
    return roots


def _in_venv(path_dir: Path, roots: list[Path]) -> bool:
    """True if a PATH directory is the bin/ of a known or any other virtual environment."""
    resolved = path_dir.resolve()
    if any(resolved == root or root in resolved.parents for root in roots):
        return True
    return (path_dir.parent / "pyvenv.cfg").exists()  # any other venv's bin/ that is on PATH


def resolve_agentcore_cli() -> str:
    """Absolute path of the first non-venv `agentcore` on PATH that reports >= 1.7.0 and < 2.0.0."""
    wanted = f">= {'.'.join(map(str, CLI_MIN_VERSION))} and < {'.'.join(map(str, CLI_MAX_EXCLUSIVE))}"
    roots = _venv_roots()
    seen: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry) / "agentcore"
        if not (candidate.is_file() and os.access(candidate, os.X_OK)):
            continue
        cli = str(candidate.absolute())
        if _in_venv(Path(entry), roots):
            seen.append(f"{cli} (skipped: inside a Python virtual environment)")
            continue
        result = subprocess.run([cli, "--version"], capture_output=True, text=True, check=False)
        lines = (result.stdout or "").strip().splitlines()
        version = lines[0].strip() if lines else ""
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)  # a pre-release such as 1.8.0-preview.1 is refused
        parsed = tuple(int(p) for p in match.groups()) if match else None
        if result.returncode == 0 and parsed and CLI_MIN_VERSION <= parsed < CLI_MAX_EXCLUSIVE:
            print(f"✅ AgentCore CLI {version} at {cli}")
            if parsed[:2] > CLI_MIN_VERSION[:2]:
                print(f"⚠ tested with AgentCore CLI {CLI_TESTED}")
            return cli
        seen.append(f"{cli} (skipped: version {version or result.stderr.strip()!r}, need {wanted})")
    found = "".join(f"\n   - {s}" for s in seen) or "\n   - (no `agentcore` on PATH)"
    fail(f"No usable AgentCore CLI ({wanted}) on PATH. Found:{found}\n" + CLI_CLASH_HELP)


# ─────────────────────────────────────────────────────────────────────────
# 2-3. AWS context, role check, configuration from SSM
# ─────────────────────────────────────────────────────────────────────────


class AwsContext:
    """Region, account and SSM client from the default boto3 session."""

    def __init__(self):
        session = boto3.Session()
        self.region = session.region_name
        if not self.region:
            fail("No AWS region configured (set AWS_DEFAULT_REGION or a profile region).")
        self.session = session
        self.ssm = session.client("ssm", region_name=self.region)
        self.account_id = session.client("sts", region_name=self.region).get_caller_identity()["Account"]

    def client(self, name: str):
        return self.session.client(name, region_name=self.region)

    def get(self, key: str, produced_by: str) -> str:
        try:
            return self.ssm.get_parameter(Name=f"{SSM_PREFIX}{key}")["Parameter"]["Value"]
        except self.ssm.exceptions.ParameterNotFound:
            fail(f"SSM parameter {SSM_PREFIX}{key} not found. It is written by {produced_by}; run that step first.")


def check_role_exists(project: Project, aws: AwsContext) -> str:
    """Fail early if the execution role named in agentcore.json does not exist yet."""
    rt = json.loads(project.config_path.read_text())["runtimes"][0]
    role_name = rt["executionRoleArn"].split("/")[-1]
    iam = aws.client("iam")
    try:
        iam.get_role(RoleName=role_name)
    except iam.exceptions.NoSuchEntityException:
        fail(
            f"Execution role {role_name} not found. Create it first:\n"
            f"   python {ROLE_SCRIPT} create --role {project.selector}"
        )
    print(f"✅ Execution role {role_name} exists")
    return role_name


def current_stack_id(cfn, stack_name: str) -> str | None:
    """StackId of the live stack with this name, or None when there is none."""
    try:
        return cfn.describe_stacks(StackName=stack_name)["Stacks"][0]["StackId"]
    except cfn.exceptions.ClientError as e:
        error = e.response.get("Error", {})
        if error.get("Code") == "ValidationError" and "does not exist" in error.get("Message", ""):
            return None
        raise


def read_stack_record(ssm, stack_name: str) -> str | None:
    """Recorded StackId for this stack, or None. Only ParameterNotFound means "no record"."""
    try:
        return ssm.get_parameter(Name=f"{SSM_PREFIX}{STACK_RECORD_KEY}{stack_name}")["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None
    except Exception as err:
        fail(f"Could not read the ownership record for stack {stack_name}: {err}. Nothing was changed.")


def runtime_exists(control, runtime_name: str) -> bool:
    """True if an AgentCore runtime with this name exists in the account and Region."""
    kwargs: dict[str, str] = {}
    while True:
        page = control.list_agent_runtimes(**kwargs)
        if any(r.get("agentRuntimeName") == runtime_name for r in page.get("agentRuntimes", [])):
            return True
        if not page.get("nextToken"):
            return False
        kwargs["nextToken"] = page["nextToken"]


def check_stack_ownership(project: Project, aws: AwsContext) -> str | None:
    """Refuse to deploy into a stack or runtime this sample did not create; return the owned StackId or None."""
    name = project.stack_name()
    stack_id = current_stack_id(aws.client("cloudformation"), name)
    if stack_id is None:
        runtime = project.deployed_runtime_name()
        if runtime_exists(aws.client("bedrock-agentcore-control"), runtime):
            fail(
                f"AgentCore runtime {runtime} already exists and is not in a stack this sample created. "
                "Nothing was changed. Delete or rename that runtime, then re-run this step."
            )
        return None
    if read_stack_record(aws.ssm, name) != stack_id:
        fail(
            f"CloudFormation stack {name} already exists and this sample has no matching ownership record for it. "
            "Nothing was changed. Delete or rename that stack, then re-run this step."
        )
    print(f"✅ Stack {name} was created by this sample (ownership record matches)")
    return stack_id


def record_new_stack(project: Project, aws: AwsContext, stack_before: str | None) -> None:
    """After a deploy attempt, record the StackId of a stack this run created (even if the deploy failed)."""
    if stack_before is not None:
        return
    name = project.stack_name()
    stack_id = current_stack_id(aws.client("cloudformation"), name)
    if stack_id is not None:
        aws.ssm.put_parameter(
            Name=f"{SSM_PREFIX}{STACK_RECORD_KEY}{name}", Value=stack_id, Type="String", Overwrite=True
        )
        print(f"   ✅ Recorded ownership of stack {name}")


def authorizer(project: Project, aws: AwsContext, idp: str) -> dict:
    """customJwtAuthorizer for this runtime, from the same SSM keys the toolkit scripts read."""
    if idp == "okta":
        # Okta access tokens carry `aud`: validate by resource-server audience.
        return {
            "discoveryUrl": aws.get("okta-discovery-url", NB_IDP),
            "allowedAudience": [aws.get("okta-resource-server-audience", NB_IDP)],
        }
    # Cognito access tokens carry no `aud`: validate by client ID.
    if project.spec.caller == "user":
        # The agent is invoked by the end user, so it validates the user app client.
        pool_id = aws.get("cognito-user-pool-id", NB_IDP)
        clients = [aws.get("cognito-app-client-id", NB_IDP)]
    else:
        # The MCP runtimes are invoked by a gateway with the M2M token.
        pool_id = aws.get("cognito-user-pool-arn", NB_IDP).split("/")[-1]
        clients = [aws.get("cognito-m2m-client-id", NB_IDP)]
    return {
        "discoveryUrl": f"https://cognito-idp.{aws.region}.amazonaws.com/{pool_id}/.well-known/openid-configuration",
        "allowedClients": clients,
    }


def placeholder_values(project: Project, aws: AwsContext, idp: str) -> dict[str, str]:
    """Map each envVars placeholder in agentcore.json to its value from SSM."""
    values = {"__AWS_REGION__": aws.region, "__IDP_PROVIDER__": idp}
    for placeholder, (key, produced_by) in project.spec.inputs.items():
        values[placeholder] = aws.get(key, produced_by)
    return values


# ─────────────────────────────────────────────────────────────────────────
# 4-5. Inject, deploy, restore
# ─────────────────────────────────────────────────────────────────────────


def assert_placeholder_state(project: Project, spec: dict) -> None:
    """Refuse to inject into an agentcore.json that already holds deployment values."""
    names = [rt["name"] for rt in spec["runtimes"]]
    if names != [project.spec.runtime_name]:
        fail(f"{project.config_path} defines runtimes {names}; expected [{project.spec.runtime_name!r}].")
    rt = spec["runtimes"][0]
    problems = []
    if rt["authorizerConfiguration"]["customJwtAuthorizer"].get("discoveryUrl") != PLACEHOLDER_DISCOVERY_URL:
        problems.append("discoveryUrl")
    if f"::{PLACEHOLDER_ACCOUNT}:" not in rt.get("executionRoleArn", ""):
        problems.append("executionRoleArn")
    if problems:
        rel = project.config_path.relative_to(SAMPLE_DIR)
        fail(
            f"{rel} is not in its committed placeholder state ({', '.join(problems)}); "
            f"refusing to inject twice. Restore it with `git checkout -- {rel}`."
        )


def inject(spec: dict, jwt: dict, values: dict[str, str], account_id: str) -> dict:
    """Fill in the authorizer, role account and env vars; fail on any placeholder left over."""
    rt = spec["runtimes"][0]
    rt["authorizerConfiguration"] = {"customJwtAuthorizer": jwt}
    rt["executionRoleArn"] = rt["executionRoleArn"].replace(f"::{PLACEHOLDER_ACCOUNT}:", f"::{account_id}:")
    rt["envVars"] = [{"name": v["name"], "value": values.get(v["value"], v["value"])} for v in rt.get("envVars", [])]
    leftover = [v["name"] for v in rt["envVars"] if re.fullmatch(r"__[A-Z_]+__", v["value"])]
    if leftover:
        fail(f"Unresolved placeholders in {rt['name']}: {leftover}")
    return spec


def write_targets(project: Project, aws: AwsContext) -> None:
    """Write aws-targets.json: the single deploy target (account, region) the CLI deploys to."""
    targets = [{"name": TARGET_NAME, "account": aws.account_id, "region": aws.region}]
    project.targets_path.write_text(json.dumps(targets, indent=2) + "\n")
    print(f"✅ Wrote {project.targets_path.relative_to(SAMPLE_DIR)} for region {aws.region} (gitignored)")


def run_cli(cli: str, cwd: Path, *args: str) -> None:
    print(f"\n▶ agentcore {' '.join(args)}   (in {cwd.relative_to(SAMPLE_DIR)})")
    # No stdin: CLI 1.7.0 has no non-interactive flag, so an unexpected prompt must fail, not wait.
    result = subprocess.run([cli, *args], cwd=cwd, stdin=subprocess.DEVNULL, check=False)
    if result.returncode != 0:
        fail(f"`agentcore {' '.join(args)}` exited {result.returncode}")


def _shown(path: Path) -> str:
    """A path for messages: relative to the sample when it is inside it."""
    try:
        return str(path.relative_to(SAMPLE_DIR))
    except ValueError:
        return str(path)


def code_folder(project: Project) -> Path:
    """The runtime's code folder: what the CLI packages as the code zip, and where it looks for a Dockerfile."""
    runtime = json.loads(project.config_path.read_bytes())["runtimes"][0]
    return (project.root / runtime.get("codeLocation", "./")).resolve()


def check_no_leftover_dockerfile(project: Project) -> None:
    """Refuse to start when the runtime's code folder has a Dockerfile.

    AgentCore CLI 1.7.0 switches a runtime to a container build when its code folder has a
    Dockerfile, and rewrites agentcore.json to match. Earlier versions of this sample generated a
    Dockerfile there (git-ignored), so an upgraded checkout can still have one.
    """
    dockerfile = code_folder(project) / "Dockerfile"
    if dockerfile.exists():
        fail(
            f"{_shown(dockerfile)} is left over from an older version of this sample. This sample deploys "
            "each runtime as a code zip, and the AgentCore CLI would switch this runtime to a container build "
            "because that file exists. Remove or move it, then run this step again. Nothing was changed."
        )


def check_still_codezip(project: Project) -> None:
    """After `agentcore build`, agentcore.json must still say "build": "CodeZip"."""
    build = json.loads(project.config_path.read_bytes())["runtimes"][0].get("build")
    if build != "CodeZip":
        fail(
            f'`agentcore build` changed {_shown(project.config_path)} to "build": {json.dumps(build)}. This sample '
            "deploys each runtime as a code zip, so the deploy was not started. Look for a Dockerfile in the "
            "runtime's folder and remove or move it."
        )


def read_runtime_outputs(project: Project, aws: AwsContext) -> dict[str, str]:
    """Runtime ARN and ID from the stack outputs the CDK construct emits.

    The construct (@aws/agentcore-cdk 1.7.0) describes them as "Runtime ARN for: <name>"
    and "Runtime ID for: <name>"; the descriptions are matched rather than the
    hashed output logical IDs.
    """
    cfn = aws.client("cloudformation")
    stack = cfn.describe_stacks(StackName=project.stack_name())["Stacks"][0]
    # A stack that rolled back still has the previous runtime's outputs, so the
    # outputs alone cannot show that this deploy took effect.
    status = stack["StackStatus"]
    if status not in DEPLOYED_STACK_STATES:
        reason = stack.get("StackStatusReason", "")
        fail(
            f"Stack {project.stack_name()} is in {status}{f' ({reason})' if reason else ''}, "
            "not CREATE_COMPLETE or UPDATE_COMPLETE, so its runtime may not be the code just deployed. "
            "Check the stack's events in the CloudFormation console."
        )
    outputs = stack.get("Outputs", [])
    found: dict[str, str] = {}
    for out in outputs:
        match = re.fullmatch(r"Runtime (ARN|ID) for: (\w+)", out.get("Description", ""))
        if match and match.group(2) == project.spec.runtime_name:
            found[match.group(1).lower()] = out["OutputValue"]
    if set(found) != {"arn", "id"}:
        fail(f"Stack {project.stack_name()} outputs are missing the runtime ARN/ID for {project.spec.runtime_name}")
    return found


def ssm_writes(project: Project, runtime: dict[str, str]) -> list[tuple[str, str]]:
    """SSM (key, value) pairs to store for this runtime after deploy."""
    arn_key, id_key = project.spec.ssm_runtime_keys
    puts = [(arn_key, runtime["arn"]), (id_key, runtime["id"])]
    if "agent-name" in project.spec.extra_ssm_keys:
        puts.append(("agent-name", project.deployed_runtime_name()))
    return puts


def deploy(project: Project, cli: str) -> None:
    """Steps 2-6: check, inject, validate and deploy via the CLI, restore, store outputs in SSM."""
    aws = AwsContext()
    check_role_exists(project, aws)
    stack_before = check_stack_ownership(project, aws)
    idp = get_idp_provider(aws.ssm)
    print(f"✅ IdP: {idp} · region: {aws.region}")

    original = project.config_path.read_bytes()
    spec = json.loads(original)
    assert_placeholder_state(project, spec)
    jwt = authorizer(project, aws, idp)
    spec = inject(spec, jwt, placeholder_values(project, aws, idp), aws.account_id)
    write_targets(project, aws)

    if not (project.cdk_dir / "node_modules").is_dir():
        print("\n▶ npm ci (installing the pinned CDK dependencies)")
        subprocess.run(["npm", "ci", "--no-fund", "--no-audit"], cwd=project.cdk_dir, check=True)

    try:
        project.config_path.write_text(json.dumps(spec, indent=2) + "\n")
        # `build` validates agentcore.json and synthesizes the stack offline; it exits non-zero
        # on an invalid field (checked: bad runtimeVersion, missing entrypoint, bad discoveryUrl).
        run_cli(cli, project.root, "build")
        # The CLI rewrites agentcore.json to a container build if it finds a Dockerfile; never deploy that.
        check_still_codezip(project)
        # --yes is not passed: in 1.7.0 it only confirms removing the stack of an empty project.
        run_cli(cli, project.root, "deploy", "--target", TARGET_NAME)
    finally:
        project.config_path.write_bytes(original)  # never leave deployment values in a tracked file
        record_new_stack(project, aws, stack_before)
        print(f"\n↩️  Restored placeholders in {project.config_path.relative_to(SAMPLE_DIR)}")

    print("\n💾 Storing runtime ARN/ID in SSM Parameter Store...")
    for key, value in ssm_writes(project, read_runtime_outputs(project, aws)):
        aws.ssm.put_parameter(Name=f"{SSM_PREFIX}{key}", Value=value, Type="String", Overwrite=True)
        print(f"   ✅ {SSM_PREFIX}{key} = {value}")
    print(f"\n✅ {project.spec.runtime_name} deployed. Next: {project.spec.next_step}.")


# ─────────────────────────────────────────────────────────────────────────
# 6. Destroy
# ─────────────────────────────────────────────────────────────────────────


def destroy(project: Project, assume_yes: bool, session=None) -> int:
    """Delete the runtime's stack and SSM keys if this sample created the stack; keep the execution role.

    Returns OK (0), or LEFT (3) when the stack exists without a matching ownership record and was left in place.
    """
    session = session or boto3.Session()
    region = session.region_name
    if not region:
        fail("No AWS region configured.")
    name = project.stack_name()
    if not assume_yes:
        if not sys.stdin.isatty():
            fail("Refusing to prompt on a non-terminal stdin; re-run with --destroy --yes.")
        if input(f"Delete stack {name} in {region} and its SSM keys? (yes/no): ").strip().lower() != "yes":
            print("Cancelled.")
            return OK

    cfn = session.client("cloudformation", region_name=region)
    ssm = session.client("ssm", region_name=region)
    stack_id = current_stack_id(cfn, name)
    if stack_id is not None and read_stack_record(ssm, name) != stack_id:
        print(
            f"⚠️  Stack {name} exists but this sample has no ownership record for it, so it and its SSM keys "
            f"were left in place. If it is yours, delete it with: aws cloudformation delete-stack --stack-name {name}"
        )
        return LEFT
    print(f"🗑️  Deleting stack {name} ...")
    cfn.delete_stack(StackName=name)

    # Polled with wait_for, not the boto3 waiter, so a long delete prints progress. The states below
    # are botocore's StackDeleteComplete waiter's (data/cloudformation/2010-05-15/waiters-2.json).
    success_states = ("DELETE_COMPLETE",)
    # describe_stacks by name raises ValidationError once the stack no longer exists,
    # so the waiter counts that error as success too.
    success_errors = ("ValidationError",)
    # Copied from the waiter's failure acceptors, UPDATE_COMPLETE included.
    failure_states = (
        "DELETE_FAILED",
        "CREATE_FAILED",
        "ROLLBACK_FAILED",
        "UPDATE_ROLLBACK_IN_PROGRESS",
        "UPDATE_ROLLBACK_FAILED",
        "UPDATE_ROLLBACK_COMPLETE",
        "UPDATE_COMPLETE",
    )

    def _stack_gone():
        try:
            stack = cfn.describe_stacks(StackName=name)["Stacks"][0]
        except cfn.exceptions.ClientError as e:
            if e.response.get("Error", {}).get("Code") in success_errors:
                return True, "DELETE_COMPLETE"
            raise
        status = stack["StackStatus"]
        if status in success_states:
            return True, status
        if status in failure_states:
            raise RuntimeError(f"Stack {name} delete failed: {status} {stack.get('StackStatusReason', '')}".rstrip())
        return False, status

    # Polls every 15 s for up to 20 min (15 s x 80).
    wait_for(f"Stack {name} delete", _stack_gone, interval=15, timeout=15 * 80)
    print(f"   ✅ Stack {name} deleted")

    for key in (*project.spec.ssm_runtime_keys, *project.spec.extra_ssm_keys, f"{STACK_RECORD_KEY}{name}"):
        try:
            ssm.delete_parameter(Name=f"{SSM_PREFIX}{key}")
            print(f"   ✅ Deleted {SSM_PREFIX}{key}")
        except ssm.exceptions.ParameterNotFound:
            print(f"   ℹ️  {SSM_PREFIX}{key} already absent")

    state = project.config_dir / ".cli" / "deployed-state.json"
    if state.exists():
        state.unlink()
        print(f"   ✅ Removed local {state.relative_to(SAMPLE_DIR)}")
    print(
        "\nℹ️  The execution role is left in place. Delete it with:\n"
        f"   python {ROLE_SCRIPT} delete --role {project.selector}"
    )
    return OK


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Deploy or destroy one lakehouse AgentCore Runtime via the AgentCore CLI"
    )
    parser.add_argument("runtime", choices=sorted(RUNTIMES), help="Which runtime's CLI project to deploy or destroy")
    parser.add_argument("--destroy", action="store_true", help="Delete the runtime's CloudFormation stack and SSM keys")
    parser.add_argument("--yes", "-y", action="store_true", help="Destroy: skip the confirmation prompt")
    args = parser.parse_args(argv)
    project = Project(args.runtime)
    if args.destroy:
        return destroy(project, args.yes)
    else:
        check_no_leftover_dockerfile(project)  # first: before the CLI lookup and any AWS call
        deploy(project, resolve_agentcore_cli())
    return 0


if __name__ == "__main__":
    sys.exit(main())
