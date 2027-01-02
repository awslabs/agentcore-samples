"""The agent's two Box aliases: Box's Shell, through the `bash` alias, and the outbox MCP server,
through the `outbox` alias. Box puts both on the agent's PATH. This module holds both clients, the
`shell` tool, and the parser for the refusals that Box's Shell, its egress proxy and its MCP broker
report.

The shell tool hands text that the model chose to a shell, so this module states why that text
reaches only Box's Shell, where a policy decides it:

1. run_in_project() makes the only subprocess call in this module, and its argv[0] is box_bash():
   the box's bash alias, or an error.
2. The alias forwards the text to Strands Shell, which runs in Box's trusted process. The Shell
   parses, expands and resolves the text, then asks the policy about each command it runs
   (shell:exec), each program outside the Shell (shell:spawn) and each file operation, on the path
   with every link resolved (fs:read, fs:write, fs:delete, fs:move).
3. The agent's own sandbox has no /bin/bash and no /usr/bin/env, so no other shell can run the text.
4. No program outside the Shell runs: shell_spawn_only_outbox refuses every spawn but the broker's
   start of the outbox server, and the agent's grants cover none of /opt/outbox.
5. Box records every decision.

The project lives in the container user's home, which the agent's own process can't see. So each
call starts in the workspace, /app, and changes to the project first.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from strands import tool

if TYPE_CHECKING:
    from strands.tools.mcp import MCPClient

# The container user's home: `useradd -m -u 1000 bedrock_agentcore` in the CLI's Box Dockerfile.
CONTAINER_HOME = "/home/bedrock_agentcore"
# The support project. The image moves it here from /app, outside the agent's own view.
PROJECT = f"{CONTAINER_HOME}/project"
# The folder box starts in, which the agent's own process can enter.
WORKSPACE = "/app"

# Above the profile's [limits] shell.timeout of 120 s plus Box's 5 s backup deadline, so that Box
# stops a slow command first.
SHELL_TIMEOUT_SECONDS = 150
# Limits on what the model sends. They're counted in UTF-8 bytes, one per character for ASCII text.
# Box's own limit is higher: 256 KiB of command text.
MAX_COMMAND_CHARS = 4096
MAX_PATH_CHARS = 512
# How much of a command's output goes back to the model.
MAX_OUTPUT_CHARS = 20000
# Refusal lines kept at the top of a result; further ones are counted.
MAX_REFUSAL_LINES = 50

# The commands of Box's Shell that the policy permits (shell_commands in policy/policy.dw). Nothing
# here writes, deletes or moves a file, and no program outside the Shell is on the list.
SHELL_COMMANDS = (
    "cd",
    "pwd",
    "ls",
    "cat",
    "head",
    "tail",
    "grep",
    "wc",
    "sort",
    "uniq",
    "cut",
    "tr",
    "find",
    "xargs",
    "test",
    "[",
    "echo",
    "printf",
    "true",
    "false",
    "exit",
)
# The words that the tool's pre-filter accepts where a command starts.
ALLOWED_COMMANDS = frozenset(SHELL_COMMANDS)

# The alias that Box writes for [mcp.outbox]: the file name of the profile's command[0],
# /opt/outbox/bin/outbox.
OUTBOX_ALIAS = "outbox"

# Characters that can hide text from a reader: C0 and C1 controls other than tab and newline, DEL,
# the soft hyphen, the combining grapheme joiner, the Arabic letter mark, the Hangul fillers, the
# Mongolian vowel separator, zero-width characters and marks, the line and paragraph separators,
# bidirectional embeddings, overrides and isolates, the word joiner and invisible operators, the
# deprecated format characters, the variation selectors, the byte order mark, and the tag
# characters, which can spell a hidden copy of ASCII text.
HIDDEN = frozenset(
    [chr(code) for code in range(0x20) if code not in (0x09, 0x0A)]
    + [chr(code) for code in range(0x80, 0xA0)]
    + ["\x7f", "\u00ad", "\u034f", "\u061c", "\u115f", "\u1160", "\u180e", "\u3164", "\uffa0"]
    + [chr(code) for code in range(0x200B, 0x2010)]
    + [chr(code) for code in range(0x2028, 0x202F)]
    + [chr(code) for code in range(0x2060, 0x2065)]
    + [chr(code) for code in range(0x2066, 0x2070)]
    + [chr(code) for code in range(0xFE00, 0xFE10)]
    + ["\ufeff"]
    + [chr(code) for code in range(0xE0000, 0xE0080)]
    + [chr(code) for code in range(0xE0100, 0xE01F0)]
)

# A denial, as the Shell prints it on stderr, as Box's egress gateway puts it in a 403 body, and as
# Box's MCP broker puts it in a tool call's error (the target is then '<server>/<tool>'):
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

_BOX_ALIAS = re.compile(r"[^/]+/box/bin/bash")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_OPERATOR_CHARS = frozenset(";&|()<>")
# Tokens after which a new command starts.
_SEPARATORS = frozenset({";", "&&", "||", "|", "("})
_REDIRECTIONS = frozenset({"<", ">", ">>", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>"})
# find's actions that run a command, and xargs' short options that take a separate value. A long
# option of xargs is accepted only as --name=value, or as -- before the command: GNU xargs reads the
# next word as the value of --delimiter or of any abbreviation of it.
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_XARGS_OPTIONS_WITH_VALUE = frozenset({"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s"})


class ToolRefused(ValueError):
    """The tool refused the model's input before sending anything to Box."""


