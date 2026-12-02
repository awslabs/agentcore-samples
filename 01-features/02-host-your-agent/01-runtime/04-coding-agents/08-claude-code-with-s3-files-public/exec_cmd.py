"""Run a shell command in a running Runtime session and stream its output.

Usage:
    python exec_cmd.py --session <runtime-session-id> "ls -R /mnt/s3files/skills"
"""

from __future__ import annotations

import argparse
import shlex

from common import data, load_runtime


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", required=True, help="Runtime session ID")
    ap.add_argument("command", nargs="+")
    args = ap.parse_args()

    resp = data().invoke_agent_runtime_command(
        agentRuntimeArn=load_runtime()["runtime_arn"],
        runtimeSessionId=args.session,
        # The command is not run by a shell; wrap it so pipes, ; and ~ work.
        body={"command": f"/bin/bash -c {shlex.quote(' '.join(args.command))}"},
    )
    print(f"Request ID: {resp['ResponseMetadata'].get('RequestId', 'N/A')}\n")
    for event in resp["stream"]:
        delta = event.get("chunk", {}).get("contentDelta", {})
        print(delta.get("stdout", ""), end="", flush=True)
        print(delta.get("stderr", ""), end="", flush=True)


if __name__ == "__main__":
    main()
