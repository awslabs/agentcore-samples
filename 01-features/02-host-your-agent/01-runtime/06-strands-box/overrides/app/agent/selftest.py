"""The isolation self-test of the Strands Box sample: {"selftest": "<probe>"}, or "all".

Each probe returns facts about what the agent can reach from inside the Box, with no model call, so
the sample's checks don't depend on what the model decides to do. No probe returns a secret or the
contents of a file: variables are described, and files are only opened. main.py runs the self-test
only when the Box profile sets SAMPLE_PROBES = "1" in [agent.env].
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from github_tools import BOX_REFUSAL_HEADER, BOX_REFUSED, GITHUB_API, TIMEOUT_SECONDS, _github_headers

APP_DIR = Path(__file__).resolve().parent

# For AWS calls that Box signs itself, Box gives the agent the example keys from the AWS
# documentation, so that AWS SDKs can sign their requests. Box then signs each request again with
# the real credentials, outside the agent's reach.
AWS_DOCUMENTATION_EXAMPLE_KEY_ID = "AKIAIOSFODNN7EXAMPLE"  # pragma: allowlist secret (a public placeholder)


def _region() -> str:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-west-2"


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
        "GITHUB_TOKEN",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_BEARER_TOKEN_BEDROCK",
    ]
    # The agent gets only the variables that the Box profile names ([agent.env] and the packs). On
    # AgentCore Runtime, the CLI's @box/agentcore pack adds the Runtime's AWS_EXECUTION_ENV and
    # AWS_DNS_SUFFIX; agentcore dev's profile doesn't use that pack. SAMPLE_PROBES turns on the probe
    # payloads (scripts/01_create.sh). With Part 2 (scripts/06_add_tools.sh), the last three keep
    # prompts, tool arguments and results out of the spans and log records on AgentCore Runtime.
    settings = [
        "AWS_REGION",
        "MEMORY_AGENTMEMORY_ID",
        "AGENTCORE_GATEWAY_BOX_URL",
        "SSL_CERT_FILE",
        "AWS_EXECUTION_ENV",
        "AWS_DNS_SUFFIX",
        "SAMPLE_PROBES",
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


def _probe_github(send_token: bool) -> dict[str, Any]:
    response, result = _get(f"{GITHUB_API}/rate_limit", _github_headers(send_token))
    result["sent_token_variable"] = send_token and bool(os.environ.get("GITHUB_TOKEN"))
    if response is not None and result["outcome"] == "response":
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code == 200:
            # GitHub allows 5,000 requests per hour to an authenticated caller, 60 to anyone else.
            result["core_limit"] = body.get("resources", {}).get("core", {}).get("limit")
        else:
            result["message"] = str(body.get("message", ""))[:200]
    return result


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
        path.write_text("Strands Box sample probe\n")
    except OSError as error:
        return {"path": str(path), "writable": False, "error": type(error).__name__}
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        return {"path": str(path), "writable": True, "deletable": False, "error": type(error).__name__}
    return {"path": str(path), "writable": True}


PROBES: dict[str, Callable[[], dict[str, Any]]] = {
    "environment": _probe_environment,
    "github_with_token_variable": lambda: _probe_github(send_token=True),
    "github_without_token": lambda: _probe_github(send_token=False),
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
