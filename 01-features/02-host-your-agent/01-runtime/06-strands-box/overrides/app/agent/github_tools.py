"""The GitHub tool of the Strands Box sample: github_get (Step 3), which reads the GitHub REST API.

The agent never holds the GitHub token:

- Under `agentcore dev`, Box sets GITHUB_TOKEN to a placeholder. Box puts the real token in a
  request to api.github.com only when the request presents the placeholder as
  "Authorization: Bearer <placeholder>".
- On AgentCore Runtime, Box re-routes requests for api.github.com to the project's Box gateway, an
  AgentCore Gateway, which adds the token from AgentCore Identity. With AgentCore CLI 1.6.0,
  GITHUB_TOKEN holds a placeholder there too, which Box removes from the request.

So the tool sends the variable when it's set, and sends no token when it isn't. It also sends
GitHub's API headers, checks the path, reports Box's refusals, cuts long responses and spells the
spaces of a query as %20. The self-test (selftest.py) uses its headers.
"""

from __future__ import annotations

import json
import os

import httpx
from strands import tool

GITHUB_API = "https://api.github.com"
# Box sets this header on the answers that it writes itself: "refused" when its policy refused the
# request, and "failed" (a 502 or 503) when it permitted the request but couldn't complete it.
BOX_REFUSAL_HEADER = "x-strands-box-egress"
BOX_REFUSED = "refused"
TIMEOUT_SECONDS = 20
MAX_BODY_CHARS = 20000


def _github_headers(send_token: bool = True) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "strands-box-agentcore-sample",
    }
    placeholder = os.environ.get("GITHUB_TOKEN")
    if send_token and placeholder:
        headers["Authorization"] = f"Bearer {placeholder}"
    return headers


@tool
def github_get(path: str) -> str:
    """Call the GitHub REST API with a GET request.

    Responses longer than 20,000 characters are cut. For lists, ask for fewer items with per_page=.

    Args:
        path: The API path, starting with "/". For example "/rate_limit" or
            "/repos/strands-agents/box/commits?per_page=3".
    """
    if not path.startswith("/"):
        return "Error: the path must start with '/', for example /rate_limit"
    try:
        response = httpx.get(
            GITHUB_API + _spaces_as_percent_20(path), headers=_github_headers(), timeout=TIMEOUT_SECONDS
        )
    except httpx.ProxyError as error:
        # Box refuses some requests before any connection leaves the sandbox.
        return f"Blocked by Box egress control: {error}"
    except httpx.HTTPError as error:
        return f"Request failed: {type(error).__name__}: {error}"
    origin = response.headers.get(BOX_REFUSAL_HEADER)
    if origin == BOX_REFUSED:
        note = " (refused by Box egress control)"
    elif origin:
        note = " (Box's egress proxy couldn't complete the request)"
    else:
        note = ""
    return f"HTTP {response.status_code}{note}\n{_body(response)}"


def _spaces_as_percent_20(path: str) -> str:
    """Spells the spaces of the query string as %20 rather than +, which GitHub reads the same way.

    On AgentCore Runtime, Box signs each request that it re-routes to the Box gateway. In an earlier
    test of this sample, a literal "+" in the query string failed the gateway's signature check (403
    "The request signature we calculated does not match the signature you provided"), and %20 worked.
    The sample hasn't checked "+" again with AgentCore CLI 1.6.0.
    """
    base, separator, query = path.partition("?")
    return f"{base}{separator}{query.replace('+', '%20')}" if separator else path


def _body(response: httpx.Response) -> str:
    """Returns the body, compacted if it's JSON, and says so when it has to be cut."""
    text = response.text
    try:
        text = json.dumps(response.json(), separators=(",", ":"))
    except ValueError:
        pass
    if len(text) > MAX_BODY_CHARS:
        text = (
            f"{text[:MAX_BODY_CHARS]}\n[truncated: the first {MAX_BODY_CHARS} of {len(text)} characters. "
            "Ask for fewer items with per_page=, or for a more specific path, instead of repeating the request.]"
        )
    return text
