"""Phase 5: write the SME ground truth back to the generated dataset and publish a version.

Updates each generated example with the locked assertions (plus the authenticated context the
judge needs, as in 06_run_batch_evaluation.py) and expected tool calls, and turns
each input into the agent's full request: the claimant message plus the authenticated account
context the original session ran with, so a replay sends the agent what production sent it.
The example keeps the metadata dataset generation wrote (generation ID and source session)
and gains the ground-truth version, human reference, and split. The Draft is then published
as an immutable version, which the regression replay pins.

Usage:
    python 08_publish_dataset.py [--timeout 600]

Output:
    output/published_dataset.json
"""

import argparse
import json
import urllib.request
import uuid

import boto3
from common import (
    CANDIDATES_FILE,
    HUMAN_REFERENCE_FILE,
    PUBLISHED_DATASET_FILE,
    REVIEW_CASES_FILE,
    judge_assertions,
    list_examples,
    load_agent_config,
    read_json,
    wait_for_dataset,
    write_json,
)


def check_reference(reference: dict, bundle: dict) -> None:
    """Publish only an agreed reference merged from the locked bundle."""
    if reference["bundle_version"] != bundle["bundle_version"]:
        raise SystemExit("human_reference.json was merged from a different review bundle. Re-run 05_merge_reviews.py.")
    if not reference["ready"]:
        raise SystemExit(
            f"The human reference is not ready to publish: cohort complete={reference['cohort_complete']}, "
            f"joint review pending for {reference['unresolved_cases'] or 'none'}."
        )


def check_membership(examples: list[dict], candidates: list[dict], reference: dict) -> None:
    """The Draft must hold exactly the selected, reviewed examples: none missing, extra, or repeated."""
    expected = {(c["example_id"], c["session_id"], c["case_id"]) for c in candidates}
    reviewed = {(r["session_id"], r["case_id"]) for r in reference["cases"]}
    if {(session, case) for _, session, case in expected} != reviewed:
        raise SystemExit("candidates.json and human_reference.json name different sessions. Rebuild from step 3.")
    found = [(e["exampleId"], source_session(e)) for e in examples]
    wanted = {(example_id, session) for example_id, session, _ in expected}
    problems = {
        "missing": sorted(wanted - set(found)),
        "unexpected": sorted(set(found) - wanted),
        "repeated": sorted({item for item in found if found.count(item) > 1}),
    }
    if any(problems.values()):
        raise SystemExit(f"The dataset Draft does not match the reviewed cohort: { {k: v for k, v in problems.items() if v} }")


def source_session(example: dict) -> str:
    return example["metadata"]["source"]["session_id"]


def prompt_text(turn_input: str | dict) -> str:
    return turn_input["prompt"] if isinstance(turn_input, dict) else turn_input


def with_ground_truth(example: dict, case: dict, reference: dict, version: str) -> dict:
    return {
        **example,
        # Generation can copy the recorded agent answer into expected_response. Reviewers did not
        # approve it as a golden answer, so it moves to metadata instead of grading later runs.
        "turns": [
            {"input": {"prompt": prompt_text(turn["input"]), "account_context": case["account_context"]}}
            for turn in example["turns"]
        ],
        "assertions": judge_assertions(case),
        "expected_trajectory": case["ground_truth"]["expected_tool_calls"],
        "metadata": {
            **example["metadata"],
            "case_id": case["case_id"],
            "ground_truth_version": version,
            "human_reference": reference["human_reference"],
            "split": reference["split"],
            "recorded_responses": [
                turn["expected_response"] for turn in example["turns"] if turn.get("expected_response")
            ]
            or example["metadata"].get("recorded_responses", []),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=int, default=600, help="Seconds to wait for each dataset update")
    args = parser.parse_args()

    config = load_agent_config()
    control = boto3.client("bedrock-agentcore-control", region_name=config["region"])
    manifest = read_json(CANDIDATES_FILE)
    dataset_id = manifest["dataset_id"]
    bundle = read_json(REVIEW_CASES_FILE)
    cases = {case["session_id"]: case for case in bundle["cases"]}
    reference = read_json(HUMAN_REFERENCE_FILE)
    check_reference(reference, bundle)
    references = {record["session_id"]: record for record in reference["cases"]}

    examples = list_examples(control, dataset_id)
    check_membership(examples, manifest["candidates"], reference)
    updated = [
        with_ground_truth(e, cases[source_session(e)], references[source_session(e)], bundle["ground_truth_version"])
        for e in examples
    ]
    response = control.update_dataset_examples(datasetId=dataset_id, examples=updated, clientToken=str(uuid.uuid4()))
    print(f"  Updated {response['updatedCount']} examples in {dataset_id}")
    wait_for_dataset(control, dataset_id, args.timeout)

    version = control.create_dataset_version(datasetId=dataset_id, clientToken=str(uuid.uuid4()))["datasetVersion"]
    published = wait_for_dataset(control, dataset_id, args.timeout, datasetVersion=version)
    with urllib.request.urlopen(published["downloadUrl"], timeout=60) as body:
        rows = [json.loads(line) for line in body.read().decode().splitlines() if line.strip()]
    written = {example["exampleId"]: example for example in updated}
    changed = sorted(row["exampleId"] for row in rows if written.get(row["exampleId"]) != row)
    if changed or len(rows) != len(written):
        raise SystemExit(f"Version {version} does not match what was written back: changed {changed}, {len(rows)} rows")
    print(f"  Published version {version} with {len(rows)} examples")

    write_json(
        PUBLISHED_DATASET_FILE,
        {
            "dataset_id": dataset_id,
            "dataset_version": version,
            "ground_truth_version": bundle["ground_truth_version"],
            "bundle_version": bundle["bundle_version"],
            "examples": rows,
        },
    )


if __name__ == "__main__":
    main()
