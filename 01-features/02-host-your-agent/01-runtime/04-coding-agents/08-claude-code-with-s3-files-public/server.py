"""Claude Code as an HTTP agent on AgentCore Runtime V2, with a build warmup hook.

Routes
  GET  /ping          Healthy, or HealthyBusy while a prompt is running.
  POST /invocations   {"prompt": "...", "sessionId": "<optional Claude Code session>"}
                      Runs `claude -p` and returns {"response", "sessionId"}.
  POST /warmup        The V2 build hook (hooksConfiguration.build.warmup).
  GET  /warmup-state  Which warmup calls this process saw.

Skills: ~/.claude/skills is a symlink to /mnt/s3files/skills (see Dockerfile), so every
session of this Runtime reads and writes the same skills on the S3 Files mount.

Warmup: the platform calls POST /warmup twice while it builds the Runtime, with the
header X-Amzn-Bedrock-AgentCore-Runtime-Warmup-Type:
  memory  on the build VM, right before the snapshot that every session restores.
  disk    afterwards, on a validate VM that is not snapshotted.
With WARMUP_MODE=pin, the memory call maps every file of the Claude Code install,
touches each page and keeps the mappings open. Mapped pages are RAM, so they are in
the snapshot, and a restored session's `claude` finds them already in memory instead
of paying V2's slow first read from the image. Both calls share a fixed 120 s budget
and a non-2xx answer fails the build, so the handler always answers 200.

The warmup never touches /mnt/s3files: the file system is mounted per session, not
during the build.
"""

from __future__ import annotations

import ctypes
import json
import mmap
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
HOME = "/home/agent"
MOUNT_PATH = os.environ.get("MOUNT_PATH", "/mnt/s3files")
SKILLS_DIR = os.path.join(MOUNT_PATH, "skills")
CLAUDE = os.environ.get("CLAUDE_BIN", "/opt/claude-code/bin/claude")
MODEL = os.environ.get("CLAUDE_MODEL", "global.anthropic.claude-sonnet-5-5")
CLAUDE_TIMEOUT_S = 300
MAX_BODY_BYTES = 1 << 20  # reject request bodies over 1 MiB
SESSION_ID_RE = re.compile(r"[A-Za-z0-9-]{1,64}")  # Claude Code session IDs are UUIDs

WARMUP_MODE = os.environ.get("WARMUP_MODE", "off")
WARMUP_TYPE_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Warmup-Type"
PIN_TREES = os.environ.get("PIN_TREES", "/opt/claude-code").split(":")
WARMUP_DEADLINE_S = 100  # leave room in the platform's 120 s budget


def log(event: str, **fields) -> None:
    # stdout goes to the Runtime's log group; build-time calls land in build-logs-*.
    print(json.dumps({"event": event, **fields}), flush=True)


def ms_since(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


# ── /invocations ─────────────────────────────────────────────────────────────

_busy_lock = threading.Lock()
_busy = 0
_status = ("Healthy", int(time.time()))


def _set_busy(delta: int) -> None:
    global _busy, _status
    with _busy_lock:
        _busy += delta
        state = "HealthyBusy" if _busy else "Healthy"
        if state != _status[0]:
            _status = (state, int(time.time()))


def run_claude(prompt: str, session_id: str | None) -> dict:
    # The ~/.claude/skills symlink points here; create it on first use of the mount.
    os.makedirs(SKILLS_DIR, exist_ok=True)
    args = [CLAUDE, "-p", "--dangerously-skip-permissions", "--output-format", "json", "--model", MODEL]
    args += ["--resume", session_id] if session_id else ["--continue"]

    # The prompt goes through stdin, never argv, so it cannot be parsed as a CLI flag.
    start = time.monotonic()
    # check=False: the exit code is handled below.
    proc = subprocess.run(
        args,
        input=prompt,
        capture_output=True,
        text=True,
        cwd=HOME,
        env={**os.environ, "HOME": HOME},
        timeout=CLAUDE_TIMEOUT_S,
        check=False,
    )
    log("claude", exit=proc.returncode, ms=ms_since(start), resume=bool(session_id))
    if proc.returncode != 0:
        # Details go to the Runtime's logs, not to the caller.
        log("claude_stderr", stderr=proc.stderr.strip()[-2000:])
        raise RuntimeError(f"claude exited with code {proc.returncode}")
    try:
        parsed = json.loads(proc.stdout)
        return {"response": parsed.get("result", proc.stdout.strip()), "sessionId": parsed.get("session_id")}
    except json.JSONDecodeError:
        return {"response": proc.stdout.strip(), "sessionId": None}


# ── /warmup ──────────────────────────────────────────────────────────────────

_warmup_lock = threading.Lock()
_warmup_calls: list[dict] = []
# Kept for the life of the process: closing a mapping would let its pages go.
_pins: list[mmap.mmap] = []


def _files(roots: list[str]):
    """Each regular, non-empty file under roots once (hardlinks count once)."""
    seen = set()
    for root in roots:
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                path = os.path.join(dirpath, name)
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                st = os.stat(path)
                if st.st_size and st.st_ino not in seen:
                    seen.add(st.st_ino)
                    yield path, st.st_size


def pin(roots: list[str], deadline: float) -> dict:
    """Map every file, fault in every page, keep the mappings."""
    start, files, size, page = time.monotonic(), 0, 0, mmap.PAGESIZE
    for path, length in _files(roots):
        if time.monotonic() > deadline:
            break
        with open(path, "rb") as f:
            m = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)
        m.madvise(mmap.MADV_WILLNEED)
        for offset in range(0, length, page):
            m[offset]
        _pins.append(m)
        files, size = files + 1, size + length
    result = {"files": files, "bytes": size, "ms": ms_since(start)}
    # A non-root user usually gets ENOMEM here; the mappings still hold the pages.
    libc = ctypes.CDLL(None, use_errno=True)
    result["mlock"] = "ok" if libc.mlockall(1) == 0 else os.strerror(ctypes.get_errno())
    return result


