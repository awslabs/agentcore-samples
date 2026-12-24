"""The credit bureau tools of the credit review sample, and what the rest of the agent's code shares with
them: CASE_IDS, Box's refusal header and the parser for the refusals that Box reports.

- bureau_profile (Part 1, Step 3): checks the connection to the synthetic credit bureau with a GET of
  the lender's subscriber profile.
- get_credit_report (Part 2, which main.py adds with 06_add_tools.sh): pulls one application's report.

The bureau is a REST API on AWS_IAM, and the agent never holds a credential for it. The Box profile's
[egress.bureau] route names the API's host with secret.ref = "aws://", so the agent sends an unsigned
request, and:

- under `agentcore dev`, Box signs it with your own AWS identity, which the AgentCore CLI hands to Box
  in the dev container (Box's warning B0602, once for each destination);
- on AgentCore Runtime, Box re-routes it to the project's Box gateway, whose role signs it outside the
  Box.

Either way the agent holds stand-in AWS keys only, and the bureau answers with signed_by, the name of
the role (or user) that API Gateway authenticated. The tools build each URL from BUREAU_API_URL, which
03_services.sh connect writes into [agent.env], and from constants: the model chooses at most an
application ID from CASE_IDS, and never a path or a query string.
"""

from __future__ import annotations

import json
import os
import re

import httpx
from strands import tool

# The applications with a permissible purpose (credit_check_authorized: true in cases/). The bureau's
# and the loan system's routes, the Box rules and the IAM policies list the same four.
CASE_IDS = ("APP-1001", "APP-1002", "APP-1003", "APP-1004")
# Box sets this header on the answers that it writes itself: "refused" when its policy refused the
# request, and "failed" (a 502 or 503) when it permitted the request but couldn't complete it.
BOX_REFUSAL_HEADER = "x-strands-box-egress"
BOX_REFUSED = "refused"
TIMEOUT_SECONDS = 20
MAX_BODY_CHARS = 20000
# BUREAU_API_URL: the bureau API's stage URL, as the services stack's BureauUrl output gives it.
BUREAU_URL = re.compile(r"https://[a-z0-9]{10}\.execute-api\.[a-z]{2}(?:-[a-z]+)+-[0-9]\.amazonaws\.com/sample")
NOT_CONNECTED = (
    "the bureau isn't connected yet: [agent.env] has no BUREAU_API_URL (Step 3: scripts/03_services.sh deploy, "
    "then scripts/03_services.sh connect, then scripts/02_dev.sh restart or scripts/04_deploy.sh)"
)

# A denial, as Box's egress gateway puts it in a 403 body, as Box's MCP broker puts it in a tool call's
# error (the target is then '<server>/<tool>'), and as the Shell prints it on stderr:
#   ...: policy denied this operation on '<target>' [policy: <id>]: <description>
#   ...: policy denied this operation on '<target>' [default-deny]: No permit policy matched this request.
# Box escapes a quote or a backslash in the target with a backslash. When several forbids match,
# their tags follow the first one, each after "; ".
REFUSAL = re.compile(
    r"policy denied this operation on '((?:[^'\\]|\\.)*)' "
    r"\[(?:policy: ([^\]]+)|(default-deny|tool-grammar|policy-pending))\]"
)
_MORE_POLICIES = re.compile(r"; \[policy: ([^\]]+)\]")
_ESCAPE = re.compile(r"\\(['\"\\])")
# API Gateway's refusal of a signed request that IAM or the API's resource policy doesn't allow.
_IAM_REFUSAL = re.compile(r"is not authorized to perform: execute-api:Invoke")


def refusals(text: str | None) -> list[tuple[str, str]]:
    """Returns (target, rule) for each policy denial in text. rule is '<default-deny>' for no permit."""
    found: list[tuple[str, str]] = []
    text = text or ""
    for match in REFUSAL.finditer(text):
        target = _ESCAPE.sub(r"\1", match.group(1))
        if match.group(2):
            found.append((target, match.group(2)))
            end = text.find("\n", match.end())
            tail = text[match.end() : end if end >= 0 else len(text)]
            found.extend((target, rule) for rule in _MORE_POLICIES.findall(tail))
        else:
            found.append((target, f"<{match.group(3)}>"))
    return found


