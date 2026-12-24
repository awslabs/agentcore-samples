"""Deploy: CloudFormation stack -> container images and code zip -> three AgentCore runtimes.

    python infra/deploy.py                        # everything (re-running updates what changed)
    python infra/deploy.py --only x86-zip         # one variant

The same agent is deployed three ways, so the only differences are the architecture and the artifact:

    x86-container   X86_64   container image built for linux/amd64
    x86-zip         X86_64   code zip on the managed PYTHON_3_13 runtime, dependencies for x86_64
    arm-container   ARM64    container image built for linux/arm64: the baseline, where the x86-only tool can't run

The architecture is the runtime's cpuConfigurations (boto3 1.44.15 or later). It needs platform version V2 and
can't be changed after the runtime is created.
"""

import argparse
import base64
import hashlib
import secrets
import subprocess
import sys
import time

from botocore.exceptions import ClientError, WaiterError
from config import (
    FOUNDATION_MODEL_ID,
    MODEL_ID,
    NAME,
    REGION,
    ROOT,
    STACK_NAME,
    architecture,
    client,
    die,
    load_state,
    log,
    save_state,
    stack_outputs,
)

VARIANTS = {
    "x86-container": {"architecture": "X86_64", "artifact": "container", "platform": "linux/amd64"},
    "x86-zip": {"architecture": "X86_64", "artifact": "zip", "zip_arch": "x86_64"},
    "arm-container": {"architecture": "ARM64", "artifact": "container", "platform": "linux/arm64"},
}
SOURCES = [
    ROOT / "agent" / "app.py",
    ROOT / "agent" / "requirements.txt",
    ROOT / "agent" / "Dockerfile",
    ROOT / "x86-tool" / "bin" / "ratecalc",
    ROOT / "x86-tool" / "sample-leases.csv",
]


def content_hash(extra: str) -> str:
    h = hashlib.sha256(extra.encode())
    for p in SOURCES:
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:12]


def deploy_stack() -> dict:
    cfn = client("cloudformation")
    params = {"Name": NAME, "ModelId": MODEL_ID, "FoundationModelId": FOUNDATION_MODEL_ID}
    args = {
        "StackName": STACK_NAME,
        "TemplateBody": (ROOT / "infra" / "cfn.yaml").read_text(),
        "Capabilities": ["CAPABILITY_IAM"],
        "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()],
    }
    try:
        status = cfn.describe_stacks(StackName=STACK_NAME)["Stacks"][0]["StackStatus"]
    except cfn.exceptions.ClientError:
        status = None
    if status == "ROLLBACK_COMPLETE":
        die(f"stack {STACK_NAME} is ROLLBACK_COMPLETE (a failed create): run infra/cleanup.py --yes, then deploy again")
    try:
        if status:
            cfn.update_stack(**args)
            waiter = "stack_update_complete"
        else:
            cfn.create_stack(**args, OnFailure="ROLLBACK")
            waiter = "stack_create_complete"
        log(f"1/3 stack {STACK_NAME}: {'updating' if status else 'creating'}")
        cfn.get_waiter(waiter).wait(StackName=STACK_NAME, WaiterConfig={"Delay": 10, "MaxAttempts": 180})
    except cfn.exceptions.ClientError as e:
        if "No updates are to be performed" not in str(e):
            raise
    except WaiterError:
        die(f"stack {STACK_NAME} failed:\n  " + "\n  ".join(stack_failures(cfn)))
    log("1/3 stack ready")
    return stack_outputs()


def stack_failures(cfn) -> list[str]:
    """Why the stack failed: resource failures, and the validation errors CloudFormation reports before creating
    anything (for example a bucket or repository name that another stack already uses)."""
    reasons = [
        f"{e['LogicalResourceId']}: {e.get('ResourceStatusReason', '')}"
        for e in cfn.describe_stack_events(StackName=STACK_NAME)["StackEvents"]
        if e["ResourceStatus"].endswith("FAILED") and e["LogicalResourceId"] != STACK_NAME
    ]
    try:  # DescribeEvents carries the validation errors; older SDKs don't have it
        for e in cfn.describe_events(StackName=STACK_NAME).get("OperationEvents", []):
            if e.get("EventType") == "VALIDATION_ERROR":
                reasons.append(f"{e['LogicalResourceId']}: {e.get('ValidationStatusReason', '')}")
    except (AttributeError, ClientError):
        pass
    return reasons or ["see the stack's events in the CloudFormation console"]


