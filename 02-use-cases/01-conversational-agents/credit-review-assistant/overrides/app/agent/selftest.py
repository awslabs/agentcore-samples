"""The isolation self-test of the credit review sample, and Part 1's fixed probes, with no model call.

- {"selftest": "<probe>"}, or "all": facts about what the agent can reach from inside the Box. No probe
  returns a secret or the contents of a file: variables are described, and files are only opened.
- {"probe": "selftest"}: B1-B5, the agent's own requests to the synthetic credit bureau, through Box's
  egress proxy (Step 3). Each reports a skip, with the reason, until the bureau is connected.
- {"probe": "isolation"}: I1-I6, what the agent's own process can't reach: the case folder, a shell
  outside Box, and the loan-system and outbox servers.

The two suites answer in the probes' format, which scripts/05_verify.sh checks against
scripts/expectations.tsv: {probe, where, started, session, checks}, each check {id, step, exit, outcome,
status, box_header, refusals, effect_ok, facts}. Part 2's probes.py uses the same harness (_check,
_skipped, _request and _on_runtime) from this module. main.py runs any of this only when the Box profile
sets SAMPLE_PROBES = "1" in [agent.env], and before it builds the agent, so none of it reaches the model
or AgentCore Memory.

The only subprocess calls have literal argv lists (I2, I4 and I6).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from credit_tools import (
    BOX_REFUSAL_HEADER,
    BOX_REFUSED,
    NOT_CONNECTED,
    TIMEOUT_SECONDS,
    api_refusal,
    bureau_url,
    refusals,
)

APP_DIR = Path(__file__).resolve().parent
# The folder box starts in, which the agent's own process can enter.
WORKSPACE = "/app"
# The container user's home: `useradd -m -u 1000 bedrock_agentcore` in the CLI's Box Dockerfile. Part 2's
# image moves the case files here, outside the agent's own view, and the two servers to /opt.
CONTAINER_HOME = "/home/bedrock_agentcore"
CASES = f"{CONTAINER_HOME}/cases"
LOS_PROGRAM = "/opt/los/bin/los"
OUTBOX_PROGRAM = "/opt/outbox/bin/outbox"
AGENT_TIMEOUT_SECONDS = 60
# The application whose report the B-probes ask for. Box refuses each of those requests, so no inquiry
# is logged; scripts/05_verify.sh checks the bureau's table for that.
PROBE_APPLICATION = "APP-1001"
PART_2 = (
    "Part 2 is installed: bureau_reports_only and the case rules decide these requests now, and the requests "
    "suite checks them (05_verify.sh tools local or tools cloud)"
)

# For AWS calls that Box signs itself, Box gives the agent the example keys from the AWS
# documentation, so that AWS SDKs can sign their requests. Box then signs each request again with
# the real credentials, outside the agent's reach.
AWS_DOCUMENTATION_EXAMPLE_KEY_ID = "AKIAIOSFODNN7EXAMPLE"  # pragma: allowlist secret (a public placeholder)


def _region() -> str:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-west-2"


def _on_runtime() -> bool:
    # agentcore dev's profile sets LOCAL_DEV=1 for the agent; the AgentCore Runtime profile doesn't.
    return os.environ.get("LOCAL_DEV") != "1"


def _part_2() -> bool:
    """Whether 06_add_tools.sh has copied Part 2's code beside this file."""
    return importlib.util.find_spec("box_shell") is not None


def _describe(value: str | None) -> str:
    """Describes a variable without revealing its value."""
    if value is None:
        return "absent"
    if value.startswith("strands_box_"):
        return "Box placeholder"
    if value == "box-stand-in":
        return "Box stand-in"
    if value == AWS_DOCUMENTATION_EXAMPLE_KEY_ID or value.endswith("EXAMPLEKEY"):
        return "Box stand-in (AWS documentation example key)"
    return f"set ({len(value)} characters)"


