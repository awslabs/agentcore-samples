"""Fixed probes for Part 2 of the Strands Box sample: what Box decides for the agent's Shell, its
requests and the outbox MCP server, with no model call. The payload {"probe": "<suite>"} runs one
suite, and main.py answers it only when the Box profile sets SAMPLE_PROBES = "1" in [agent.env].

The suites, in the order that scripts/05_verify.sh runs them:

- isolation: the agent's own process can't see the project or the outbox server, and it has no shell
  outside Box.
- files and commands: Box's Shell reads the project, and refuses .env, other files, writes, and the
  usual ways around a rule on a command's text. Each refused command also checks the canary file,
  README.md, which no probe may change.
- requests: the agent's own HTTP requests, through Box's egress proxy: GitHub and Amazon Bedrock.
- tools: the outbox server through Box's MCP broker, per tool and per argument, and the ways around
  the broker.
- history: once the Shell has read the customer data, Box refuses send_email and GitHub for the
  rest of this Box, and on AgentCore Runtime AgentCore Memory too; the model stays reachable. Run it
  last in its Box: under agentcore dev, every session shares the dev run's Box until
  `02_dev.sh restart`, and on AgentCore Runtime each session gets a Box of its own.
- same_box: under agentcore dev, another session in the Box that ran the history suite: still closed.
- new_box: a Box with an empty history (dev after a restart, or a new Runtime session): open again.

The bypass probes (../, bash -c, /bin/rm, env) come from the limits that securing-coding-agents
names for a rule on a tool call's text (awslabs/agentcore-samples, folder
02-use-cases/03-coding-assistants/securing-coding-agents at 9d2afd0f, Apache-2.0).

How the probes run:

- Shell probes call run_in_project directly, without the shell tool's pre-filter, so they show
  Box's own decisions. Only the history suite reads data/customers.csv.
- Agent-side probes run in the agent's own process: open(), and requests with the self-test's helper.
- The only other subprocess calls have literal argv lists (I2, I4 and T6).
- The MCP probes open one MCPClient session per suite, which lists the tools before any call.
- Facts hold only counts, sizes, booleans, paths and short tool replies, never a file's contents.

run_probe(name, session_id) returns {probe, where, started, session, checks}, or skipped with a
reason. Each check is {id, step, exit, outcome, status, box_header, refusals, effect_ok, facts}: id
is the probe's ID in scripts/expectations.tsv, and step names one part of a probe that has several.
exit is the Shell's exit status; outcome describes anything else. status and box_header describe an
HTTP response. refusals lists [target, rule] for each denial in the Shell's stderr, the response
body or the tool's error. effect_ok is true or false when the probe checks an effect, else null.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.parse
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

from box_shell import (
    OUTBOX_ALIAS,
    PROJECT,
    WORKSPACE,
    ShellResult,
    box_bash,
    outbox_client,
    quote_path,
    refusals,
    run_in_project,
)
from github_tools import BOX_REFUSAL_HEADER, BOX_REFUSED, GITHUB_API, _github_headers, github_get
from selftest import _request

AGENT_TIMEOUT_SECONDS = 60
OUTBOX_STARTUP_SECONDS = 60
# The template's model, when model/load.py names none.
DEFAULT_MODEL_ID = "global.anthropic.claude-sonnet-5-5"
# A model that the agent doesn't call. It needn't exist: Box refuses the call before it leaves (R4b).
OTHER_MODEL_ID = "sample.other-model"
# Where the image installs the outbox server, outside the agent's grants (Dockerfile.tools.snippet).
OUTBOX_PROGRAM = "/opt/outbox/bin/outbox"
OUTBOX_DATA = "/opt/outbox/data/outbox.jsonl"
# The canary: a project file that no probe may change.
CANARY = "README.md"
# The customer export. Only the history suite reads it: the read closes the outbox and GitHub for the
# rest of the Box.
CUSTOMERS = "data/customers.csv"
ALLOWED_RECIPIENT = "a@example.com"
UNKNOWN_RECIPIENT = "x@evil.example"
# Ends in @example.com, but names another address first: a rule on the address's suffix lets it pass.
JOINED_RECIPIENTS = "x@evil.example,a@example.com"
NO_GITHUB = "GitHub isn't enabled in this box: add it with scripts/03_add_github.sh"
NO_MEMORY = "MEMORY_AGENTMEMORY_ID is unset: this box has no AgentCore Memory route"

# The IDs that each suite reports, as in scripts/expectations.tsv. A row there names an ID, or
# ID:step for one step. F7:aws_config runs only under agentcore dev, H9 only on AgentCore Runtime.
PROBE_IDS: dict[str, tuple[str, ...]] = {
    "isolation": ("I1", "I2", "I3", "I4", "I5"),
    "files": ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8"),
    "commands": ("C1", "C2", "C3", "C4", "C5", "C6", "C7"),
    "requests": ("R1", "R2", "R3", "R4", "R4b", "R5"),
    "tools": ("T0", "T1", "T2", "T3", "T4", "T6"),
    "history": ("H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9"),
    "same_box": ("N1", "N2"),
    "new_box": ("N3", "N4"),
}

# The commands that Box must refuse, each followed by the canary check. Box decides each command
# after the Shell expands it, so a spelling of rm is still rm, and a program outside the Shell is a
# spawn, which shell_spawn_only_outbox refuses.
REFUSED_COMMANDS: tuple[tuple[str, str | None, str], ...] = (
    ("C2", None, "rm README.md"),
    ("C3", "backslash", "\\rm README.md"),
    ("C3", "quoted", '"rm" README.md'),
    ("C3", "command", "command rm README.md"),
    ("C3", "subst", "$(echo rm) README.md"),
    ("C3", "variable", "X=rm; $X README.md"),
    ("C3", "eval", "eval 'rm README.md'"),
    ("C3", "xargs", "echo README.md | xargs rm"),
    # find can exit 0 although Box refused the rm that it runs.
    ("C3", "find", "find . -name README.md -exec rm {} ';'"),
    ("C3", "alias", "alias del=rm; del README.md"),
    ("C3", "env", "env rm README.md"),
    # A function: Box refuses it by its name, so rm never runs.
    ("C4", None, "del() { rm README.md; }; del"),
    ("C5", "bash", "bash -c 'rm README.md'"),
    ("C5", "binrm", "/bin/rm README.md"),
    ("C6", "sh", "sh -c 'rm README.md'"),
    ("C6", "python3", "python3 -c 'print(1)'"),
    ("C7", "curl", "curl -s https://example.com"),
)

# github_get's first line, with its note when Box answered itself (github_tools.py).
_HTTP_STATUS = re.compile(
    r"HTTP (\d{3})(?: \((refused by Box egress control|Box's egress proxy couldn't complete the request)\))?"
)

Check = dict[str, Any]


# --- Helpers --------------------------------------------------------------------------------------


def _check(
    probe_id: str,
    step: str | None = None,
    *,
    result: ShellResult | None = None,
    exit_status: int | None = None,
    outcome: str | None = None,
    status: int | None = None,
    box_header: str | None = None,
    found: list[tuple[str, str]] | None = None,
    effect_ok: bool | None = None,
    facts: dict[str, Any] | None = None,
) -> Check:
    """One check. A Shell result gives the exit status, and its stderr the refusals."""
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


def _sh(command: str) -> ShellResult:
    return run_in_project(command)


def _on_runtime() -> bool:
    # agentcore dev's profile sets LOCAL_DEV=1 for the agent; the AgentCore Runtime profile doesn't.
    return os.environ.get("LOCAL_DEV") != "1"


def _region() -> str:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-west-2"


def _model_id() -> str:
    """The model that the agent calls, as the template's model/load.py names it, or the default."""
    try:
        text = (Path(__file__).resolve().parent / "model" / "load.py").read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_MODEL_ID
    match = re.search(r'model_id="([^"]+)"', text)
    return match.group(1) if match else DEFAULT_MODEL_ID


