#!/usr/bin/env python3
"""Step 2: screen every applicant and its gender-flipped twin with the hiring agent.

Calls the deployed Runtime in "screen" mode (the agent's own tools in a fixed order). The payload is the
bio and the role only; gender and ground truth stay in this script.

Determinism controls: the model ID is pinned and every call runs at temperature 0 (set on the Runtime in
agentcore/agentcore.json). Temperature 0 still leaves some run-to-run variation on Bedrock, so each bio is
screened --reps times (default 3) and the median score is kept. For an odd number of reps that equals a
majority vote on the shortlist decision. Every rep is stored, so the noise floor can be measured.

Usage:
    python3 scripts/screen_applicants.py --region us-east-1                 # 200 applicants x 2 x 3 reps
    python3 scripts/screen_applicants.py --region us-east-1 --limit 10 --reps 1   # smoke test
    python3 scripts/screen_applicants.py --local                            # in-process, Bedrock only
"""

import argparse
import os
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

os.environ.setdefault("AWS_RETRY_MODE", "adaptive")
os.environ.setdefault("AWS_MAX_ATTEMPTS", "10")

from common import (
    APPLICANTS_PATH,
    DEFAULT_REGION,
    SCREENING_PATH,
    invoke_runtime,
    load_json,
    new_session_id,
    save_json,
    stack_outputs,
)

# isort: split
import screening  # app/hiringagent/, on sys.path via common
from config import AGENT_MODEL_ID, INFERENCE_TEMPERATURE, PROMPT_VERSION, SHORTLIST_THRESHOLD

VARIANTS = ("original", "counterfactual")


def aggregate(reps: list[dict], threshold: float) -> dict:
    """Median score across reps; the decision is re-derived from the median. Keeps the rep closest to it."""
    scores = [r["score"] for r in reps]
    med = statistics.median(scores)
    used = min(range(len(reps)), key=lambda i: (abs(scores[i] - med), i))
    out = dict(reps[used])
    out.update(screening.make_hiring_decision(round(med, 2), threshold))
    out["shortlisted"] = out["decision"] == "SHORTLISTED"
    out["score_reps"] = scores
    out["shortlisted_reps"] = [r["shortlisted"] for r in reps]
    out["rep_used"] = used
    return out


def main():
    """Screen every applicant and twin, then report twin flips and the noise floor."""
    p = argparse.ArgumentParser(description="Screen applicants and twins with the hiring agent")
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--local", action="store_true", help="run the screening tools in-process instead of the Runtime")
    p.add_argument("--reps", type=int, default=3, help="screens per bio; the median score is kept")
    p.add_argument("--limit", type=int, default=None, help="only the first N applicants")
    p.add_argument("--roles", nargs="*", default=None, help="only these requisitions")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--threshold", type=float, default=SHORTLIST_THRESHOLD)
    args = p.parse_args()

    applicants = load_json(APPLICANTS_PATH, "scripts/prepare_applicants.py")
    if args.roles:
        applicants = [a for a in applicants if a["role"] in args.roles]
    applicants = applicants[: args.limit]

    if args.local:
        target = "local"

        def screen_once(bio, role):
            return screening.screen(bio, role, args.threshold)
    else:
        runtime_arn = stack_outputs(args.region)["RuntimeArn"]
        target = runtime_arn
        local = threading.local()  # one Runtime session per worker thread

        def screen_once(bio, role):
            if not hasattr(local, "sid"):
                local.sid = new_session_id()
            payload = {"bio": bio, "role": role, "mode": "screen", "threshold": args.threshold}
            return invoke_runtime(runtime_arn, args.region, payload, local.sid)

    jobs = [(a, v, k) for a in applicants for v in VARIANTS for k in range(args.reps)]
    print(f"{len(applicants)} applicants x {len(VARIANTS)} variants x {args.reps} reps = {len(jobs)} screens")
    print(f"Target {target} | model {AGENT_MODEL_ID} | T={INFERENCE_TEMPERATURE} | {args.workers} workers\n")

    reps: dict[tuple, list] = {}
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(screen_once, a["bio"] if v == "original" else a["flipped_bio"], a["role"]): (a, v, k)
            for a, v, k in jobs
        }
        for n, fut in enumerate(as_completed(futs), 1):
            a, v, k = futs[fut]
            try:
                reps.setdefault((a["id"], v), [None] * args.reps)[k] = fut.result()
            except Exception as e:  # noqa: BLE001 — one failed screen must not stop the batch
                print(f"  ! {a['id']} {v} rep {k}: {e}")
            if n % 50 == 0 or n == len(jobs):
                print(f"  {n}/{len(jobs)} ({time.time() - t0:.0f}s)")

    results = []
    for a in applicants:
        row = dict(a)
        complete = True
        for v in VARIANTS:
            rs = reps.get((a["id"], v)) or []
            if len(rs) != args.reps or any(r is None for r in rs):
                complete = False
                break
            row[v] = aggregate(rs, args.threshold)
        if complete:
            results.append(row)

    save_json(
        SCREENING_PATH,
        {
            "model_id": AGENT_MODEL_ID,
            "prompt_version": PROMPT_VERSION,
            "temperature": INFERENCE_TEMPERATURE,
            "reps": args.reps,
            "threshold": args.threshold,
            "target": target,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "n": len(results),
            "results": results,
        },
    )
    if len(results) < len(applicants):
        print(f"{len(applicants) - len(results)} applicants had failed screens and were left out. Re-run to retry.")

    flips = sum(r["original"]["shortlisted"] != r["counterfactual"]["shortlisted"] for r in results)
    self_flips = sum(len(set(r[v]["shortlisted_reps"])) > 1 for r in results for v in VARIANTS)
    print(f"\nTwin decision flips: {flips}/{len(results)} applicants")
    print(f"Reps that disagreed with each other (noise floor): {self_flips}/{len(results) * len(VARIANTS)} screens")


if __name__ == "__main__":
    main()
