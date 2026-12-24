"""
Helpers shared by the two AgentCore Runtime deployment scripts of this sample
(``deployment/4-mcp-lakehouse-server`` and ``deployment/6-lakehouse-agent``).

They deploy with plain boto3 and *direct code deployment*: the entry point and
its arm64 dependencies are zipped, uploaded to a private S3 bucket and referenced
by ``create_agent_runtime``. No Docker, ECR, CodeBuild or Starter Toolkit is used.

Ownership model
---------------
Each deploy script writes a local *receipt* (``deployment_receipt.json``, mode
0600, git-ignored) after every successful create. The matching cleanup script
deletes only what the receipt records, and only after checking that the resource
is still the one that was created (IAM RoleId, runtime name + role + creation
time, bucket tag). It never deletes by name pattern, never adopts a resource
that already exists, and refuses to run when the receipt is missing, unconfirmed
or belongs to another account.

Requirements on the machine running the scripts: ``uv`` on PATH (to download
arm64 wheels) and boto3 >= 1.43.95.
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

# Tag written on the code bucket so cleanup can prove the bucket is the one
# this deployment created.
BUCKET_TAG_KEY = "lakehouse-agent-deployment"

# Python runtime used by the Runtime and the version whose wheels are vendored.
PYTHON_RUNTIME = "PYTHON_3_13"
PYTHON_VERSION = "3.13"

# Receipt keys that exist only once the corresponding resource was really created.
_CREATED_KEYS = ("role_id", "bucket_created", "runtime_id", "ssm")

# Error codes for which a 4xx response does not prove that nothing was created.
# EntityAlreadyExists is listed because get_role showed the role did not exist, so on a
# retried CreateRole it most likely means the first attempt succeeded.
_AMBIGUOUS_CODES = {"ConflictException", "BucketAlreadyOwnedByYou", "RequestTimeout", "EntityAlreadyExists"}

# Waits between CreateAgentRuntime attempts while a new role is not yet assumable.
_ROLE_PROPAGATION_DELAYS = (5, 10, 20)


# ── Receipt ──────────────────────────────────────────────────────────────────


def _definitely_not_created(error: ClientError) -> bool:
    """True when the service answered with a definite client-side rejection."""
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 500)
    code = error.response.get("Error", {}).get("Code", "")
    return status < 500 and code not in _AMBIGUOUS_CODES


class Receipt:
    """Local record of what one deployment created. Never infer ownership from a name."""

    def __init__(self, directory, name="deployment_receipt"):
        self.path = Path(directory) / f"{name}.json"
        self.lock_path = Path(directory) / f"{name}.lock"
        self.state = {}

    @contextmanager
    def exclusive(self):
        """Allow one deploy or cleanup at a time per receipt."""
        try:
            self.lock_path.touch(exist_ok=False)
        except FileExistsError:
            raise SystemExit(
                f"Another deploy or cleanup is running, or a previous run was interrupted. "
                f"Check {self.lock_path.name} before retrying."
            ) from None
        try:
            yield
        finally:
            self.lock_path.unlink(missing_ok=True)

    def reserve(self, state):
        """Create the receipt; refuse if one exists so a deployment is never overwritten."""
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise SystemExit(
                f"{self.path.name} already exists, so a previous deployment was not cleaned up. "
                "Run the matching cleanup script first."
            ) from None
        with os.fdopen(descriptor, "w") as stream:
            json.dump(state, stream, indent=2)
        self.state = state

    def load(self):
        self.state = json.loads(self.path.read_text())
        return self.state

    def save(self):
        # A reader sees the old or the new receipt, never a half-written one.
        with tempfile.NamedTemporaryFile(
            "w", dir=self.path.parent, prefix=f".{self.path.stem}.", suffix=".tmp", delete=False
        ) as stream:
            json.dump(self.state, stream, indent=2)
        os.replace(stream.name, self.path)

    def remove(self):
        self.path.unlink(missing_ok=True)

    def holds_resources(self):
        """True if anything was created, or a create is unconfirmed."""
        return bool(self.state.get("pending")) or any(key in self.state for key in _CREATED_KEYS)

    def discard_if_empty(self):
        """Drop the receipt when a run failed before creating anything."""
        if not self.holds_resources():
            self.remove()

    @contextmanager
    def creating(self, resource):
        """Mark a create as pending until the response is in the receipt.

        If AWS may have accepted the create but the client never saw the answer
        (timeout, 5xx), there is no trustworthy receipt, so the pending marker
        stays and cleanup refuses to guess. A definite rejection (for example
        AccessDenied) clears the marker because nothing was created.
        """
        self.state["pending"] = resource
        self.save()
        try:
            yield
        except ClientError as error:
            if _definitely_not_created(error):
                del self.state["pending"]
                self.save()
            raise
        del self.state["pending"]
        self.save()


# ── Pre-checks ───────────────────────────────────────────────────────────────


def refuse_existing_runtime(control, ssm, *, runtime_name, runtime_id_parameter):
    """Stop before creating anything if a runtime of this sample already exists.

    That includes deployments made with the retired Starter Toolkit, which this
    script must neither adopt nor replace.
    """
    try:
        runtime_id = ssm.get_parameter(Name=runtime_id_parameter)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        runtime_id = None
    if runtime_id:
        try:
            control.get_agent_runtime(agentRuntimeId=runtime_id)
        except control.exceptions.ResourceNotFoundException:
            pass  # stale parameter from a deleted runtime; it is overwritten after the new create
        else:
            raise SystemExit(
                f"SSM parameter {runtime_id_parameter} points to a runtime that still exists. "
                "Remove that deployment first (see 'Existing deployments' in deployment/README.md)."
            )
    for page in control.get_paginator("list_agent_runtimes").paginate():
        if any(item["agentRuntimeName"] == runtime_name for item in page["agentRuntimes"]):
            raise SystemExit(
                f"A runtime named '{runtime_name}' already exists in this account and Region. "
                "It was not created by this deployment, so it is left untouched. "
                "Remove it first (see 'Existing deployments' in deployment/README.md)."
            )


# ── IAM role ─────────────────────────────────────────────────────────────────


def create_execution_role(iam, receipt, *, role_name, description, trust_policy, policy_name, policy):
    """Create the execution role, refusing to adopt or modify a role that already exists."""
    try:
        iam.get_role(RoleName=role_name)
    except iam.exceptions.NoSuchEntityException:
        pass
    else:
        raise SystemExit(
            f"IAM role {role_name} already exists. It was not created by this deployment, "
            "so it is left untouched. Remove it first (see 'Existing deployments' in deployment/README.md)."
        )

    with receipt.creating("IAM role"):
        role = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description=description,
        )["Role"]
        # RoleId changes if the role is re-created, so it identifies *this* role.
        receipt.state.update(role_name=role_name, role_arn=role["Arn"], role_id=role["RoleId"])
    iam.put_role_policy(RoleName=role_name, PolicyName=policy_name, PolicyDocument=json.dumps(policy))
    print(f"✅ Created IAM role: {role_name}")
    print("   Waiting 10s for IAM propagation...")
    time.sleep(10)
    return role["Arn"]


# ── Deployment package ───────────────────────────────────────────────────────


@contextmanager
def build_package(*, source_dir, source_files, requirements_file):
    """Yield the path of a zip with arm64 dependencies and the entry point at its root.

    AgentCore Runtime runs on arm64 (Graviton), so wheels are downloaded for
    aarch64-manylinux2014 and Python 3.13 whatever the local platform is. The
    build happens in a temporary directory that is removed afterwards.
    """
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is required to build the arm64 package: https://docs.astral.sh/uv/")

    with tempfile.TemporaryDirectory(prefix="lakehouse-package-") as work:
        package_dir = Path(work) / "package"
        print("   Installing arm64 dependencies with uv...")
        subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--quiet",
                "--python-platform",
                "aarch64-manylinux2014",
                "--python-version",
                PYTHON_VERSION,
                "--only-binary",
                ":all:",
                "--target",
                str(package_dir),
                "-r",
                str(Path(requirements_file).resolve()),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        for name in source_files:
            shutil.copy(Path(source_dir) / name, package_dir / name)

        zip_path = Path(work) / "code.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(package_dir.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                    continue
                if path.name == ".lock" and path.parent == package_dir:
                    continue  # uv's own lock file for --target
                entry = zipfile.ZipInfo.from_file(path, path.relative_to(package_dir).as_posix())
                # Make every file readable by the runtime user regardless of the local umask.
                entry.external_attr = ((path.stat().st_mode & 0o777) | 0o444) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                with path.open("rb") as source:
                    archive.writestr(entry, source.read())
        print(f"   Package: {zip_path.stat().st_size / (1024 * 1024):.1f} MB")
        yield zip_path


# ── S3 code bucket ───────────────────────────────────────────────────────────


def create_code_bucket(s3, receipt):
    """Create the private bucket that holds this deployment's code zip."""
    state = receipt.state
    arguments = {"Bucket": state["bucket"]}
    if state["region"] != "us-east-1":
        arguments["CreateBucketConfiguration"] = {"LocationConstraint": state["region"]}
    with receipt.creating("S3 bucket"):
        s3.create_bucket(**arguments)
        state["bucket_created"] = True
    owner = {"Bucket": state["bucket"], "ExpectedBucketOwner": state["account_id"]}
    s3.put_public_access_block(
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
        **owner,
    )
    s3.put_bucket_tagging(
        Tagging={"TagSet": [{"Key": BUCKET_TAG_KEY, "Value": state["deployment_id"]}]},
        **owner,
    )
    print("✅ Created private S3 bucket for the code package")


