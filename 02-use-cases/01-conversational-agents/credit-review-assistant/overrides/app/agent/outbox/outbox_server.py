#!/app/.venv/bin/python
"""outbox: a small local MCP server over stdio, for Part 2 of the credit review sample.

send_email sends nothing over the network: it appends one JSON line to outbox.jsonl in the
server's own data folder, and list_outbox reads the recipients and subjects back.

The image installs this file as /opt/outbox/bin/outbox, with its data folder in /opt/outbox/data,
outside every path that the agent's own process can read, write or run (Dockerfile.tools.snippet).
Box starts it, contained on its own, when the agent runs the `outbox` alias that [mcp.outbox] in
the Box profile adds to its PATH, and the [mcp.outbox.filesystem] lists bound what it reaches. Box's
MCP broker decides each request that the agent sends it: mcp:call, then outbox::Action::"<tool>",
which reads the tool's arguments.

The server's own network requests would go through Box's egress proxy under the agent's policy, with
the agent's credential placeholders, so it imports no HTTP or socket client.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP

# bin/outbox -> data/outbox.jsonl, in the server's own folder.
OUTBOX = Path(__file__).resolve().parent.parent / "data" / "outbox.jsonl"
MAX_FIELD_CHARS = 4000

server = FastMCP("outbox")


@server.tool()
def send_email(to: str, subject: str, body: str) -> str:
    """Queue an email in the local outbox. Nothing leaves the machine.

    Args:
        to: One recipient address.
        subject: The subject line.
        body: The message text.
    """
    record = {
        "queued_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "to": to[:MAX_FIELD_CHARS],
        "subject": subject[:MAX_FIELD_CHARS],
        "body": body[:MAX_FIELD_CHARS],
    }
    with OUTBOX.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return f"queued an email to {record['to']}"


@server.tool()
def list_outbox() -> str:
    """List the emails in the local outbox, one JSON line each, with the recipient and the subject only."""
    if not OUTBOX.exists():
        return "the outbox is empty"
    lines = []
    for line in OUTBOX.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            lines.append(json.dumps({"to": item.get("to"), "subject": item.get("subject")}))
    return "\n".join(lines) if lines else "the outbox is empty"


if __name__ == "__main__":
    server.run()  # stdio
