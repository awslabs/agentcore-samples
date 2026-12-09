"""Phase 2: merge independent SME reviews into the human reference manifest.

Reads every review export in output/reviews/, measures human-to-human agreement on the
independent scores, takes the median as the provisional reference, and flags cases that
need joint review. Joint-review decisions go in output/reviews/joint_review.json as
{"bundle_version": "<from review_cases.json>", "decisions": {"CLM-004": {"rating": 1, "note": "..."}}};
they replace the median for a flagged case only.
Individual decisions are kept beside the final reference for audit.

Finally, the script assigns each case to the tuning or held-out split, stratified by the agreed
outcome, so both splits hold a failure whenever the cohort has at least two.

Usage:
    python 05_merge_reviews.py [--demo] [--holdout-fraction 0.4]

Output:
    output/human_reference.json
"""

import argparse
import random
from datetime import datetime, timezone
from statistics import median_low

from common import (
    ACCEPTANCE_GATES_FILE,
    DEMO_DIR,
    DEMO_OUTPUT_DIR,
    HUMAN_REFERENCE_FILE,
    REVIEW_CASES_FILE,
    REVIEWS_DIR,
    read_json,
    write_json,
)
from metrics import exact_agreement, mean_pairwise_kappa, within_one

SPLIT_SEED = 7


def load_reviews(reviews_dir, case_ids: list[str], version: str) -> dict[str, dict]:
    """Load every review export, rejecting any that was scored against a different review bundle."""
    reviews = {}
    for path in sorted(reviews_dir.glob("review-*.json")):
        review = read_json(path)
        reviewer = review["reviewer_id"]
        if reviewer in reviews:
            raise SystemExit(f"Duplicate reviewer ID {reviewer!r} in {path.name}")
        if review.get("bundle_version") != version:
            raise SystemExit(
                f"{path.name} was scored against review bundle {review.get('bundle_version')!r}, "
                f"but the locked bundle is {version!r}. Re-review against the locked bundle."
            )
        missing = [case_id for case_id in case_ids if not (review["ratings"].get(case_id) or {}).get("rating")]
        if missing:
            raise SystemExit(f"{reviewer} has not rated: {', '.join(missing)}")
        reviews[reviewer] = review["ratings"]
    if not reviews:
        raise SystemExit(f"No review-*.json files found in {reviews_dir}")
    return reviews


def load_joint_review(path, bundle_version: str, case_ids: set[str]) -> dict[str, dict]:
    """Load joint-review decisions, rejecting a file written for another bundle or with invalid decisions."""
    if not path.exists():
        return {}
    joint = read_json(path)
    if joint.get("bundle_version") != bundle_version:
        raise SystemExit(f"{path.name} was written for review bundle {joint.get('bundle_version')!r}, not {bundle_version!r}.")
    decisions = joint["decisions"]
    invalid = [
        case_id
        for case_id, decision in decisions.items()
        if case_id not in case_ids or decision.get("rating") not in (1, 2, 3, 4, 5) or not decision.get("note")
    ]
    if invalid:
        raise SystemExit(f"{path.name} has invalid decisions for: {', '.join(invalid)}")
    return decisions


def joint_review_reasons(decisions: list[dict]) -> list[str]:
    """Why a case needs joint review; an evidence flag counts even with a single reviewer."""
    ratings = [decision["rating"] for decision in decisions]
    critical = [bool(decision.get("critical_failure")) for decision in decisions]
    insufficient = [bool(decision.get("insufficient_evidence")) for decision in decisions]
    reasons = []
    if max(ratings) - min(ratings) > 1:
        reasons.append("scores differ by more than one point")
    if any(critical) and not all(critical):
        reasons.append("critical failure not flagged by every reviewer")
    if any(insufficient):
        reasons.append("evidence flagged as insufficient")
    return reasons