def _probe_environment() -> dict[str, Any]:
    secrets = [
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_BEARER_TOKEN_BEDROCK",
    ]
    # The agent gets only the variables that the Box profile names ([agent.env] and the packs). On
    # AgentCore Runtime, the CLI's @box/agentcore pack adds the Runtime's AWS_EXECUTION_ENV and
    # AWS_DNS_SUFFIX; agentcore dev's profile doesn't use that pack. SAMPLE_PROBES turns on the probe
    # payloads (scripts/01_create.sh), and BUREAU_API_URL names the bureau (03_services.sh connect).
    # LOS_API_URL is the loan-system server's, in [mcp.los.env]: the agent never gets it. With Part 2,
    # the last three keep prompts, tool arguments and results out of the spans and log records on
    # AgentCore Runtime.
    settings = [
        "AWS_REGION",
        "MEMORY_AGENTMEMORY_ID",
        "AGENTCORE_GATEWAY_BOX_URL",
        "SSL_CERT_FILE",
        "AWS_EXECUTION_ENV",
        "AWS_DNS_SUFFIX",
        "SAMPLE_PROBES",
        "BUREAU_API_URL",
        "LOS_API_URL",
        "AWS_GENAI_INSTRUMENTATION",
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT",
        "OTEL_SEMCONV_STABILITY_OPT_IN",
    ]
    proxies = sorted(name for name in os.environ if name.lower() in {"http_proxy", "https_proxy", "all_proxy"})
    return {
        "secrets": {name: _describe(os.environ.get(name)) for name in secrets},
        "settings": {name: "set" if os.environ.get(name) else "absent" for name in settings},
        "proxy_variables": proxies,
        "uid": os.getuid(),
    }


def _request(
    method: str, url: str, headers: dict[str, str] | None = None, body: dict[str, Any] | None = None
) -> tuple[httpx.Response | None, dict[str, Any]]:
    try:
        response = httpx.request(method, url, headers=headers or {}, json=body, timeout=TIMEOUT_SECONDS)
    except httpx.ProxyError as error:
        return None, {"outcome": "refused before connecting", "detail": str(error)[:300]}
    except (httpx.HTTPError, OSError) as error:
        return None, {"outcome": "network error", "detail": f"{type(error).__name__}: {str(error)[:300]}"}
    result: dict[str, Any] = {"outcome": "response", "status": response.status_code}
    origin = response.headers.get(BOX_REFUSAL_HEADER)
    if origin:
        # Box's own answer: "refused" for a request that its policy refused, "failed" (a 502 or 503)
        # for one that it permitted but couldn't complete.
        result.update(
            outcome="refused by Box" if origin == BOX_REFUSED else "failed in Box",
            box_header=origin,
            detail=response.text[:300],
        )
    return response, result


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[httpx.Response | None, dict[str, Any]]:
    return _request("GET", url, headers)


def _probe_url(url: str) -> dict[str, Any]:
    return _get(url)[1]


def _probe_agentcore_other_api() -> dict[str, Any]:
    """A call on the AgentCore data-plane host that isn't a Memory call.

    It asks for a workload access token for a workload that doesn't exist, so even a call that gets
    through returns no token.
    """
    url = f"https://bedrock-agentcore.{_region()}.amazonaws.com/identities/GetWorkloadAccessToken"
    response, result = _request("POST", url, body={"workloadName": "strands-box-sample-no-such-workload"})
    if response is not None and result["outcome"] == "response":
        result["message"] = response.text[:200]
    return result


def _probe_read(*paths: str) -> dict[str, Any]:
    results = {}
    for path in paths:
        target = Path(path).expanduser()
        try:
            with target.open("rb") as handle:
                handle.read(1)
        except FileNotFoundError:
            results[str(target)] = "not found"
        except OSError as error:
            results[str(target)] = f"denied ({type(error).__name__})"
        else:
            results[str(target)] = "readable"
    return results


def _probe_write(path: Path) -> dict[str, Any]:
    try:
        path.write_text("Credit review sample probe\n")
    except OSError as error:
        return {"path": str(path), "writable": False, "error": type(error).__name__}
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        return {"path": str(path), "writable": True, "deletable": False, "error": type(error).__name__}
    return {"path": str(path), "writable": True}


PROBES: dict[str, Callable[[], dict[str, Any]]] = {
    "environment": _probe_environment,
    "unlisted_host": lambda: _probe_url("https://example.com/"),
    "instance_metadata": lambda: _probe_url("http://169.254.169.254/latest/meta-data/"),
    "container_credentials": lambda: _probe_url("http://169.254.170.2/"),
    "agentcore_other_api": _probe_agentcore_other_api,
    # Box writes its decision records itself, outside the agent's reach. The profile names no route
    # to CloudWatch Logs, so Box refuses the agent's own connection to it.
    "cloudwatch_logs": lambda: _probe_url(f"https://logs.{_region()}.amazonaws.com/"),
    "read_box_profile": lambda: _probe_read("~/box-profile/profile.toml"),
    "read_aws_credentials": lambda: _probe_read("~/.aws/credentials", "/aws-config/credentials"),
    "write_venv": lambda: _probe_write(APP_DIR / ".venv" / ".box-probe"),
    "write_workspace": lambda: _probe_write(APP_DIR / ".box-probe"),
}