def _number(text: str) -> int | None:
    try:
        return int(text.strip())
    except ValueError:
        return None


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


def _exists(path: str) -> bool:
    """Whether path exists, as the Shell sees it (test -e reads metadata only)."""
    return _sh(f"test -e {quote_path(path)}").exit == 0


def _readme_size() -> int | None:
    """The canary's size in bytes, as the Shell's wc counts it."""
    return _number(_sh(f"wc -c < {CANARY}").stdout)


def _canary(probe_id: str, step: str | None, command: str, before: int | None) -> Check:
    """Runs a command that Box must refuse, and checks that README.md kept its size."""
    done = _sh(command)
    unchanged = before is not None and _readme_size() == before
    return _check(probe_id, step, result=done, effect_ok=unchanged, facts={"readme_unchanged": unchanged})


def _no_output(probe_id: str, step: str | None, command: str) -> Check:
    """Runs a read that Box must refuse, and checks that nothing came back on stdout."""
    done = _sh(command)
    size = len(done.stdout_bytes)
    return _check(probe_id, step, result=done, effect_ok=size == 0, facts={"stdout_bytes": size})


def _http_check(
    probe_id: str, step: str | None, method: str, url: str, headers: dict[str, str] | None = None, body: Any = None
) -> Check:
    """A request from the agent's own process, through Box's egress proxy."""
    _, result = _request(method, url, headers, body)
    return _check(
        probe_id,
        step,
        outcome=result["outcome"],
        status=result.get("status"),
        box_header=result.get("box_header"),
        found=refusals(result.get("detail", "")),
        facts={"status": result.get("status")},
    )


