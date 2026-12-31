"""Package the voice agent (Linux arm64 wheels) and create or update it on AgentCore Runtime.

Usage:
    uv run voice/deploy_runtime.py            # build, upload, create/update, wait READY
    uv run voice/deploy_runtime.py --cleanup  # delete the runtime recorded in the receipt

Code deploy (no Docker): dependencies are resolved for aarch64-manylinux2014 / CPython 3.12
with `uv pip install --python-platform ... --target`, zipped with voice/agent/*.py and uploaded
to the artifact bucket. The runtime uses the Cognito web client's JWT authorizer, forwards the
Authorization header to the container (requestHeaderAllowlist) and reaches the Gateway with it.
A receipt with the runtime id/ARN is written to voice/runtime_receipt.json (git-ignored).
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import load_env, region, session, update_env  # noqa: E402

RUNTIME_NAME = "healthcare_voice_agent"
VOICE_DIR = Path(__file__).resolve().parent
AGENT_DIR = VOICE_DIR / "agent"
BUILD_DIR = VOICE_DIR / "build"
RECEIPT = VOICE_DIR / "runtime_receipt.json"


def build_zip() -> Path:
    pkg = BUILD_DIR / "package"
    shutil.rmtree(BUILD_DIR, ignore_errors=True)
    pkg.mkdir(parents=True)
    cmd = [
        "uv", "pip", "install", "--quiet",
        "--python-platform", "aarch64-manylinux2014",
        "--python-version", "3.12",
        "--only-binary", ":all:",
        "--target", str(pkg),
        "-r", str(AGENT_DIR / "requirements.txt"),
    ]  # fmt: skip
    print("Resolving arm64 wheels:", " ".join(cmd[3:9]))
    subprocess.run(cmd, check=True)
    for src in AGENT_DIR.glob("*.py"):
        shutil.copy(src, pkg / src.name)
    archive = BUILD_DIR / "healthcare-voice-agent.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(pkg.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                zf.write(path, path.relative_to(pkg))
    print(f"Built {archive} ({archive.stat().st_size / 1e6:.1f} MB)")
    return archive


def runtime_params(env: dict, bucket: str, key: str) -> dict:
    return {
        "agentRuntimeArtifact": {
            "codeConfiguration": {
                "code": {"s3": {"bucket": bucket, "prefix": key}},
                "runtime": "PYTHON_3_12",
                "entryPoint": ["server.py"],
            }
        },
        "roleArn": env["runtime_role_arn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "protocolConfiguration": {"serverProtocol": "HTTP"},
        "authorizerConfiguration": {
            "customJWTAuthorizer": {
                "discoveryUrl": env["cognito_discovery_url"],
                "allowedClients": [env["cognito_client_id"]],
            }
        },
        "requestHeaderConfiguration": {"requestHeaderAllowlist": ["Authorization"]},
        "environmentVariables": {"GATEWAY_URL": env["gateway_url"], "AWS_REGION": region()},
        "description": "Healthcare voice agent (Nova 2 Sonic + AgentCore Gateway with Dogwood policies)",
    }


def find_runtime(ctrl) -> str | None:
    token = None
    while True:
        page = ctrl.list_agent_runtimes(**({"nextToken": token} if token else {}))
        for rt in page.get("agentRuntimes", []):
            if rt["agentRuntimeName"] == RUNTIME_NAME:
                return rt["agentRuntimeId"]
        token = page.get("nextToken")
        if not token:
            return None


def wait_ready(ctrl, runtime_id: str) -> dict:
    for _ in range(100):
        rt = ctrl.get_agent_runtime(agentRuntimeId=runtime_id)
        if rt["status"] == "READY":
            return rt
        if "FAILED" in rt["status"]:
            raise SystemExit(f"Runtime {rt['status']}: {rt.get('failureReason')}")
        time.sleep(5)
    raise SystemExit("Runtime did not become READY")


def deploy() -> None:
    env = load_env()
    ctrl = session().client("bedrock-agentcore-control")
    archive = build_zip()
    data = archive.read_bytes()
    key = f"runtime/healthcare-voice-agent-{hashlib.sha256(data).hexdigest()[:12]}.zip"
    session().client("s3").put_object(Bucket=env["artifact_bucket"], Key=key, Body=data)
    print(f"Uploaded s3://{env['artifact_bucket']}/{key}")

    params = runtime_params(env, env["artifact_bucket"], key)
    runtime_id = find_runtime(ctrl)
    if runtime_id:
        ctrl.update_agent_runtime(agentRuntimeId=runtime_id, **params)
        print(f"Updating runtime {runtime_id}...")
    else:
        runtime_id = ctrl.create_agent_runtime(agentRuntimeName=RUNTIME_NAME, **params)["agentRuntimeId"]
        print(f"Creating runtime {runtime_id}...")
    rt = wait_ready(ctrl, runtime_id)
    receipt = {
        "runtime_id": runtime_id,
        "runtime_arn": rt["agentRuntimeArn"],
        "version": rt.get("agentRuntimeVersion"),
        "artifact": f"s3://{env['artifact_bucket']}/{key}",
    }
    RECEIPT.write_text(json.dumps(receipt, indent=2))
    update_env(runtime_id=runtime_id, runtime_arn=rt["agentRuntimeArn"])
    print(f"READY: {rt['agentRuntimeArn']} (version {receipt['version']})")


def cleanup() -> None:
    ctrl = session().client("bedrock-agentcore-control")
    runtime_id = json.loads(RECEIPT.read_text())["runtime_id"] if RECEIPT.exists() else find_runtime(ctrl)
    if not runtime_id:
        print("No runtime to delete")
        return
    ctrl.delete_agent_runtime(agentRuntimeId=runtime_id)
    RECEIPT.unlink(missing_ok=True)
    print(f"Deleted runtime {runtime_id}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cleanup", action="store_true", help="delete the runtime")
    cleanup() if parser.parse_args().cleanup else deploy()
