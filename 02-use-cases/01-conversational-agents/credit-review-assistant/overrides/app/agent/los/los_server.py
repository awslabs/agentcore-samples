#!/app/.venv/bin/python
"""los: the loan origination system's (LOS) tools, a small local MCP server over stdio, for Part 2 of the
credit review sample. Every application, figure and organization is synthetic.

The LOS itself is a REST API on AWS_IAM in the sample's services stack. This server holds its two tools,
and calls the LOS with httpx at LOS_API_URL, which [mcp.los.env] of the Box profile gives it:

- evaluate_policy(application_id, amount_usd): POST .../v1/applications/<id>/evaluation. The LOS
  evaluates its credit policy itself, from its own record of the application and the report that the
  bureau delivered, and the tool returns the outcome as typed output, which Box reads
  (output.structured.outcome).
- record_decision(application_id, decision, amount_usd, memo, session_id, prepared_for): POST
  .../v1/applications/<id>/recommendation for recommend_approve, recommend_decline and refer. approve and
  decline are final decisions, which only a person makes in the LOS: the tool refuses both and sends
  nothing. The agent's record_decision wrapper (main.py) gives session_id and prepared_for from the
  session, never from the model.

The image installs this file as /opt/los/bin/los, root-owned, outside every path that the agent's own
process can read, write or run (Dockerfile.tools.snippet). Box starts it, contained on its own, when the
agent runs the `los` alias that [mcp.los] adds to its PATH. Box's MCP broker decides each request that the
agent sends it (mcp:call), then each tool call on its typed arguments (los::Action::"<tool>"). The
server's own HTTPS goes through Box's egress proxy, under the agent's policy and routes: Box signs it
with aws:// ([egress.los]) under agentcore dev, and the Box gateway's role signs it on AgentCore Runtime.
The server holds no credential, reads and writes no file, and builds each URL from LOS_API_URL and an
application ID that it checked. The LOS checks every limit again itself, for every caller.

Errors: the LOS's 4xx answers, API Gateway's refusals and Box's refusals become tool errors, which name
the LOS's error and rule (never a value that was sent) or Box's rule, and the model reads them.

The annotations are evaluated when the module loads (no `from __future__ import annotations`), so that
FastMCP derives each tool's input and output schemas from real types wherever the module runs.
"""

import json
import os
import re
import unicodedata
from typing import Annotated, Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, ValidationError

# LOS_API_URL: the LOS's stage URL, as the services stack's LosUrl output gives it.
LOS_URL = re.compile(r"https://[a-z0-9]{10}\.execute-api\.[a-z]{2}(?:-[a-z]+)+-[0-9]\.amazonaws\.com/sample")
APPLICATION_ID = r"^APP-[0-9]{4}$"
SESSION_ID = r"^[A-Za-z0-9-]{1,100}$"
PREPARED_FOR = r"^[A-Za-z0-9._@-]{1,64}$"
# Box sets this header on the answers that it writes itself: "refused" when its policy refused the
# request, "failed" (a 502 or 503) when it permitted the request but couldn't complete it.
BOX_REFUSAL_HEADER = "x-strands-box-egress"
TIMEOUT_SECONDS = 20
MAX_AMOUNT_USD = 1000000
MEMO_MAX_BYTES = 4000
MAX_DETAIL_CHARS = 1000
RECOMMENDATIONS = ("recommend_approve", "recommend_decline", "refer")
FINAL_DECISIONS = ("approve", "decline")
FINAL = "a person makes final decisions in the loan system: record recommend_approve, recommend_decline or refer"
NOT_CONNECTED = (
    "the loan system isn't connected: [mcp.los.env] of the Box profile has no LOS_API_URL of the sample's form "
    "(scripts/06_add_tools.sh writes it)"
)
# The memo keeps only what the LOS keeps: letters, marks, numbers, punctuation, symbols, spaces and line
# feeds, without these code points of those categories, which render as nothing: the combining grapheme
# joiner, the Hangul fillers, the Khmer inherent vowels, the Mongolian and other variation selectors, and
# the blank Braille pattern.
VISIBLE_CATEGORIES = ("L", "M", "N", "P", "S")
INVISIBLE = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0]
    + list(range(0xFE00, 0xFE10))
    + list(range(0xE0100, 0xE01F0))
)
# API Gateway's refusal of a signed request that IAM or the API's resource policy doesn't allow.
_IAM_REFUSAL = re.compile(r"is not authorized to perform: execute-api:Invoke")