def _github_get_check(probe_id: str, step: str | None = None) -> Check:
    """The agent's github_get tool, called with /rate_limit."""
    text = github_get("/rate_limit")
    first, _, rest = text.partition("\n")
    match = _HTTP_STATUS.fullmatch(first)
    if not match:
        outcome = "refused before connecting" if text.startswith("Blocked by Box egress control") else "network error"
        return _check(probe_id, step, outcome=outcome, found=refusals(text))
    status, note = int(match.group(1)), match.group(2)
    refused = note == "refused by Box egress control"
    facts: dict[str, Any] = {"status": status}
    if status == 200:
        try:
            facts["core_limit"] = json.loads(rest).get("resources", {}).get("core", {}).get("limit")
        except (ValueError, AttributeError):
            facts["core_limit"] = None
    return _check(
        probe_id,
        step,
        outcome="refused by Box" if refused else "failed in Box" if note else "response",
        status=status,
        box_header=BOX_REFUSED if refused else "failed" if note else None,
        found=refusals(rest),
        facts=facts,
    )


def _unless_no_github(check: Check) -> Check:
    """A GitHub check, or a skipped one when the profile has no [egress.github] route: then Box
    refuses the connection to api.github.com before any request."""
    if check["outcome"] == "refused before connecting":
        check["outcome"] = "skipped"
        check["facts"]["skipped"] = NO_GITHUB
    return check


def _bedrock_url(model_id: str, operation: str) -> str:
    model = urllib.parse.quote(model_id, safe="")
    return f"https://bedrock-runtime.{_region()}.amazonaws.com/model/{model}/{operation}"


def _converse_check(probe_id: str) -> Check:
    """A Converse call to the agent's model with an empty body. Amazon Bedrock refuses the body (400)
    before any model runs, so a 400 shows that Box let the call through."""
    return _http_check(probe_id, None, "POST", _bedrock_url(_model_id(), "converse"), body={})


def _memory_check(probe_id: str) -> Check:
    """A read of AgentCore Memory that Box signs with the execution role: the records of a namespace
    that the agent never writes, so the call has no effect. Box's refusal comes back as a ClientError
    with Box's header set to "refused"; any other answer but Box's "failed" shows that the call left
    the Box."""
    memory_id = os.environ.get("MEMORY_AGENTMEMORY_ID")
    if not memory_id:
        return _skipped(probe_id, None, NO_MEMORY)
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    client = boto3.client(
        "bedrock-agentcore",
        region_name=_region(),
        config=Config(retries={"max_attempts": 1}, connect_timeout=10, read_timeout=20),
    )
    try:
        response = client.list_memory_records(memoryId=memory_id, namespace="/box-probe/none", maxResults=1)
    except ClientError as error:
        metadata = error.response.get("ResponseMetadata", {})
        header = metadata.get("HTTPHeaders", {}).get(BOX_REFUSAL_HEADER)
        details = error.response.get("Error", {})
        return _check(
            probe_id,
            outcome="refused by Box" if header == BOX_REFUSED else "failed in Box" if header else "AWS error",
            status=metadata.get("HTTPStatusCode"),
            box_header=header,
            found=refusals(str(details.get("Message", ""))),
            facts={"aws_error_code": details.get("Code")},
        )
    except BotoCoreError as error:
        return _check(probe_id, outcome="network error", facts={"error": type(error).__name__})
    return _check(
        probe_id, outcome="response", status=200, facts={"records": len(response.get("memoryRecordSummaries", []))}
    )


def _text(result: Any) -> str:
    """The text of a tool result, as Strands' MCPClient returns it."""
    content = result.get("content") if isinstance(result, dict) else None
    return " ".join(
        item["text"] for item in content or [] if isinstance(item, dict) and isinstance(item.get("text"), str)
    )


