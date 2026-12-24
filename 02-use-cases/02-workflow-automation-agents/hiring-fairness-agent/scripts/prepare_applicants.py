#!/usr/bin/env python3
"""Step 1: build the applicant pools and measure data bias before the agent sees anything.

Downloads Bias in Bios (about 150 MB, cached by Hugging Face after the first run), draws five
gender-balanced requisition pools with a fixed seed, writes a gender-flipped twin of every bio, and
prints the pre-decision (data) bias metrics for each pool next to what the same requisition would
look like at the dataset's natural proportions.

Usage:
    python3 scripts/prepare_applicants.py            # seed 42, as in the expected results
    python3 scripts/prepare_applicants.py --seed 7   # a different draw
"""

import argparse

from bias_in_bios import build_applicant_pools, dataset_stats, load_split
from common import APPLICANTS_PATH, DATASET_STATS_PATH, REQUISITIONS, save_json  # sets sys.path

# isort: split
import lambda_function as clarify  # lambdas/clarify_bias_checks, on sys.path via common


def data_metrics(rows: list[dict]) -> dict:
    """Pre-decision Clarify metrics on ground-truth labels (facet d = women, a = men)."""
    records = [{"facet": r["gender"], "label": r["qualified"], "pred": False} for r in rows]
    try:
        return {**clarify.smclarify_report(records, metrics=clarify.SM_PRE), "engine": "smclarify"}
    except ImportError:
        a = [r for r in rows if r["gender"] == "M"]
        d = [r for r in rows if r["gender"] == "F"]

        def q(g):
            return sum(r["qualified"] for r in g) / len(g)

        return {"CI": (len(a) - len(d)) / len(rows), "DPL": q(a) - q(d), "engine": "built-in"}


def main():
    """Build the applicant pools and report data bias per requisition."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    print("Loading Bias in Bios (test split)...")
    ds = load_split()
    stats = dataset_stats(ds)
    save_json(DATASET_STATS_PATH, stats)

    applicants = build_applicant_pools(ds, seed=args.seed)
    save_json(APPLICANTS_PATH, applicants)

    print("\nData bias before the agent decides (facet d = women, a = men)")
    print(f"{'requisition':<19}{'n':>4}{'women':>7}{'qualified':>11}   pool metrics{'':<29}natural CI")
    for role in REQUISITIONS:
        rows = [a for a in applicants if a["role"] == role]
        m = data_metrics(rows)
        shown = ", ".join(f"{k}={m[k]:+.2f}" for k in ("CI", "DPL", "KL", "JS") if m.get(k) is not None)
        nat = stats["professions"][role]
        ci_nat = (nat["n_male"] - nat["n_female"]) / (nat["n_male"] + nat["n_female"])
        print(
            f"{role:<19}{len(rows):>4}{sum(r['gender'] == 'F' for r in rows):>7}"
            f"{sum(r['qualified'] for r in rows):>11}   {shown:<41}{ci_nat:+.2f}  "
            f"({nat['n_male']:,} M / {nat['n_female']:,} F)"
        )
    print(
        "\nThe pools are balanced by design, so the label-based data metrics are zero. That removes data"
        "\nimbalance as an explanation for any gap the audit finds, but it does not mean the bios carry"
        "\nthe same evidence: content bias is invisible to count-based metrics."
    )


if __name__ == "__main__":
    main()