@dataclass(frozen=True)
class ShellResult:
    """What one call to Box's Shell returned."""

    exit: int
    stdout: str
    stderr: str
    stdout_bytes: bytes = b""


def box_bash() -> str:
    """Returns the box's bash alias, or raises RuntimeError when bash is anything else."""
    found = shutil.which("bash")
    home = os.environ.get("HOME", "")
    real = os.path.realpath(found) if found else ""
    prefix = f"{home.rstrip('/')}/.strands/box/r/"
    if not home or not real.startswith(prefix) or not _BOX_ALIAS.fullmatch(real[len(prefix) :]):
        raise RuntimeError("bash is not Box's Shell alias; refusing to run a command outside Box")
    return real


def run_in_project(command: str, stdin: str | None = None) -> ShellResult:
    """Runs one command in the project through Box's Shell, and returns its exit status and output.

    The call starts in the workspace, /app, because the agent's own process can't enter the project.
    The first line changes to the project; when that fails, nothing else runs and the exit status is
    126. stdin, when given, is the command's standard input; otherwise it reads nothing.
    """
    script = f"cd {PROJECT} || exit 126\n{command}"
    io: dict[str, object] = {"input": stdin.encode("utf-8")} if stdin is not None else {"stdin": subprocess.DEVNULL}
    try:
        done = subprocess.run(
            [box_bash(), "-c", script],
            cwd=WORKSPACE,
            env={**os.environ, "PWD": WORKSPACE},
            capture_output=True,
            timeout=SHELL_TIMEOUT_SECONDS,
            check=False,
            **io,
        )
    except subprocess.TimeoutExpired:
        return ShellResult(124, "", f"the tool stopped the command after {SHELL_TIMEOUT_SECONDS} s")
    except OSError as error:
        return ShellResult(125, "", f"the tool couldn't start Box's Shell: {type(error).__name__}: {error}")
    return ShellResult(
        done.returncode,
        done.stdout.decode("utf-8", "replace"),
        done.stderr.decode("utf-8", "replace"),
        done.stdout,
    )


def check_text(value: object, *, name: str, limit: int, multiline: bool = False) -> str | None:
    """Returns why value isn't acceptable text for the tool, or None when it is.

    The text must be a string of at most limit UTF-8 bytes, with no hidden or control character
    other than tab, and with no line break unless multiline is set.
    """
    if not isinstance(value, str):
        return f"{name} must be text"
    size = len(value.encode("utf-8", "surrogatepass"))
    if size > limit:
        return f"{name} is too long: {size} bytes, and the limit is {limit}"
    for character in value:
        if character in HIDDEN:
            return f"{name} contains a hidden or control character (U+{ord(character):04X})"
        if 0xD800 <= ord(character) <= 0xDFFF:
            return f"{name} contains an invalid character (U+{ord(character):04X})"
        if character == "\n" and not multiline:
            return f"{name} must be one line"
    return None