def read_all(roots: list[str], deadline: float) -> dict:
    start, files, size = time.monotonic(), 0, 0
    for path, _length in _files(roots):
        if time.monotonic() > deadline:
            break
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                size += len(chunk)
        files += 1
    return {"files": files, "bytes": size, "ms": ms_since(start)}


def run_cli_once() -> dict:
    start = time.monotonic()
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "DISABLE_AUTOUPDATER": "1"}
    try:
        proc = subprocess.run([CLAUDE, "--version"], capture_output=True, text=True, env=env, timeout=60, check=False)
        return {"ms": ms_since(start), "exit": proc.returncode, "out": proc.stdout.strip()[:80]}
    except Exception as exc:  # noqa: BLE001 - recorded, never fatal
        return {"ms": ms_since(start), "error": f"{type(exc).__name__}: {exc}"[:200]}


def warmup(kind: str | None) -> dict:
    start = time.monotonic()
    deadline = start + WARMUP_DEADLINE_S
    result: dict = {"type": kind, "mode": WARMUP_MODE}
    try:
        if WARMUP_MODE == "pin" and kind == "memory":
            result["pin"] = pin(PIN_TREES, deadline)
        elif WARMUP_MODE == "pin" and kind == "disk":
            result["read"] = read_all(PIN_TREES, deadline)
            result["cli"] = run_cli_once()
    except Exception as exc:  # noqa: BLE001 - a failed warmup must not fail the build
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
    result["total_ms"] = ms_since(start)
    with _warmup_lock:
        _warmup_calls.append(result)
    log("warmup", **result)
    return result


# ── HTTP ─────────────────────────────────────────────────────────────────────


class Handler(BaseHTTPRequestHandler):
    def _json(self, body: dict, code: int = 200) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/ping":
            state, changed = _status
            self._json({"status": state, "time_of_last_update": changed})
        elif self.path == "/warmup-state":
            with _warmup_lock:
                calls = list(_warmup_calls)
            self._json({"mode": WARMUP_MODE, "calls": calls, "pinned_files": len(_pins)})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path == "/warmup":
            # Always 200: a warmup that could not help must not fail the build.
            self._json(warmup(self.headers.get(WARMUP_TYPE_HEADER)))
            return
        if self.path != "/invocations":
            self._json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY_BYTES:
            self._json({"error": f"body must be 1 to {MAX_BODY_BYTES} bytes of JSON"}, 400)
            return
        try:
            body = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            self._json({"error": "body is not valid JSON"}, 400)
            return
        prompt = body.get("prompt") if isinstance(body, dict) else None
        session_id = body.get("sessionId") if isinstance(body, dict) else None
        if not isinstance(prompt, str) or not prompt.strip():
            self._json({"error": "prompt must be a non-empty string"}, 400)
            return
        if session_id is not None and not (isinstance(session_id, str) and SESSION_ID_RE.fullmatch(session_id)):
            self._json({"error": "sessionId must be a Claude Code session ID"}, 400)
            return

        _set_busy(+1)
        try:
            self._json(run_claude(prompt, session_id))
        except subprocess.TimeoutExpired:
            log("claude_error", error="timeout")
            self._json({"error": f"claude did not finish in {CLAUDE_TIMEOUT_S}s"}, 504)
        except Exception as exc:  # noqa: BLE001 - logged; the caller gets a generic message
            log("claude_error", error=f"{type(exc).__name__}: {exc}"[:500])
            self._json({"error": "the agent failed; see the Runtime logs"}, 500)
        finally:
            _set_busy(-1)

    def log_message(self, format, *args):
        pass


def main() -> None:
    log("start", mode=WARMUP_MODE, model=MODEL, mount=MOUNT_PATH)
    # Threaded, so /ping keeps answering while a prompt or a warmup call runs.
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
