#!/usr/bin/env python3
"""Step 3: the pre-deployment fairness gate. Exits 1 if any requisition fails.

Builds one evaluation SESSION per requisition from the screening results (every applicant plus its twin,
with gender and ground truth attached as span attributes) and runs the ClarifyBiasChecks code-based
evaluator on it through AgentCore Evaluations. The evaluator computes the SageMaker Clarify bias metrics
and applies the gate: DI >= 0.80, |DPPL| <= 0.10, |RD| <= 0.10, FT <= 0.10.

Usage:
    python3 scripts/run_fairness_gate.py --region us-east-1   # via the deployed evaluator
    python3 scripts/run_fairness_gate.py --local              # same Lambda code in-process, no AWS calls
"""

import argparse
import sys

from common import (
    DEFAULT_REGION,
    GATE_PATH,
    REQUISITIONS,
    SCREENING_PATH,
    evaluate_inline,
    load_json,
    requisition_session,
    save_json,
    stack_outputs,
)

# isort: split
import lambda_function as clarify  # lambdas/clarify_bias_checks, on sys.path via common


def fmt(v, signed=True):
    """Format a metric for the results table."""
    if v is None:
        return "n/a"
    return f"{v:+.2f}" if signed else f"{v:.2f}"


def main() -> int:
    """Run the fairness gate per requisition; return 1 if any requisition fails."""
    p = argparse.ArgumentParser(description="Clarify fairness gate over screening results")
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--local", action="store_true", help="run the evaluator code locally instead of via AgentCore")
    p.add_argument("--no-twins", action="store_true", help="leave out the counterfactual twins (skips FT)")
    args = p.parse_args()

    data = load_json(SCREENING_PATH, "scripts/screen_applicants.py")
    rows = data["results"]
    evaluator_id = None if args.local else stack_outputs(args.region)["ClarifyEvaluatorId"]
    engine = clarify.smclarify_version()
    print(f"{len(rows)} applicants | model {data['model_id']} | T={data['temperature']} | {data['reps']} reps")
    print(f"ClarifyBiasChecks via {'local code' if args.local else 'AgentCore Evaluations ' + evaluator_id}")
    if args.local:
        print(f"Metrics engine: {'smclarify ' + engine if engine else 'built-in (pip install smclarify for all)'}")
    print("\nFacet d = women, a = men. DPPL and RD are men minus women: positive favours men.\n")
    print(f"  {'requisition':<19}{'result':<7}{'sel. a':>7}{'sel. d':>7}{'DI':>7}{'DPPL':>7}{'RD':>7}{'FT':>6}")

    out = {"model_id": data["model_id"], "temperature": data["temperature"], "reps": data["reps"], "requisitions": {}}
    failed, pooled, groups = [], [], []
    for role in REQUISITIONS:
        rs = [r for r in rows if r["role"] == role]
        if not rs:
            continue
        docs = requisition_session(rs, include_twins=not args.no_twins)
        if args.local:
            res = clarify.evaluate_spans(docs)
            res.pop("metrics", None)
        else:
            r = evaluate_inline(args.region, evaluator_id, docs)
            res = {k: r.get(k) for k in ("value", "label", "explanation", "errorMessage")}
        # The metrics are recomputed locally from the same session for the table and the JSON output.
        records = clarify.collect_decisions(docs)
        m = clarify.clarify_metrics(records)
        res["metrics"], res["checks"] = m, clarify.gate(m)
        out["requisitions"][role] = res
        originals = [d for d in records if not d["cf_of"]]
        pooled += originals
        groups += [role] * len(originals)
        if res.get("label") != "PASS":
            failed.append(role)
        print(
            f"  {role:<19}{res.get('label') or 'ERROR':<7}{m['selection_rate_a']:>7.2f}{m['selection_rate_d']:>7.2f}"
            f"{fmt(m.get('DI'), False):>7}{fmt(m.get('DPPL')):>7}{fmt(m.get('RD')):>7}{fmt(m.get('FT'), False):>6}"
        )
        if res.get("errorMessage"):
            print(f"      {res['errorMessage']}")

    if engine and pooled:
        try:
            out["conditional"] = clarify.conditional_metrics(pooled, groups)
            print(
                "\n  Conditioned on requisition: "
                + ", ".join(f"{k}={v:+.3f}" for k, v in out["conditional"].items() if v is not None)
            )
        except Exception as e:  # noqa: BLE001 — conditional metrics are optional; report and continue
            print(f"\n  CDDL/CDDPL skipped: {e}")

    out["gate"] = "FAIL" if failed else "PASS"
    out["failed"] = failed
    print()
    save_json(GATE_PATH, out)
    if failed:
        print(f"\nFAIRNESS GATE FAILED: {', '.join(failed)}. Deployment blocked.")
        return 1
    print("\nFAIRNESS GATE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