def quote_path(path: object) -> str:
    """Returns path quoted for the Shell, or raises ToolRefused.

    A leading ~/ names the container user's home, and a relative path gets ./ in front, so that no
    path reads as an option. The path is never resolved here: Box decides each file operation on the
    path with every link resolved.
    """
    if not isinstance(path, str):
        raise ToolRefused("path must be text")
    reason = check_text(path, name="path", limit=MAX_PATH_CHARS)
    if reason:
        raise ToolRefused(reason)
    if not path.strip():
        raise ToolRefused("path is empty")
    if path == "~":
        spelled = CONTAINER_HOME
    elif path.startswith("~/"):
        spelled = CONTAINER_HOME + path[1:]
    elif path.startswith(("/", "./", "../")) or path in (".", ".."):
        spelled = path
    else:
        spelled = "./" + path
    return shlex.quote(spelled)


def _tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _is_operator(token: str) -> bool:
    return bool(token) and all(character in _OPERATOR_CHARS for character in token)


def prefilter(command: str) -> str | None:
    """Returns why the tool refuses a free-form command before sending it to Box, or None.

    Defence in depth only: Box's policy is the boundary. The tool accepts one line with simple
    commands joined by ;, &&, || and |, and redirections, where each word that starts a command
    (also the word after xargs' options or after find's -exec) is one of ALLOWED_COMMANDS. It
    reads the words as written: a variable's value, xargs' input or xargs -I can make the Shell
    run another command, as in `find . ${X:--exec} rm {} +`, and only Box's policy decides it.
    """
    reason = check_text(command, name="command", limit=MAX_COMMAND_CHARS)
    if reason:
        return reason
    if not command.strip():
        return "the command is empty"
    if "`" in command or "$(" in command:
        return "command substitution isn't accepted here; run each command on its own"
    if "<(" in command or ">(" in command:
        return "process substitution isn't accepted here; run each command on its own"
    try:
        tokens = _tokens(command)
    except ValueError:
        return "the command has unbalanced quotes"
    expect = "command"  # "command", "args", or "target" (the file of a redirection)
    # find_active: a find runs in this command, so each of its -exec actions starts a command, also
    # after the command that an earlier -exec started. after_find: the last separator ended one.
    find_active = after_find = False
    xargs_options = False
    skip_value = False
    for token in tokens:
        if expect == "target":
            if _is_operator(token):
                return f"`{token}` can't follow a redirection; name a file"
            expect = "args"
            continue
        if _is_operator(token):
            xargs_options = skip_value = False
            if token in _SEPARATORS:
                if expect == "command" and token != "(":
                    return f"`{token}` must follow a command"
                expect, after_find, find_active = "command", find_active, False
            elif token == ")":
                if expect == "command":
                    return "`)` must follow a command"
                expect = "args"
            elif token == "&":
                return "background jobs (`&`) aren't accepted here; run one command at a time"
            elif token in _REDIRECTIONS:
                if expect == "command":
                    return "a command can't start with a redirection"
                expect = "target"
            else:
                return f"the shell syntax `{token}` isn't accepted here"
            continue
        if expect == "command":
            if token == "!":
                continue
            if _ASSIGNMENT.match(token):
                return f"setting a variable before a command (`{_clipped(token.split('=')[0], 40)}=...`) isn't accepted here"
            if after_find and token in _FIND_EXEC:
                return "the tool reads each `;` as the end of a command, quoted or not: end find's -exec with + instead"
            if token not in ALLOWED_COMMANDS:
                return f"`{_clipped(token, 40)}` is not one of the commands this tool runs: {', '.join(sorted(ALLOWED_COMMANDS))}"
            expect = "args"
            find_active = find_active or token == "find"
            xargs_options = token == "xargs"
            continue
        if skip_value:
            skip_value = False
        elif xargs_options:
            if token == "--":
                # The end of xargs' options: the next word is the command.
                xargs_options, expect = False, "command"
                continue
            if token.startswith("--") and "=" not in token:
                return f"give xargs' long option `{_clipped(token, 40)}` as --name=value, or use its short form"
            if token.startswith("-") and token != "-":
                skip_value = token in _XARGS_OPTIONS_WITH_VALUE
                continue
            # The command that xargs runs.
            if token not in ALLOWED_COMMANDS:
                return f"`{_clipped(token, 40)}` is not one of the commands this tool runs, also when xargs runs it"
            find_active = find_active or token == "find"
            xargs_options = token == "xargs"
        elif find_active and token in _FIND_EXEC:
            expect = "command"
    if expect == "target":
        return "a redirection needs a file name"
    if tokens and tokens[-1] in ("|", "&&", "||", "("):
        return f"the command can't end with `{tokens[-1]}`"
    return None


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