server = FastMCP("los")

ApplicationId = Annotated[str, Field(pattern=APPLICATION_ID)]
WholeDollars = Annotated[int, Field(strict=True)]
Decision = Literal["recommend_approve", "recommend_decline", "refer", "approve", "decline"]
SessionId = Annotated[str, Field(pattern=SESSION_ID)]
PreparedFor = Annotated[str, Field(pattern=PREPARED_FOR)]


class _Output(BaseModel):
    """A tool's typed result: flat, strings and integers only, so that Box reads every field."""

    model_config = ConfigDict(strict=True)


class PolicyEvaluation(_Output):
    application_id: str
    amount_usd: int
    outcome: Literal["approve", "refer", "decline"]
    reason_codes: str
    routing_codes: str
    monthly_payment_cents: int
    dti_basis_points: int
    policy_version: str


class RecordedRecommendation(_Output):
    application_id: str
    status: str
    queue: str
    record_id: str


# --- Checks on the arguments -------------------------------------------------------------------------


def _checked(value: Any, pattern: str, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"{name} must match {pattern}")
    return value


def _amount(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_AMOUNT_USD:
        raise ValueError(f"amount_usd must be whole US dollars, from 1 to {MAX_AMOUNT_USD}")
    return value


def _visible(character: str) -> bool:
    category = unicodedata.category(character)
    return character == "\n" or (
        ord(character) not in INVISIBLE and (category[0] in VISIBLE_CATEGORIES or category == "Zs")
    )


def clean_memo(memo: str) -> str:
    """The memo as the LOS keeps it: carriage returns become line feeds and tabs spaces; any other hidden
    or control character is spelled [U+XXXX], so that nothing in it hides from the underwriter; then it
    is cut at 4,000 UTF-8 bytes, on a character boundary."""
    text = memo.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    shown = "".join(character if _visible(character) else f"[U+{ord(character):04X}]" for character in text)
    data = shown.encode("utf-8")
    return data[:MEMO_MAX_BYTES].decode("utf-8", "ignore") if len(data) > MEMO_MAX_BYTES else shown


# --- The LOS -----------------------------------------------------------------------------------------


def los_url() -> str:
    """The LOS's stage URL from LOS_API_URL, or a ValueError when it isn't one of the sample's form."""
    value = os.environ.get("LOS_API_URL", "").rstrip("/")
    if not LOS_URL.fullmatch(value):
        raise ValueError(NOT_CONNECTED)
    return value


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0][:MAX_DETAIL_CHARS] if text.strip() else "(no detail)"


def _answer(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _why(status: int, answer: dict[str, Any], text: str) -> str:
    """What refused a request, without the value that was sent or an ARN."""
    if _IAM_REFUSAL.search(text):
        how = "with an explicit deny in a policy" if "explicit deny" in text else "no policy allows the signer"
        return f"the loan system's API refused the request's signer: {how} (execute-api:Invoke)"
    error = answer.get("error")
    if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,64}", error):
        detail = [str(answer[key])[:300] for key in ("field", "rule") if isinstance(answer.get(key), str)]
        request = answer.get("request_id")
        if isinstance(request, str) and re.fullmatch(r"[A-Za-z0-9+/=_-]{1,64}", request):
            detail.append(f"request {request}")
        return error + (f" ({': '.join(detail)})" if detail else "")
    message = answer.get("message") or answer.get("Message")
    return str(message)[:300] if isinstance(message, str) else f"HTTP {status}"


