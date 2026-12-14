"""Ask the lease renewal agent a question on one of the runtimes.

    python infra/invoke.py --variant x86-container "Renew the Q1 2026 leases: 3.5% index, 5% cap, $25 minimum."
    python infra/invoke.py --variant x86-zip --leases x86-tool/sample-leases.csv "What changes with a 6% index?"
    python infra/invoke.py --variant arm-container "Renew the leases with a 3.5% index."   # the tool fails here

Without --leases the agent uses the sample leases. Pass the same --session to continue a conversation.
"""

import argparse
import json
import uuid
from pathlib import Path

from config import client, die, load_state, log


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("prompt")
    ap.add_argument("--variant", required=True, choices=["x86-container", "x86-zip", "arm-container"])
    ap.add_argument("--leases", type=Path, help="CSV file with lease_id,tenant,unit,monthly_rent,lease_end")
    ap.add_argument("--session", help="session name to continue a conversation (default: a new session)")
    a = ap.parse_args()
    rt = (load_state().get("runtimes") or {}).get(a.variant) or die(
        f"{a.variant} isn't deployed -- run infra/deploy.py"
    )
    sid = (
        f"ratecalc-{a.session}-{uuid.uuid5(uuid.NAMESPACE_URL, a.session)}" if a.session else f"ratecalc-{uuid.uuid4()}"
    )
    payload = {"prompt": a.prompt}
    if a.leases:
        payload["leases_csv"] = a.leases.read_text()
    log(f"{a.variant} ({rt['architecture']}) session {sid}")
    resp = client("bedrock-agentcore", read_timeout=900).invoke_agent_runtime(
        agentRuntimeArn=rt["arn"],
        runtimeSessionId=sid,
        contentType="application/json",
        accept="application/json",
        payload=json.dumps(payload).encode(),
    )
    out = json.loads(resp["response"].read())
    if "error" in out:
        die(out["error"])
    log(f"ran on {out.get('platform_machine')}")
    print(out["answer"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