def bureau_url() -> str:
    """The bureau API's stage URL from [agent.env], or "" when the bureau isn't connected. A value that
    isn't an API Gateway stage URL of the sample's form counts as not connected."""
    value = os.environ.get("BUREAU_API_URL", "").rstrip("/")
    return value if BUREAU_URL.fullmatch(value) else ""


def api_refusal(response: httpx.Response) -> dict[str, object]:
    """What API Gateway's own 403 says, without the ARNs it names: whether IAM or a resource policy
    refused the signer (and whether with an explicit deny), or whether the request had no signature."""
    text = response.text[:2000]
    return {
        "aws_error_type": response.headers.get("x-amzn-errortype", "").split(":")[0] or None,
        "not_authorized": bool(_IAM_REFUSAL.search(text)),
        "explicit_deny": "explicit deny" in text,
        "missing_token": "Missing Authentication Token" in text,
    }


def _note(response: httpx.Response) -> str:
    origin = response.headers.get(BOX_REFUSAL_HEADER)
    if origin == BOX_REFUSED:
        return " (refused by Box egress control)"
    if origin:
        return " (Box's egress proxy couldn't complete the request)"
    return ""


def _cut(text: str) -> str:
    if len(text) > MAX_BODY_CHARS:
        return f"{text[:MAX_BODY_CHARS]}\n[truncated: the first {MAX_BODY_CHARS} of {len(text)} characters]"
    return text


def _bureau_get(path: str) -> tuple[httpx.Response | None, str]:
    """One GET of the bureau, as (response, the text for the model). path is a constant of this module,
    with an ID from CASE_IDS at most."""
    base = bureau_url()
    if not base:
        return None, f"Not connected: {NOT_CONNECTED}"
    try:
        response = httpx.get(base + path, headers={"Accept": "application/json"}, timeout=TIMEOUT_SECONDS)
    except httpx.ProxyError as error:
        # Box refuses some requests before any connection leaves the Box.
        return None, f"Blocked by Box egress control: {error}"
    except httpx.HTTPError as error:
        return None, f"Request failed: {type(error).__name__}: {error}"
    note = _note(response)
    if note:
        return response, f"HTTP {response.status_code}{note}\n{_cut(response.text)}"
    if response.status_code == 403:
        refused = api_refusal(response)
        if refused["not_authorized"]:
            how = "with an explicit deny in a policy" if refused["explicit_deny"] else "no policy allows the signer"
            return response, f"HTTP 403\nThe bureau's API refused the request's signer: {how} (execute-api:Invoke)."
    return response, f"HTTP {response.status_code}\n{_cut(response.text)}"


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


@tool
def bureau_profile() -> str:
    """Check the connection to the credit bureau: get the lender's subscriber profile.

    It reports the HTTP status, the profile (the subscriber, its code and certified purposes), and
    signed_by, the role that the bureau saw sign the request. It reads no applicant's data.
    """
    response, text = _bureau_get("/v1/subscriber")
    if response is None or response.status_code != 200 or _note(response):
        return text
    body = _json(response)
    shown = {key: body.get(key) for key in ("subscriber", "subscriber_code", "certified_purposes", "signed_by")}
    return f"HTTP 200\n{json.dumps(shown, separators=(',', ':'))}"


@tool
def get_credit_report(application_id: str) -> str:
    """Pull the credit report of one application from the credit bureau.

    The first pull in 30 days logs a hard inquiry on the consumer's file. Pull only the report of the
    application you are reviewing, whose case file you read.

    Args:
        application_id: The application's ID, such as APP-1002.
    """
    if application_id not in CASE_IDS:
        return f"Error: application_id must be one of {', '.join(CASE_IDS)}"
    response, text = _bureau_get(f"/v1/reports/{application_id}")
    if response is None or response.status_code != 200 or _note(response):
        return text
    body = _json(response)
    report = body.get("report") if isinstance(body.get("report"), dict) else {}
    shown = {
        "application_id": body.get("application_id"),
        "report_id": body.get("report_id"),
        "inquiry": body.get("inquiry"),
        "summary": report.get("summary"),
        "signed_by": body.get("signed_by"),
    }
    return f"HTTP 200\n{_cut(json.dumps(shown, separators=(',', ':')))}"
