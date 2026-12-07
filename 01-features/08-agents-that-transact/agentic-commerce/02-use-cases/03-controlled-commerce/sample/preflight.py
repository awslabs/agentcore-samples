"""Setup step 0 (preflight) and step 7 (verify the gateway rejects unsigned calls).

`check()` stops with exit 2 and one message before setup touches AWS when: a tool version
is wrong, a cold config key changed since the last setup, there are no AWS credentials, or the
configured payment manager or payment connector does not exist or is not READY. The last check uses read-only
GetPaymentManager and GetPaymentConnector calls and never prints the ARN.
`verify_gateway_auth()` sends an unsigned MCP `tools/list` to the gateway and requires 401.
"""

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 - only runs `node --version` and `npx agentcore --version`
import sys
from dataclasses import dataclass
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from sample.errors import Fatal
from sample.state import State, changed_cold_keys

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
MIN_PYTHON = (3, 12)
MIN_NODE = (20, 12, 0)
CLI_VERSION = "1.0.3"
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class Preflight:
    account: str
    partition: str


def _version(text: str) -> tuple | None:
    m = _VERSION.search(text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def _stdout(run) -> str:
    """Call `run()` and return its stdout, or "" when it fails, times out or exits non-zero."""
    try:
        result = run()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


# In both calls below, `executable=` is the absolute path from shutil.which that runs; the fixed
# argument list's first item is only the process name. No shell.
def node_version() -> str:
    exe = shutil.which("node")
    if not exe:
        return ""
    return _stdout(
        lambda: subprocess.run(  # nosec B603 B607 - absolute path in executable=, fixed arguments
            ["node", "--version"],
            executable=exe,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            cwd=SAMPLE_ROOT,
        )
    )


def cli_version(telemetry: bool = False) -> str:
    exe = shutil.which("npx")
    if not exe:
        return ""
    env = dict(os.environ)
    if not telemetry:
        env["AGENTCORE_TELEMETRY_DISABLED"] = "1"
    return _stdout(
        lambda: subprocess.run(  # nosec B603 B607 - absolute path in executable=, fixed arguments
            ["npx", "--no-install", "agentcore", "--version"],
            executable=exe,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            cwd=SAMPLE_ROOT,
            env=env,
        )
    )


def check_versions(python_version, node_text: str, cli_text: str) -> None:
    if tuple(python_version[:2]) < MIN_PYTHON:
        raise Fatal(2, "python: 3.12 or later is required")
    node = _version(node_text)
    if node is None or node < MIN_NODE:
        raise Fatal(2, "node: Node.js 20.12 or later is required (only to run the pinned AgentCore CLI)")
    if _version(cli_text) != _version(CLI_VERSION):
        raise Fatal(
            2,
            f"agentcore CLI: version {CLI_VERSION} is required; "
            "run `npm install --no-package-lock --ignore-scripts` in the sample",
        )


def check_identity(sts) -> tuple[str, str]:
    """(account, partition) from STS. Neither is printed."""
    try:
        ident = sts.get_caller_identity()
    except (ClientError, BotoCoreError) as e:
        raise Fatal(
            2,
            f"aws credentials: sts get-caller-identity failed ({type(e).__name__}); "
            "sign in to the account you want to use",
        ) from None
    arn_parts = str(ident.get("Arn", "")).split(":")
    partition = arn_parts[1] if len(arn_parts) > 1 and arn_parts[1] else "aws"
    return str(ident["Account"]), partition


def check_cold_keys(cfg, state: State) -> None:
    recorded = state.data.get("coldValues")
    if not recorded:
        return
    changed = changed_cold_keys(recorded, cfg)
    if changed:
        raise Fatal(2, f"`{changed[0]}` changed since the last setup. Run ./cleanup.sh, then ./setup.sh")


def _client_error(e: ClientError) -> tuple[str, str | None]:
    return e.response.get("Error", {}).get("Code", "error"), e.response.get("ResponseMetadata", {}).get("RequestId")


def check_payments(control, cfg) -> str:
    """The configured manager and connector exist and are READY (read-only Get calls). Returns the connector
    type, which decides the payment provider. Exit 2 naming the config key when one is missing or not READY."""
    key = "payments.payment_manager_arn"
    try:
        manager = control.get_payment_manager(paymentManagerId=cfg.payment_manager_id)
        status = manager.get("status")
        if status != "READY":
            raise Fatal(2, f"{key}: the payment manager is {status}, not READY")
        print("payment manager: READY")
        key = "payments.payment_connector_id"
        connector = control.get_payment_connector(
            paymentManagerId=cfg.payment_manager_id, paymentConnectorId=cfg.payment_connector_id
        )
    except ClientError as e:
        code, request_id = _client_error(e)
        if code in ("ResourceNotFoundException", "AccessDeniedException", "ValidationException"):
            # A manager that does not exist also returns AccessDeniedException "Payment manager not found".
            raise Fatal(
                2,
                f"{key}: not found in this account and region, or not readable with these credentials "
                f"({code}, request {request_id}). Check the value, the region and the "
                "GetPaymentManager and GetPaymentConnector permissions (README, Prerequisites)",
            ) from None
        raise Fatal(1, f"{e.operation_name} failed: {code} (request {request_id})") from None
    except BotoCoreError as e:
        raise Fatal(1, f"payment manager check failed: {type(e).__name__}") from None
    status = connector.get("status")
    if status != "READY":
        raise Fatal(2, f"payments.payment_connector_id: the payment connector is {status}, not READY")
    kind = connector.get("type") or "unknown"
    print(f"payment connector: READY (type {kind})")
    return kind


def check(
    cfg,
    state: State,
    *,
    sts,
    control,
    node_version=node_version,
    cli_version=cli_version,
    python_version=sys.version_info,
) -> Preflight:
    """Setup step 0. Config is already validated by sample.config.load."""
    check_versions(python_version, node_version(), cli_version(cfg.cli_telemetry))
    check_cold_keys(cfg, state)
    account, partition = check_identity(sts)
    check_payments(control, cfg)
    return Preflight(account=account, partition=partition)


def _urllib3_post(url: str, body: bytes, headers: dict) -> tuple[int, str]:
    import urllib3

    http = urllib3.PoolManager(timeout=urllib3.Timeout(connect=10, read=20), retries=False)
    try:
        resp = http.request("POST", url, body=body, headers=headers, redirect=False)
    except urllib3.exceptions.HTTPError as e:
        raise OSError(type(e).__name__) from None
    return resp.status, resp.data.decode("utf-8", "replace")


def _has_tools(text: str) -> bool:
    for chunk in [text, *(line[5:] for line in text.splitlines() if line.startswith("data:"))]:
        try:
            data = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(data, dict) and (data.get("result") or {}).get("tools"):
            return True
    return False


def verify_gateway_auth(url: str, http_post=_urllib3_post) -> int:
    """An unsigned MCP tools/list must get 401 and no tools. Else exit 1."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise Fatal(1, "gateway URL is missing or not https; rerun ./setup.sh")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    try:
        status, text = http_post(url, body, headers)
    except OSError as e:
        raise Fatal(1, f"gateway check failed: {type(e).__name__}") from None
    if status != 401 or _has_tools(text):
        raise Fatal(1, f"gateway is not protected (unsigned tools/list returned HTTP {status})")
    print("gateway check: unsigned tools/list returned 401")
    return status


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    parser.add_argument("--verify-gateway-auth", action="store_true", help="check the recorded gateway URL")
    args = parser.parse_args(argv)
    try:
        if args.verify_gateway_auth:
            gateway = State(args.state).get("gateway") or {}
            verify_gateway_auth(gateway.get("url", ""))
            return 0
        parser.print_help()
        return 2
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