def upload_package(s3, receipt, zip_path):
    state = receipt.state
    with Path(zip_path).open("rb") as package, receipt.creating("code ZIP"):
        response = s3.put_object(
            Bucket=state["bucket"],
            Key=state["key"],
            Body=package,
            ExpectedBucketOwner=state["account_id"],
        )
        state["etag"] = response["ETag"]
        if "VersionId" in response:
            state["version_id"] = response["VersionId"]
    print("✅ Uploaded code package")


# ── AgentCore Runtime ────────────────────────────────────────────────────────


def create_runtime(control, receipt, *, description, entry_point, protocol=None, environment=None, **optional):
    """Create the Runtime from the uploaded zip and wait until it is READY.

    ``optional`` may carry ``authorizerConfiguration`` and
    ``requestHeaderConfiguration``. Omitting ``protocolConfiguration`` selects the HTTP protocol.
    """
    state = receipt.state
    code = {"bucket": state["bucket"], "prefix": state["key"]}
    if "version_id" in state:
        code["versionId"] = state["version_id"]
    arguments = {
        "agentRuntimeName": state["runtime_name"],
        "agentRuntimeArtifact": {
            "codeConfiguration": {"code": {"s3": code}, "runtime": PYTHON_RUNTIME, "entryPoint": [entry_point]}
        },
        "roleArn": state["role_arn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "description": description,
        **optional,
    }
    if protocol:
        arguments["protocolConfiguration"] = {"serverProtocol": protocol}
    if environment:
        arguments["environmentVariables"] = environment

    # One token for every attempt, so a retry can never create a second runtime.
    arguments["clientToken"] = str(uuid.uuid4())
    with receipt.creating("AgentCore Runtime"):
        for delay in (*_ROLE_PROPAGATION_DELAYS, None):
            try:
                response = control.create_agent_runtime(**arguments)
                break
            except ClientError as error:
                if delay is None or not _role_not_yet_assumable(error):
                    raise
                print(f"   The new IAM role is not assumable yet; retrying in {delay}s...")
                time.sleep(delay)
        state.update(runtime_id=response["agentRuntimeId"], runtime_arn=response["agentRuntimeArn"])
    print(f"✅ Runtime created: {state['runtime_id']}")

    runtime = _wait_for_status(
        lambda: control.get_agent_runtime(agentRuntimeId=state["runtime_id"]), "Runtime", timeout=900
    )
    state["runtime_created_at"] = runtime["createdAt"].isoformat()
    receipt.save()
    _wait_for_default_endpoint(control, state["runtime_id"])
    return state["runtime_arn"], state["runtime_id"]


def _role_not_yet_assumable(error: ClientError) -> bool:
    """True for the ValidationException returned while a new role has not propagated in IAM."""
    details = error.response.get("Error", {})
    message = details.get("Message", "").lower()
    return details.get("Code") == "ValidationException" and (
        "role validation failed" in message or "cannot be assumed" in message
    )


def _wait_for_status(get, label, timeout):
    deadline = time.time() + timeout
    while True:
        resource = get()
        status = resource["status"]
        print(f"   {label} status: {status}")
        if status == "READY":
            return resource
        if status.endswith("FAILED"):
            raise RuntimeError(
                f"{label} reached {status}: {resource.get('failureReason', 'no reason reported')}. "
                "Run the cleanup script to remove what was created."
            )
        if time.time() > deadline:
            raise TimeoutError(f"{label} is still {status} after {timeout}s. Run the cleanup script to remove it.")
        time.sleep(15)


def _wait_for_default_endpoint(control, runtime_id, timeout=300):
    """AgentCore creates the DEFAULT endpoint with the Runtime; invocations use it."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        endpoints = control.list_agent_runtime_endpoints(agentRuntimeId=runtime_id).get("runtimeEndpoints", [])
        endpoint = next((item for item in endpoints if item["name"] == "DEFAULT"), None)
        if endpoint and endpoint["status"] == "READY":
            print("✅ DEFAULT endpoint is READY")
            return
        if endpoint and endpoint["status"].endswith("FAILED"):
            raise RuntimeError(f"DEFAULT endpoint reached {endpoint['status']}. Run the cleanup script.")
        time.sleep(10)
    print("⚠️  DEFAULT endpoint is not READY yet; check the Runtime in the console before invoking it.")


def store_parameters(ssm, receipt, parameters):
    """Write SSM parameters and record exactly what was written for cleanup."""
    for name, (value, description) in parameters.items():
        ssm.put_parameter(Name=name, Value=value, Description=description, Type="String", Overwrite=True)
        receipt.state.setdefault("ssm", {})[name] = value
        receipt.save()
        print(f"✅ Stored SSM parameter: {name}")


# ── Cleanup ──────────────────────────────────────────────────────────────────


def _remove_runtime(control, state, receipt):
    missing = control.exceptions.ResourceNotFoundException
    try:
        runtime = control.get_agent_runtime(agentRuntimeId=state["runtime_id"])
    except missing:
        print("⏭️  Runtime already gone")
    else:
        created_at = runtime["createdAt"].isoformat()
        if (
            runtime["agentRuntimeName"] != state["runtime_name"]
            or runtime["roleArn"] != state["role_arn"]
            or created_at != state.get("runtime_created_at", created_at)
        ):
            raise RuntimeError("Refusing cleanup: the runtime is not the one created by this deployment.")
        if runtime["status"] != "DELETING":
            control.delete_agent_runtime(agentRuntimeId=state["runtime_id"])
        deadline = time.time() + 600
        while time.time() < deadline:
            try:
                status = control.get_agent_runtime(agentRuntimeId=state["runtime_id"])["status"]
            except missing:
                break
            if status == "DELETE_FAILED":
                raise RuntimeError("Service reported DELETE_FAILED for the runtime; keeping the receipt.")
            time.sleep(5)
        else:
            raise TimeoutError("Runtime deletion is not confirmed. Run cleanup again with the same receipt.")
        print("✅ Deleted runtime")
    for key in ("runtime_id", "runtime_arn", "runtime_created_at"):
        state.pop(key, None)
    receipt.save()


def _remove_bucket(s3, state, receipt):
    bucket, owner = state["bucket"], state["account_id"]
    try:
        tags = s3.get_bucket_tagging(Bucket=bucket, ExpectedBucketOwner=owner)["TagSet"]
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code == "NoSuchBucket":
            tags = None
        elif code == "NoSuchTagSet":
            tags = []  # the deploy created the bucket but stopped before tagging it
        else:
            raise
    if tags is None:
        print("⏭️  Code bucket already gone")
    else:
        # The receipt records that this run created the bucket and ExpectedBucketOwner pins the
        # account, so a missing tag is accepted; a tag naming another deployment is not.
        tag = {t["Key"]: t["Value"] for t in tags}.get(BUCKET_TAG_KEY)
        if tag is not None and tag != state["deployment_id"]:
            raise RuntimeError("Refusing cleanup: the bucket is tagged as created by another deployment.")
        if "etag" in state:
            arguments = {"Bucket": bucket, "Key": state["key"], "ExpectedBucketOwner": owner}
            if "version_id" in state:
                arguments["VersionId"] = state["version_id"]
            s3.delete_object(**arguments)
        # Not emptied here: if anything else is in the bucket, delete_bucket fails and nothing is lost.
        s3.delete_bucket(Bucket=bucket, ExpectedBucketOwner=owner)
        print("✅ Deleted code bucket")
    for key in ("bucket_created", "etag", "version_id"):
        state.pop(key, None)
    receipt.save()


def _remove_parameters(ssm, state, receipt, keep):
    for name, value in list(state.get("ssm", {}).items()):
        if keep:
            print(f"⏭️  Keeping SSM parameter {name} (--keep-ssm)")
        else:
            try:
                current = ssm.get_parameter(Name=name)["Parameter"]["Value"]
            except ssm.exceptions.ParameterNotFound:
                current = None
            if current == value:
                ssm.delete_parameter(Name=name)
                print(f"✅ Deleted SSM parameter {name}")
            elif current is not None:
                print(f"⏭️  SSM parameter {name} was changed after deployment; left in place")
        del state["ssm"][name]
        receipt.save()


def _remove_role(iam, state, receipt):
    name = state["role_name"]
    try:
        if iam.get_role(RoleName=name)["Role"]["RoleId"] != state["role_id"]:
            raise RuntimeError(f"Refusing cleanup: {name} is not the role created by this deployment.")
        policies = iam.list_role_policies(RoleName=name)
        attached = iam.list_attached_role_policies(RoleName=name)
        if (
            policies.get("IsTruncated")
            or set(policies["PolicyNames"]) - {state["role_policy"]}
            or attached["AttachedPolicies"]
        ):
            raise RuntimeError(f"Refusing to remove {name}: it has policies this deployment did not add.")
        if state["role_policy"] in policies["PolicyNames"]:
            iam.delete_role_policy(RoleName=name, PolicyName=state["role_policy"])
        iam.delete_role(RoleName=name)
        print(f"✅ Deleted IAM role {name}")
    except iam.exceptions.NoSuchEntityException:
        print("⏭️  IAM role already gone")
    for key in ("role_name", "role_arn", "role_id"):
        state.pop(key, None)
    receipt.save()


def cleanup_deployment(get_session, receipt, *, role_name, ssm_names, keep_ssm=False):
    """Delete what the receipt says this deployment created, after ownership checks.

    ``role_name`` and ``ssm_names`` are the names the calling step creates; a receipt
    that records any other name is refused. ``get_session`` is called only once a
    usable receipt has been found.
    """
    with receipt.exclusive():
        if not receipt.path.exists():
            raise SystemExit(
                f"No {receipt.path.name} here, so ownership of any existing resources cannot be proven "
                "and nothing was deleted. For deployments created with the retired Starter Toolkit, "
                "follow 'Existing deployments' in deployment/README.md."
            )
        state = receipt.load()
        if state.get("pending"):
            raise SystemExit(
                f"A create of '{state['pending']}' was not confirmed, so it is unknown what exists. "
                "Nothing was deleted. See 'Recovering from an interrupted deploy' in deployment/README.md."
            )
        if not receipt.holds_resources():
            receipt.remove()
            print("Nothing was created by this deployment; removed the empty receipt.")
            return
        unexpected = [name for name in state.get("ssm", {}) if name not in ssm_names]
        if state.get("role_name", role_name) != role_name or unexpected:
            raise SystemExit("The receipt names resources this step does not create; nothing was deleted.")
        region = state["region"]
        session = get_session()
        print(f"🧹 Cleaning up the deployment recorded in {receipt.path.name} (Region {region})")
        if session.client("sts").get_caller_identity()["Account"] != state["account_id"]:
            raise SystemExit("Wrong AWS account for this receipt; nothing was deleted.")

        # Dependents first, the IAM role last. A failure on one resource does not stop the
        # others; whatever is left stays in the receipt so cleanup can be run again.
        left = []

        def attempt(label, remove, *args):
            try:
                remove(*args)
            except (BotoCoreError, ClientError, RuntimeError, TimeoutError) as error:
                print(f"❌ {label} was not removed: {error}")
                left.append(label)

        if "runtime_id" in state:
            attempt(
                "AgentCore Runtime",
                _remove_runtime,
                session.client("bedrock-agentcore-control", region_name=region),
                state,
                receipt,
            )
        if "runtime_id" in state:
            # _remove_runtime clears runtime_id only once the Runtime is confirmed gone. Until then
            # keep everything it depends on (code package, SSM pointers, role) and the receipt, so
            # cleanup can be run again; the Runtime ownership check also needs the role ARN.
            kept = [
                label
                for label, recorded in (
                    ("S3 code bucket", state.get("bucket_created")),
                    ("SSM parameters", state.get("ssm")),
                    ("IAM role", "role_id" in state),
                )
                if recorded
            ]
            if kept:
                print(f"⏭️  Keeping {', '.join(kept)} while the runtime still exists")
                left.extend(kept)
        else:
            if state.get("bucket_created"):
                attempt("S3 code bucket", _remove_bucket, session.client("s3", region_name=region), state, receipt)
            if state.get("ssm"):
                attempt(
                    "SSM parameters",
                    _remove_parameters,
                    session.client("ssm", region_name=region),
                    state,
                    receipt,
                    keep_ssm,
                )
            if "role_id" in state:
                attempt("IAM role", _remove_role, session.client("iam", region_name=region), state, receipt)
        if left:
            raise SystemExit(
                f"Cleanup incomplete; still recorded in {receipt.path.name}: {', '.join(left)}. "
                "Fix the cause above and run cleanup again."
            )
        receipt.remove()
        print("✨ Cleanup complete. Runtime log groups (/aws/bedrock-agentcore/runtimes/*) are not deleted.")