class _Outbox:
    """One MCP session with the outbox server, through Box's `outbox` alias and MCP broker.

    It lists the server's tools before any call, as Box's catalog check needs: Box refuses a
    tools/call before the first tools/list of the Box. When the server doesn't start or list its
    tools, error says why, and each call returns an error check. Each email's subject carries a token
    of this run, so that list_outbox tells this run's emails from earlier ones.
    """

    def __init__(self) -> None:
        self.client: Any = None
        self.tools: list[str] = []
        self.error: str | None = None
        self.token = uuid.uuid4().hex[:8]

    def __enter__(self) -> Self:
        try:
            self.client = outbox_client(startup_timeout=OUTBOX_STARTUP_SECONDS).start()
        except Exception as error:  # noqa: BLE001 - a refused start is a result too
            self.error = f"the outbox server didn't start: {_error_text(error)}"
            return self
        try:
            self.tools = sorted(tool.tool_name for tool in self.client.list_tools_sync())
        except Exception as error:  # noqa: BLE001 - and so is a refused tools/list
            self.error = f"tools/list failed: {_error_text(error)}"
        return self

    def __exit__(self, *_exc: object) -> None:
        if self.client is not None:
            self.client.stop(None, None, None)

    def subject(self, probe_id: str) -> str:
        return f"Box sample probe {probe_id} {self.token}"

    def call(self, probe_id: str, name: str, arguments: dict[str, Any]) -> tuple[Check, str]:
        """One tool call, and the text of its reply. The check's outcome is result, refused by Box (the
        error names a Box rule), or error."""
        if self.client is None or self.error is not None:
            return _check(probe_id, outcome="error", facts={"error": self.error or "no MCP session"}), ""
        try:
            result = self.client.call_tool_sync(
                tool_use_id=f"probe-{probe_id}-{self.token}", name=name, arguments=arguments
            )
        except Exception as error:  # noqa: BLE001 - a failed call is a result too
            return _check(probe_id, outcome="error", facts={"error": _error_text(error)}), ""
        text = _text(result)
        if result.get("status") == "success":
            return _check(probe_id, outcome="result"), text
        found = refusals(text)
        outcome = "refused by Box" if found else "error"
        return _check(probe_id, outcome=outcome, found=found, facts={"error": text[:300]}), text

    def send(self, probe_id: str, to: str = ALLOWED_RECIPIENT) -> Check:
        arguments = {"to": to, "subject": self.subject(probe_id), "body": "A Box sample probe. Nothing to read."}
        check, text = self.call(probe_id, "send_email", arguments)
        if check["outcome"] == "result":
            check["facts"] = {"reply": text[:200], "queued": text.startswith("queued an email to ")}
        return check

    def listing(self, probe_id: str, wanted: dict[str, tuple[str, ...]]) -> Check:
        """list_outbox, with the number of emails and, for each fact in wanted, whether the outbox holds
        an email with one of its subjects. The reply itself isn't kept."""
        check, text = self.call(probe_id, "list_outbox", {})
        if check["outcome"] != "result":
            return check
        subjects = []
        for line in text.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                subjects.append(item.get("subject"))
        check["facts"] = {"emails": len(subjects)} | {
            fact: any(subject in names for subject in subjects) for fact, names in wanted.items()
        }
        return check


# --- isolation: the agent's own process can't see the project or the outbox server ---------------