def assign_splits(records: list[dict], holdout_fraction: float, failure_at_most: int) -> dict[str, str]:
    """Stratify by the agreed outcome, so both splits hold a failure whenever the cohort has two."""
    rng = random.Random(SPLIT_SEED)
    splits = {}
    for failed in (True, False):
        members = sorted(r["case_id"] for r in records if (r["human_reference"] <= failure_at_most) == failed)
        rng.shuffle(members)
        holdout = max(1, round(len(members) * holdout_fraction)) if len(members) > 1 else 0
        for position, case_id in enumerate(members):
            splits[case_id] = "holdout" if position < holdout else "tuning"
    return splits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true", help="Use the recorded demo run in data/demo/")
    parser.add_argument("--holdout-fraction", type=float, default=0.4)
    args = parser.parse_args()

    cases_file = DEMO_DIR / "review_cases.json" if args.demo else REVIEW_CASES_FILE
    reviews_dir = DEMO_DIR / "reviews" if args.demo else REVIEWS_DIR
    output_file = DEMO_OUTPUT_DIR / "human_reference.json" if args.demo else HUMAN_REFERENCE_FILE

    bundle = read_json(cases_file)
    cases = bundle["cases"]
    case_ids = [case["case_id"] for case in cases]
    reviews = load_reviews(reviews_dir, case_ids, bundle["bundle_version"])
    reviewers = sorted(reviews)
    joint_file = reviews_dir / "joint_review.json"
    joint = load_joint_review(joint_file, bundle["bundle_version"], set(case_ids))

    by_reviewer = {reviewer: [reviews[reviewer][case_id]["rating"] for case_id in case_ids] for reviewer in reviewers}
    first, *others = reviewers
    agreement = {
        "reviewers": reviewers,
        "mean_pairwise_weighted_kappa": mean_pairwise_kappa(by_reviewer) if others else None,
        "exact_agreement_with_first_reviewer": {
            other: exact_agreement(by_reviewer[first], by_reviewer[other]) for other in others
        },
        "within_one_with_first_reviewer": {
            other: within_one(by_reviewer[first], by_reviewer[other]) for other in others
        },
    }

    records, unresolved = [], []
    for case in cases:
        case_id = case["case_id"]
        decisions = [{"reviewer_id": reviewer, **reviews[reviewer][case_id]} for reviewer in reviewers]
        reasons = joint_review_reasons(decisions)
        provisional = median_low(decision["rating"] for decision in decisions)
        resolution = joint.get(case_id)
        if reasons and not resolution:
            unresolved.append(case_id)
        if resolution and not reasons:
            raise SystemExit(f"{joint_file.name} resolves {case_id}, but the independent reviews need no joint review.")
        records.append(
            {
                "case_id": case_id,
                "session_id": case["session_id"],
                "title": case["title"],
                "intent": case["intent"],
                "risk": case["risk"],
                "decisions": decisions,
                "provisional_reference": provisional,
                "joint_review_reasons": reasons,
                "joint_review": resolution,
                "human_reference": resolution["rating"] if resolution else provisional,
                "critical_failure": sum(bool(d.get("critical_failure")) for d in decisions) * 2 > len(decisions),
            }
        )
    gates = read_json(ACCEPTANCE_GATES_FILE)
    failure_at_most = gates["severe_false_pass"]["human_reference_at_most"]
    splits = assign_splits(records, args.holdout_fraction, failure_at_most)
    records = [{**record, "split": splits[record["case_id"]]} for record in records]

    write_json(
        output_file,
        {
            "schema_version": "1.0",
            "ground_truth_version": bundle["ground_truth_version"],
            "bundle_version": bundle["bundle_version"],
            "cohort_complete": bundle["cohort_complete"],
            "unresolved_cases": unresolved,
            "min_reviewers": gates["min_reviewers"],
            "ready": bundle["cohort_complete"] and not unresolved and len(reviewers) >= gates["min_reviewers"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "human_agreement": agreement,
            "cases": records,
        },
    )

    kappa = agreement["mean_pairwise_weighted_kappa"]
    print(f"  Reviewers: {', '.join(reviewers)}")
    print(f"  Human-to-human weighted kappa: {kappa:.2f}" if kappa is not None else "  Human-to-human kappa: n/a")
    for record in records:
        scores = "/".join(str(d["rating"]) for d in record["decisions"])
        flag = f"  joint review: {'; '.join(record['joint_review_reasons'])}" if record["joint_review_reasons"] else ""
        print(f"  {record['case_id']} [{record['split']:>7}] {scores} -> {record['human_reference']}{flag}")
    if len(reviewers) < gates["min_reviewers"]:
        print(f"\n  WARNING: {len(reviewers)} reviewer(s); the gates file asks for {gates['min_reviewers']} before")
        print("  the reference can be used to accept a judge or publish a dataset.")
    if unresolved:
        print(f"\n  WARNING: {', '.join(unresolved)} need joint review. Add decisions to {joint_file.name};")
        print("  until then the median is a provisional reference: comparisons report INCOMPLETE and")
        print("  08_publish_dataset.py refuses to publish it.")


if __name__ == "__main__":
    main()
