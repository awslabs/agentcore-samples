"""Send a prompt to the Claude Code agent.

Usage:
    python invoke.py "create a skill that reviews Python code"
    python invoke.py --session <runtime-session-id> "now improve it"

Without --session, each call starts a new Runtime session (a fresh microVM that
mounts the same S3 Files access point).
"""
from __future__ import annotations

import argparse
import json
import uuid

from botocore.exceptions import ClientError

from common import data, load_runtime


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", help="Runtime session ID to reuse")
    ap.add_argument("prompt", nargs="+")
    args = ap.parse_args()

    runtime_arn = load_runtime()["runtime_arn"]
    session_id = args.session or str(uuid.uuid4())
    prompt = " ".join(args.prompt)

    print(f"Runtime:  {runtime_arn}")
    print(f"Session:  {session_id}")
    print(f"Prompt:   {prompt}\n")

    try:
        resp = data().invoke_agent_runtime(
            agentRuntimeArn=runtime_arn,
            runtimeSessionId=session_id,
            payload=json.dumps({"prompt": prompt}).encode(),
        )
    except ClientError as exc:
        print(f"Request ID: {exc.response.get('ResponseMetadata', {}).get('RequestId', 'N/A')}")
        raise SystemExit(f"Error: {exc}")

    body = json.loads(resp["response"].read())
    print(f"Request ID: {resp['ResponseMetadata'].get('RequestId', 'N/A')}")
    print(f"Status:     {resp.get('statusCode', 'N/A')}\n")
    print(body.get("response") or body.get("error") or body)
    print(f"\nContinue this session:  python invoke.py --session {session_id} \"...\"")
    print(f"Run a command in it:    python exec_cmd.py --session {session_id} \"ls -R /mnt/s3files\"")


if __name__ == "__main__":
    main()