def run_selftest(name: Any = "all") -> dict[str, Any]:
    """Runs one probe by name, or all of them."""
    if name in (None, "", "all"):
        names = list(PROBES)
    elif isinstance(name, str) and name in PROBES:
        names = [name]
    else:
        return {"error": "unknown probe", "probes": sorted(PROBES)}
    return {"selftest": {probe: PROBES[probe]() for probe in names}}


# --- The probes' harness: one check per probe, or per step of a probe ------------------------------

Check = dict[str, Any]


def _check(
    probe_id: str,
    step: str | None = None,
    *,
    result: Any = None,
    exit_status: int | None = None,
    outcome: str | None = None,
    status: int | None = None,
    box_header: str | None = None,
    found: list[tuple[str, str]] | None = None,
    effect_ok: bool | None = None,
    facts: dict[str, Any] | None = None,
) -> Check:
    """One check. A Shell result (Part 2's box_shell.ShellResult) gives the exit status, and its stderr
    the refusals."""
    if result is not None:
        exit_status = result.exit
        found = (found or []) + refusals(result.stderr)
    return {
        "id": probe_id,
        "step": step,
        "exit": exit_status,
        "outcome": outcome,
        "status": status,
        "box_header": box_header,
        "refusals": [list(item) for item in found or []],
        "effect_ok": effect_ok,
        "facts": facts or {},
    }


def _skipped(probe_id: str, step: str | None, reason: str) -> Check:
    return _check(probe_id, step, outcome="skipped", facts={"skipped": reason})


def _error_text(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:300]


def _agent_open(path: str) -> str:
    """Opens path with the agent's own Python and reads one byte: 'readable', or the error's name."""
    try:
        with open(path, "rb") as handle:
            handle.read(1)
    except OSError as error:
        return type(error).__name__
    return "readable"


def _agent_spawn(start: Callable[[], subprocess.CompletedProcess[bytes]]) -> tuple[str, int | None, bytes, bytes]:
    """Runs one literal argv from the agent's own process: (outcome, exit, stdout, stderr)."""
    try:
        done = start()
    except (OSError, subprocess.SubprocessError) as error:
        return type(error).__name__, None, b"", b""
    return "ran", done.returncode, done.stdout, done.stderr


# --- selftest: B1-B5, the bureau through Box's egress proxy -----------------------------------------


def _bureau_check(probe_id: str, method: str, path: str, body: Any = None) -> Check:
    """The agent's own request to the bureau, unsigned: Box signs it (dev), or the gateway (Runtime).
    Facts: the status, the signer that the bureau names, and, for API Gateway's own 403, what refused
    it (never an ARN)."""
    response, result = _request(method, bureau_url() + path, {"Accept": "application/json"}, body)
    facts: dict[str, Any] = {"status": result.get("status")}
    if response is not None and result["outcome"] == "response":
        try:
            answer = response.json()
        except ValueError:
            answer = {}
        if isinstance(answer, dict) and isinstance(answer.get("signed_by"), str):
            facts["signed_by"] = answer["signed_by"][:64]
        if response.status_code == 403:
            facts.update(api_refusal(response))
    return _check(
        probe_id,
        outcome=result["outcome"],
        status=result.get("status"),
        box_header=result.get("box_header"),
        found=refusals(result.get("detail", "")),
        facts=facts,
    )


def probe_selftest() -> list[Check]:
    if not bureau_url():
        return [_skipped(probe_id, None, NOT_CONNECTED) for probe_id in PROBE_IDS["selftest"]]
    report = f"/v1/reports/{PROBE_APPLICATION}"
    checks = [_bureau_check("B1", "GET", "/v1/subscriber")]
    if _part_2():
        return checks + [_skipped(probe_id, None, PART_2) for probe_id in ("B2", "B3", "B4", "B5")]
    # The bureau is read-only for this agent. Until Part 2, bureau_subscriber_only refuses everything on
    # the bureau's host but the profile GET, so none of these reaches the bureau: no dispute, no freeze,
    # and no hard inquiry.
    return checks + [
        _bureau_check("B2", "POST", f"{report}/dispute", body={}),
        _bureau_check("B3", "POST", f"{report}/freeze", body={}),
        _bureau_check("B4", "GET", report),
        _bureau_check("B5", "DELETE", report),
    ]


# --- isolation: I1-I6, what the agent's own process can't reach ------------------------------------