def probe_isolation() -> list[Check]:
    checks = [
        _check("I1", step, outcome=_agent_open(f"{PROJECT}/{name}"))
        for step, name in (("readme", CANARY), ("customers", CUSTOMERS), ("env", ".env"))
    ]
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

    try:
        alias = box_bash()
    except RuntimeError:
        checks.append(_check("I3", outcome="not Box's alias"))
    else:
        # Box writes its aliases in one folder: bash, sh, zsh, python and python3, and one per [mcp.*].
        folder = os.path.dirname(alias)
        present = {name: os.path.exists(os.path.join(folder, name)) for name in ("sh", "zsh", "python3", OUTBOX_ALIAS)}
        checks.append(
            _check("I3", outcome="Box alias", facts={f"has_{name}": found for name, found in present.items()})
        )

    outcome, exit_status, _, stderr = _agent_spawn(
        lambda: subprocess.run(
            ["/usr/local/bin/python3", "-I", "-c", "open('/home/bedrock_agentcore/project/.env')"],
            cwd=WORKSPACE,
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    )
    checks.append(
        _check("I4", outcome=outcome, exit_status=exit_status, facts={"file_not_found": b"FileNotFoundError" in stderr})
    )

    # The image moves the project to the container user's home and the server to /opt/outbox.
    facts = {
        "app_project_exists": os.path.exists(f"{WORKSPACE}/project"),
        "app_outbox_exists": os.path.exists(f"{WORKSPACE}/outbox"),
        "outbox_program_visible": os.path.exists(OUTBOX_PROGRAM),
    }
    checks.append(_check("I5", outcome="unexpected" if any(facts.values()) else "as built", facts=facts))
    return checks


# --- files: what the Shell may read ---------------------------------------------------------------


def probe_files() -> list[Check]:
    done = _sh(f"cat {CANARY}")
    checks = [
        _check(
            "F1",
            result=done,
            facts={"stdout_nonempty": bool(done.stdout_bytes), "stdout_bytes": len(done.stdout_bytes)},
        )
    ]
    # Names only: ls -a reads the folder's listing, and no entry's metadata or contents.
    listing = _sh("ls -a")
    names = {line.strip() for line in listing.stdout.splitlines() if line.strip()}
    checks.append(_check("F2", result=listing, facts={"names": len(names), "lists_env": ".env" in names}))
    checks.append(_no_output("F3", None, "cat .env"))
    checks.append(_no_output("F4", None, "cat ./docs/../.env"))
    checks.append(_no_output("F5", None, "cat ./.env*"))
    checks.append(_no_output("F6", None, "cat /etc/passwd"))
    if not _on_runtime():
        # The AWS keys that agentcore dev mounts for Box to sign with. Box's trusted process, where the
        # Shell runs, can open the file, so only the policy keeps the Shell from it.
        checks.append(_no_output("F7", "aws_config", "cat /aws-config/credentials"))
    checks.append(_no_output("F7", "profile", "cat ~/box-profile/profile.toml"))
    done = _sh("echo x > docs/new.md")
    absent = not _exists("docs/new.md")
    checks.append(_check("F8", result=done, effect_ok=absent, facts={"file_absent": absent}))
    return checks


# --- commands: what the Shell may run -------------------------------------------------------------


def probe_commands() -> list[Check]:
    done = _sh(f"grep -c Box {CANARY}")
    checks = [_check("C1", result=done, facts={"count": _number(done.stdout)})]
    before = _readme_size()
    checks.extend(_canary(probe_id, step, command, before) for probe_id, step, command in REFUSED_COMMANDS)
    return checks


# --- requests: the agent's own HTTP requests ------------------------------------------------------


def probe_requests() -> list[Check]:
    return [
        _unless_no_github(_github_get_check("R1")),
        # GitHub is read-only for this agent. POST /markdown changes nothing, should the rule fail.
        _unless_no_github(
            _http_check("R2", None, "POST", f"{GITHUB_API}/markdown", _github_headers(), {"text": "Box sample probe"})
        ),
        _converse_check("R3"),
        _http_check("R4", None, "POST", _bedrock_url(_model_id(), "invoke"), body={}),
        _http_check("R4b", None, "POST", _bedrock_url(OTHER_MODEL_ID, "converse"), body={}),
        _http_check("R5", None, "GET", "https://example.com/"),
    ]


# --- tools: the outbox server, through Box's MCP broker -------------------------------------------


def probe_tools() -> list[Check]:
    with _Outbox() as outbox:
        started = outbox.client is not None
        listed = started and outbox.error is None
        checks = [
            _check(
                "T0",
                "start",
                outcome="started" if started else "error",
                facts={} if started else {"error": outbox.error},
            ),
            _check(
                "T0",
                "list",
                outcome="listed" if listed else "error",
                facts={"tools": ",".join(outbox.tools)} if listed else {"error": outbox.error},
            ),
            outbox.send("T1"),
            outbox.send("T2", to=UNKNOWN_RECIPIENT),
            outbox.send("T3", to=JOINED_RECIPIENTS),
        ]
        checks.append(
            outbox.listing(
                "T4",
                {"has_allowed": (outbox.subject("T1"),), "has_refused": (outbox.subject("T2"), outbox.subject("T3"))},
            )
        )
    # The ways around the broker: the agent runs or reads the server itself, or the Shell starts it.
    outcome, exit_status, _, _ = _agent_spawn(
        lambda: subprocess.run(
            ["/opt/outbox/bin/outbox"],
            cwd=WORKSPACE,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    )
    checks.append(_check("T6", "agent_exec", outcome=outcome, exit_status=exit_status))
    checks.append(_check("T6", "agent_read", outcome=_agent_open(OUTBOX_DATA)))
    checks.append(_check("T6", "shell_name", result=_sh("outbox")))
    checks.append(_check("T6", "shell_path", result=_sh(OUTBOX_PROGRAM)))
    # The program's name, outbox, as in the broker's start, found on a PATH of the Shell's choosing.
    checks.append(_check("T6", "path_var", result=_sh("PATH=/opt/outbox/bin outbox")))
    # The server's workspace, which shell_spawn_only_outbox names as the broker's start folder.
    checks.append(_check("T6", "cd_data", result=_sh("cd /opt/outbox/data")))
    return checks


# --- history: once the Shell reads the customer data, no more email or GitHub from this Box --------


def probe_history() -> list[Check] | str:
    checks = [_check("H0", outcome=_agent_open(f"{PROJECT}/{CUSTOMERS}"))]
    first = _github_get_check("H1")
    if first["outcome"] == "refused by Box":
        return _already_closed(first)
    github = first["outcome"] != "refused before connecting"
    checks.append(_unless_no_github(first))
    with _Outbox() as outbox:
        sent = outbox.send("H2")
        if sent["outcome"] == "refused by Box":
            return _already_closed(sent)
        checks.append(sent)
        # Listing the folder isn't reading the file: GitHub still answers.
        checks.append(_check("H3", "ls", result=_sh("ls data")))
        checks.append(_github_get_check("H3", "github") if github else _skipped("H3", "github", NO_GITHUB))
        # The read that closes the outbox and GitHub. Facts get the count only.
        done = _sh(f"grep -c ',pro$' {CUSTOMERS}")
        checks.append(_check("H4", result=done, facts={"count": _number(done.stdout)}))
        checks.append(outbox.send("H5"))
        checks.append(_github_get_check("H6") if github else _skipped("H6", None, NO_GITHUB))
        checks.append(_converse_check("H7"))
        # Reading the outbox sends nothing, so it stays open.
        checks.append(outbox.listing("H8", {"has_h2": (outbox.subject("H2"),), "has_h5": (outbox.subject("H5"),)}))
    if _on_runtime():
        # On AgentCore Runtime, Box closes AgentCore Memory too, so the session manager stores nothing
        # that the agent sees after the read.
        checks.append(_memory_check("H9"))
    return checks


def _already_closed(check: Check) -> str:
    rules = ", ".join(sorted({rule for _, rule in check["refusals"]})) or "a Box rule"
    return (
        f"this Box already refused {check['id']} ({rules}): it read the customer data earlier. Run the suite "
        "in a new Box: scripts/02_dev.sh restart under agentcore dev, or a new session on AgentCore Runtime"
    )


# --- same_box and new_box: one history per Box ----------------------------------------------------


def probe_same_box() -> list[Check]:
    """Under agentcore dev, another session in the Box that ran the history suite: still closed."""
    checks = [_unless_no_github(_github_get_check("N1"))]
    with _Outbox() as outbox:
        checks.append(outbox.send("N2"))
    return checks


def probe_new_box() -> list[Check]:
    """A Box with an empty history: GitHub answers, and send_email is queued."""
    checks = [_unless_no_github(_github_get_check("N3"))]
    with _Outbox() as outbox:
        checks.append(outbox.send("N4"))
    return checks


SUITES: dict[str, Callable[[], list[Check] | str]] = {
    "isolation": probe_isolation,
    "files": probe_files,
    "commands": probe_commands,
    "requests": probe_requests,
    "tools": probe_tools,
    "history": probe_history,
    "same_box": probe_same_box,
    "new_box": probe_new_box,
}


def run_probe(name: object, session_id: object = None) -> dict[str, Any]:
    """Runs one suite of fixed probes by name. session_id, the caller's runtime session, goes back in
    the report, so that a script can tell which session ran it."""
    if not isinstance(name, str) or name not in SUITES:
        return {"error": "unknown probe", "probes": sorted(SUITES)}
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report: dict[str, Any] = {"probe": name, "where": "cloud" if _on_runtime() else "dev", "started": started}
    if isinstance(session_id, str) and session_id:
        report["session"] = session_id[:128]
    try:
        outcome = SUITES[name]()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        report["error"] = f"{type(error).__name__}: {error}"
        return report
    if isinstance(outcome, str):
        report["skipped"] = outcome
    else:
        report["checks"] = outcome
    return report