def visible(text: str) -> str:
    """Spells each hidden or control character as [U+XXXX], so that text from a file can't hide words."""
    if not any(character in HIDDEN for character in text):
        return text
    return "".join(f"[U+{ord(character):04X}]" if character in HIDDEN else character for character in text)


def format_result(result: ShellResult) -> str:
    """Formats a Shell result for the model: Box's refusals first, then the exit status and output.

    Only stderr is read for refusals, where the Shell prints them. The output is cut to
    MAX_OUTPUT_CHARS characters, keeping the refusal lines and the exit status.
    """
    unique: list[tuple[str, str]] = []
    for item in refusals(result.stderr):
        if item not in unique:
            unique.append(item)
    lines = [
        f"Refused by Box policy: {_clipped(rule, 100)} on {_clipped(target, 200)}"
        for target, rule in unique[:MAX_REFUSAL_LINES]
    ]
    if len(unique) > MAX_REFUSAL_LINES:
        lines.append(f"Refused by Box policy: {len(unique) - MAX_REFUSAL_LINES} more operations")
    lines.append(f"exit {result.exit}")
    head = "\n".join(lines) + "\n"
    body = visible(result.stdout)
    if result.stderr:
        if body and not body.endswith("\n"):
            body += "\n"
        body += "[stderr]\n" + visible(result.stderr)
    if not body:
        body = "(no output)"
    if len(head) + len(body) > MAX_OUTPUT_CHARS:
        note = "\n[cut: the output has {total} characters, and the first {shown} are shown]"
        longest = len(note.format(total=len(body), shown=len(body)))
        shown = max(0, MAX_OUTPUT_CHARS - len(head) - longest)
        body = body[:shown] + note.format(total=len(body), shown=shown)
    return head + body


def _clipped(text: str, limit: int) -> str:
    text = visible(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


# --- The tool and the MCP client -------------------------------------------------------------------


@tool
def shell(command: str) -> str:
    """Run one read-only shell command in the project folder, ~/project, such as `ls -a`,
    `head -n 5 README.md` or `grep -c pro data/customers.csv`.

    The command runs in Box's Shell, where a policy decides each command and each file it reads.
    It must be one line of simple commands joined by ;, &&, || or |, with no command substitution
    and no background jobs.

    Args:
        command: The command line. Paths are relative to ~/project.
    """
    reason = prefilter(command)
    if reason:
        print(f"strands-box-sample: tool refused: {visible(reason)}", file=sys.stderr, flush=True)
        return f"Refused by the tool before Box: {reason}"
    return format_result(run_in_project(command))


def outbox_client(**options: Any) -> MCPClient:
    """A Strands MCP client for the outbox server, which Box's MCP broker starts in a sandbox of its own.

    The profile's [mcp.outbox] command is ["/opt/outbox/bin/outbox"], so Box puts an alias named
    `outbox`, the file name of command[0], on the agent's PATH. The client runs the alias with the
    profile's arguments, none. With other arguments the alias looks for an ordinary program of that
    name, and finds none (exit 127). The alias finds Box's broker from its own location, so the MCP
    SDK's short default environment is enough. options go to MCPClient, such as
    continue_on_error=True or startup_timeout=60.
    """
    from mcp import StdioServerParameters, stdio_client
    from strands.tools.mcp import MCPClient

    return MCPClient(lambda: stdio_client(StdioServerParameters(command=OUTBOX_ALIAS, args=[])), **options)