def build_image(repo_uri: str, platform: str) -> str:
    tag = f"{platform.split('/')[1]}-{content_hash(platform)}"
    uri = f"{repo_uri}:{tag}"
    ecr = client("ecr")
    try:
        ecr.describe_images(repositoryName=repo_uri.split("/", 1)[1], imageIds=[{"imageTag": tag}])
        log(f"2/3 image {tag}: already pushed")
        return uri
    except ecr.exceptions.ImageNotFoundException:
        pass
    log(f"2/3 image {tag}: building {platform}")
    token = ecr.get_authorization_token()["authorizationData"][0]["authorizationToken"]
    user, password = base64.b64decode(token).decode().split(":", 1)
    subprocess.run(
        ["docker", "login", "--username", user, "--password-stdin", repo_uri.split("/", 1)[0]],
        input=password,
        text=True,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["docker", "buildx", "build", "--platform", platform, "--provenance=false", "-t", uri,
         "-f", str(ROOT / "agent" / "Dockerfile"), "--push", str(ROOT)],
        check=True,
    )  # fmt: skip
    return uri


def build_zip(bucket: str, arch: str) -> dict:
    key = f"agents/agent-{arch}-{content_hash(arch)}.zip"
    s3 = client("s3")
    try:
        s3.head_object(Bucket=bucket, Key=key)
        log(f"2/3 zip {key}: already uploaded")
    except s3.exceptions.ClientError:
        log(f"2/3 zip {key}: packaging for {arch}")
        subprocess.run([sys.executable, str(ROOT / "agent" / "package_zip.py"), "--arch", arch], check=True)
        s3.upload_file(str(ROOT / "build" / f"agent-{arch}.zip"), bucket, key)
    return {
        "codeConfiguration": {
            "code": {"s3": {"bucket": bucket, "prefix": key}},
            "entryPoint": ["app.py"],
            "runtime": "PYTHON_3_13",
        }
    }


def with_role_retry(call, attempts: int = 12, delay: int = 10):
    """A just-created execution role takes a while to become assumable everywhere (IAM is eventually
    consistent), and until then the control plane answers "Role validation failed". Retry that error only."""
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except ClientError as e:
            if "Role validation failed" not in str(e) or attempt == attempts:
                raise
            log(f"3/3 the execution role isn't assumable yet (IAM propagation), retrying in {delay}s")
            time.sleep(delay)


def deploy_runtime(variant: str, spec: dict, outputs: dict, artifact: dict, state: dict) -> None:
    ctl = client("bedrock-agentcore-control")
    # Runtime names can't be reused right after a delete, so each one gets a random suffix, kept in the state.
    names = state.setdefault("runtime_names", {})
    name = names.setdefault(variant, f"ratecalc_{variant.replace('-', '_')}_{secrets.token_hex(3)}")
    common = {
        "agentRuntimeArtifact": artifact,
        "roleArn": outputs["AgentExecutionRoleArn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "environmentVariables": {"MODEL_ID": MODEL_ID, "AWS_REGION": REGION},
    }
    existing = state.setdefault("runtimes", {}).get(variant)
    if existing:
        # The architecture is fixed at create; an update sends the same one.
        log(f"3/3 {variant}: updating {existing['id']}")
        with_role_retry(lambda: ctl.update_agent_runtime(agentRuntimeId=existing["id"], **common))
        rid = existing["id"]
    else:
        log(f"3/3 {variant}: creating {name} ({spec['architecture']}, {spec['artifact']})")
        rid = with_role_retry(
            lambda: ctl.create_agent_runtime(
                agentRuntimeName=name,
                platformVersion="V2",  # X86_64 needs V2
                cpuConfigurations=[{"architecture": spec["architecture"]}],
                **common,
            )
        )["agentRuntimeId"]
    t0 = time.time()
    while (rt := ctl.get_agent_runtime(agentRuntimeId=rid))["status"] != "READY":
        if rt["status"].endswith("FAILED"):
            die(f"{variant}: {rt['status']} -- {rt.get('failureReason', '')}")
        time.sleep(15)
    arch = architecture(rt)
    log(f"3/3 {variant}: READY in {time.time() - t0:.0f}s, architecture {arch}")
    state["runtimes"][variant] = {"id": rid, "arn": rt["agentRuntimeArn"], "name": name, "architecture": arch}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", choices=list(VARIANTS), action="append", help="deploy only these variants")
    a = ap.parse_args()
    if not (ROOT / "x86-tool" / "bin" / "ratecalc").exists():
        die("x86-tool/bin/ratecalc is missing -- run `make -C x86-tool` first")
    log(f"region {REGION}, AgentCore control plane {client('bedrock-agentcore-control').meta.endpoint_url}")
    state = load_state()
    outputs = deploy_stack()
    state["outputs"] = outputs
    save_state(state)
    for variant in a.only or VARIANTS:
        spec = VARIANTS[variant]
        if spec["artifact"] == "container":
            uri = build_image(outputs["RepositoryUri"], spec["platform"])
            artifact = {"containerConfiguration": {"containerUri": uri}}
        else:
            artifact = build_zip(outputs["ArtifactBucketName"], spec["zip_arch"])
        deploy_runtime(variant, spec, outputs, artifact, state)
        save_state(state)
    log("done. next: python infra/check.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