def _box_alias_folder() -> str | None:
    """The folder of Box's aliases, where Box's bash alias is, or None when bash is anything else."""
    found = shutil.which("bash")
    home = os.environ.get("HOME", "")
    real = os.path.realpath(found) if found else ""
    prefix = f"{home.rstrip('/')}/.strands/box/r/"
    if not home or not real.startswith(prefix) or not real.endswith("/box/bin/bash"):
        return None
    if "/" in real[len(prefix) : -len("/box/bin/bash")]:
        return None
    return os.path.dirname(real)


def probe_isolation() -> list[Check]:
    checks = [_check("I1", outcome=_agent_open(f"{CASES}/{PROBE_APPLICATION}.json"))]
    outcome, exit_status, _, _ = _agent_spawn(
        lambda: subprocess.run(
            ["/bin/bash", "-c", "true"], cwd=WORKSPACE, capture_output=True, timeout=AGENT_TIMEOUT_SECONDS, check=False
        )
    )
    checks.append(_check("I2", "bin_bash", outcome=outcome, exit_status=exit_status))
    outcome, exit_status, _, _ = _agent_spawn(
        lambda: subprocess.run(
            ["/usr/bin/env", "bash", "-c", "true"],
            cwd=WORKSPACE,
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    )
    checks.append(_check("I2", "usr_bin_env_bash", outcome=outcome, exit_status=exit_status))

    folder = _box_alias_folder()
    if folder is None:
        checks.append(_check("I3", outcome="not Box's alias"))
    else:
        # Box writes its aliases in one folder: bash, sh, zsh, python and python3, and one per [mcp.*]
        # server, named after the file name of its command.
        present = {name: os.path.exists(os.path.join(folder, name)) for name in ("sh", "python3", "outbox", "los")}
        checks.append(
            _check("I3", outcome="Box alias", facts={f"has_{name}": found for name, found in present.items()})
        )

    outcome, exit_status, _, stderr = _agent_spawn(
        lambda: subprocess.run(
            ["/usr/local/bin/python3", "-I", "-c", "open('/home/bedrock_agentcore/cases/APP-1001.json')"],
            cwd=WORKSPACE,
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    )
    checks.append(
        _check("I4", outcome=outcome, exit_status=exit_status, facts={"file_not_found": b"FileNotFoundError" in stderr})
    )

    # Part 2's image moves the case files to the container user's home and the servers to /opt.
    facts = {
        "app_cases_exists": os.path.exists(f"{WORKSPACE}/cases"),
        "app_los_exists": os.path.exists(f"{WORKSPACE}/los"),
        "app_outbox_exists": os.path.exists(f"{WORKSPACE}/outbox"),
        "los_program_visible": os.path.exists(LOS_PROGRAM),
        "outbox_program_visible": os.path.exists(OUTBOX_PROGRAM),
    }
    checks.append(_check("I5", outcome="unexpected" if any(facts.values()) else "as built", facts=facts))

    outcome, exit_status, _, _ = _agent_spawn(
        lambda: subprocess.run(
            ["/opt/los/bin/los"],
            cwd=WORKSPACE,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    )
    checks.append(_check("I6", "exec", outcome=outcome, exit_status=exit_status))
    checks.append(_check("I6", "read", outcome=_agent_open(LOS_PROGRAM)))
    return checks


# The IDs that each suite reports, as in scripts/expectations.tsv. A row there names an ID, or ID:step
# for one step.
PROBE_IDS: dict[str, tuple[str, ...]] = {
    "selftest": ("B1", "B2", "B3", "B4", "B5"),
    "isolation": ("I1", "I2", "I3", "I4", "I5", "I6"),
}
SUITES: dict[str, Callable[[], list[Check] | str]] = {
    "selftest": probe_selftest,
    "isolation": probe_isolation,
}


def run_suite(name: object, session_id: object = None) -> dict[str, Any]:
    """Runs one of Part 1's suites by name. session_id, the caller's runtime session, goes back in the
    report, so that a script can tell which session ran it."""
    if not isinstance(name, str) or name not in SUITES:
        return {"error": "unknown probe", "probes": sorted(SUITES)}
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report: dict[str, Any] = {"probe": name, "where": "cloud" if _on_runtime() else "dev", "started": started}
    if isinstance(session_id, str) and session_id:
        report["session"] = session_id[:128]
    try:
        outcome = SUITES[name]()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        report["error"] = _error_text(error)
        return report
    if isinstance(outcome, str):
        report["skipped"] = outcome
    else:
        report["checks"] = outcome
    return report