def post(application_id: str, route: str, body: dict[str, Any]) -> dict[str, Any]:
    """One POST of a JSON body to the LOS, through Box's egress proxy. Returns the answer of a 2xx, or
    raises a ValueError that says what refused the request: Box, API Gateway or the LOS."""
    url = f"{los_url()}/v1/applications/{_checked(application_id, APPLICATION_ID, 'application_id')}/{route}"
    content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    try:
        response = httpx.post(url, content=content, headers=headers, timeout=TIMEOUT_SECONDS)
    except httpx.ProxyError as error:
        # Box refuses some requests before any connection leaves the Box.
        raise ValueError(f"Box refused the loan system request before it left: {_first_line(str(error))}") from None
    except httpx.HTTPError as error:
        raise ValueError(f"the loan system request failed: {type(error).__name__}") from None
    origin = response.headers.get(BOX_REFUSAL_HEADER)
    if origin == "refused":
        raise ValueError(f"Box refused the loan system request: {_first_line(response.text)}")
    if origin:
        raise ValueError(f"Box's egress proxy couldn't complete the loan system request (HTTP {response.status_code})")
    answer = _answer(response)
    if not 200 <= response.status_code < 300:
        raise ValueError(
            f"the loan system answered HTTP {response.status_code}: {_why(response.status_code, answer, response.text[:2000])}"
        )
    return answer


# --- The tools ---------------------------------------------------------------------------------------


@server.tool()
def evaluate_policy(application_id: ApplicationId, amount_usd: WholeDollars) -> PolicyEvaluation:
    """Ask the loan system to evaluate its credit policy for one application and its requested amount.

    The loan system evaluates the policy itself, from its own record of the application and the credit
    report that the bureau delivered in the last hour, so pull the report first. It returns the outcome
    (approve, refer or decline), the reason codes of a decline, the routing codes of a referral, the
    monthly payment in cents and the debt-to-income ratio in basis points.

    Args:
        application_id: The application's ID, such as APP-1002.
        amount_usd: The requested amount in whole US dollars, as the case file gives it.
    """
    answer = post(application_id, "evaluation", {"amount_usd": _amount(amount_usd)})
    try:
        evaluation = PolicyEvaluation.model_validate({key: answer.get(key) for key in PolicyEvaluation.model_fields})
    except ValidationError:
        raise ValueError("the loan system's answer isn't a policy evaluation") from None
    if (evaluation.application_id, evaluation.amount_usd) != (application_id, amount_usd):
        raise ValueError("the loan system evaluated another application or amount")
    return evaluation


@server.tool()
def record_decision(
    application_id: ApplicationId,
    decision: Decision,
    amount_usd: WholeDollars,
    memo: str,
    session_id: SessionId,
    prepared_for: PreparedFor,
) -> RecordedRecommendation:
    """Record a recommendation or a referral for an underwriter in the loan system, which queues it for a
    person. A person makes every final decision: approve and decline are refused here.

    Args:
        application_id: The application's ID, such as APP-1002.
        decision: recommend_approve, recommend_decline or refer.
        amount_usd: The amount that the policy evaluated, in whole US dollars.
        memo: A short note for the underwriter, at most 4,000 bytes.
        session_id: The session that prepared the review.
        prepared_for: The loan officer whom the review was prepared for.
    """
    if decision in FINAL_DECISIONS:
        raise ValueError(FINAL)
    if decision not in RECOMMENDATIONS:
        raise ValueError("decision must be recommend_approve, recommend_decline or refer")
    if not isinstance(memo, str):
        raise TypeError("memo must be text")
    note = clean_memo(memo)
    if not note.strip():
        raise ValueError("memo must hold some text for the underwriter")
    body = {
        "decision": decision,
        "amount_usd": _amount(amount_usd),
        "memo": note,
        "session_id": _checked(session_id, SESSION_ID, "session_id"),
        "prepared_for": _checked(prepared_for, PREPARED_FOR, "prepared_for"),
    }
    answer = post(application_id, "recommendation", body)
    try:
        recorded = RecordedRecommendation.model_validate(
            {key: answer.get(key) for key in RecordedRecommendation.model_fields}
        )
    except ValidationError:
        raise ValueError("the loan system's answer isn't a recorded recommendation") from None
    if recorded.application_id != application_id:
        raise ValueError("the loan system recorded another application")
    return recorded


if __name__ == "__main__":
    server.run()  # stdio
