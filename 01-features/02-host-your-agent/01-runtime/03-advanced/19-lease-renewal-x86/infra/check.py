"""Compare the three runtimes without calling the model: what the control plane reports, what the agent
sees, what the microVM's kernel says, and whether the x86-only tool runs.

    python infra/check.py

Each variant gets a new session (a fresh microVM). Expected:

    variant        control plane  agent sees  uname -m  ratecalc --version
    x86-container  X86_64         x86_64      x86_64    ratecalc 2.3.2
    x86-zip        X86_64         x86_64      x86_64    ratecalc 2.3.2
    arm-container  ARM64          aarch64     aarch64   fails: Exec format error
"""

import json
import uuid

from config import architecture, client, die, load_state


def main() -> int:
    runtimes = load_state().get("runtimes") or die("no runtimes -- run infra/deploy.py")
    ctl = client("bedrock-agentcore-control")
    dp = client("bedrock-agentcore", read_timeout=300)
    rows = []
    for variant, rt in runtimes.items():
        arch = architecture(ctl.get_agent_runtime(agentRuntimeId=rt["id"]))
        sid = f"check-{variant}-{uuid.uuid4()}"
        resp = dp.invoke_agent_runtime(
            agentRuntimeArn=rt["arn"],
            runtimeSessionId=sid,
            contentType="application/json",
            accept="application/json",
            payload=json.dumps({"action": "selftest"}).encode(),
        )
        st = json.loads(resp["response"].read())
        cmd = dp.invoke_agent_runtime_command(
            agentRuntimeArn=rt["arn"], runtimeSessionId=sid, body={"command": "uname -m", "timeout": 30}
        )
        uname = "".join(e.get("chunk", {}).get("contentDelta", {}).get("stdout", "") for e in cmd["stream"]).strip()
        rc = st.get("ratecalc", {})
        if rc.get("exit_code") == 0:
            tool = rc.get("stdout", "").strip()
        else:
            tool = f"fails: {rc.get('stderr') or rc.get('error') or rc}"
        rows.append((variant, arch, st.get("platform_machine", "?"), uname, st.get("python_version", "?"), tool))
    head = ("variant", "control plane", "agent sees", "uname -m", "python", "ratecalc --version")
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
