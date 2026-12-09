"""Phase 1: choose the sessions for SME review with dataset generation.

Scores every stored session with Builtin.GoalSuccessRate in a batch evaluation, then runs two
dataset generations from that batch into one dataset: the sessions the builtin judge marked as
not meeting their goal (up to --max-failures), and a seeded sample of the sessions it passed, so
SMEs also check what the judge let through. A cohort the triage left empty is skipped rather
than generated, and generation deduplicates repeated scenarios, so the set can be smaller than
the matched sessions. Each generated example records the session it came from in
metadata.source.session_id, which links it back to the stored trace and tool calls.

Usage:
    python 02_generate_dataset.py [--passes 5] [--timeout 1800] [--accept-partial]

Output:
    output/candidates.json  - dataset ID, generation IDs, and one record per selected session
"""

import argparse
import time
import uuid
from collections import defaultdict

import boto3
from common import (
    CANDIDATES_FILE,
    SESSIONS_FILE,
    list_examples,
    load_agent_config,
    read_json,
    read_result_events,
    record_dataset,
    wait_for_batch,
    wait_for_dataset,
    write_json,
)

TRIAGE_EVALUATOR = "Builtin.GoalSuccessRate"
# name: (GoalSuccessRate label to select, selection reason shown to reviewers)
GENERATIONS = {
    "goal_not_met": ("No", "GoalSuccessRate No"),
    "goal_met_sample": ("Yes", "GoalSuccessRate Yes, sampled"),
}
GENERATION_TERMINAL = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED"}


def triage(client, logs, config: dict, session_ids: list[str], timeout: int) -> tuple[str, str, dict[str, list]]:
    """Return the triage batch ARN, its terminal status, and the builtin judge's labels for each session."""
    response = client.start_batch_evaluation(
        batchEvaluationName=f"claims_triage_{uuid.uuid4().hex[:8]}",
        evaluators=[{"evaluatorId": TRIAGE_EVALUATOR}],
        dataSourceConfig={
            "cloudWatchLogs": {
                "serviceNames": [config["otel_service_name"]],
                "logGroupNames": ["aws/spans", config["cw_log_group"]],
                "filterConfig": {"sessionIds": session_ids},
            }
        },
        clientToken=str(uuid.uuid4()),
    )
    print(f"  Triage batch: {response['batchEvaluationId']}")
    batch = wait_for_batch(client, response["batchEvaluationId"], timeout)
    if batch["status"] not in ("COMPLETED", "COMPLETED_WITH_ERRORS"):
        raise SystemExit(f"Triage batch ended {batch['status']}")
    labels = defaultdict(list)
    for event in read_result_events(logs, batch["outputConfig"]["cloudWatchConfig"]):
        attributes = event.get("attributes") or {}
        if attributes.get("session.id") in session_ids:
            labels[attributes["session.id"]].append(attributes.get("gen_ai.evaluation.score.label"))
    return response["batchEvaluationArn"], batch["status"], labels


def create_dataset(control, timeout: int) -> str:
    dataset_id = control.create_dataset(
        datasetName=f"claims_calibration_{uuid.uuid4().hex[:6]}", clientToken=str(uuid.uuid4())
    )["datasetId"]
    record_dataset(dataset_id)
    wait_for_dataset(control, dataset_id, timeout)
    print(f"  Dataset: {dataset_id}")
    return dataset_id


def generate(client, dataset_id: str, batch_arn: str, name: str, label: str, max_scenarios: int, timeout: int) -> dict:
    generation_id = client.start_dataset_generation(
        datasetId=dataset_id,
        name=name,
        scenarioType="FIXED",
        source={
            "traceGeneration": {
                "sourceConfig": {"batchEvaluation": {"batchEvaluationArn": batch_arn}},
                "selection": {
                    "filters": {
                        "evaluatorFilters": [
                            {"evaluatorId": TRIAGE_EVALUATOR, "operator": "Equals", "value": {"stringValue": label}}
                        ]
                    }
                },
                "sampling": {"maxScenarios": max_scenarios},
            }
        },
        clientToken=str(uuid.uuid4()),
    )["generationId"]
    deadline = time.monotonic() + timeout
    while (generation := client.get_dataset_generation(datasetId=dataset_id, generationId=generation_id))[
        "status"
    ] not in GENERATION_TERMINAL:
        if time.monotonic() > deadline:
            raise TimeoutError(f"Generation {generation_id} did not finish within {timeout}s")
        time.sleep(15)
    results = generation.get("generationResults", {})
    print(
        f"  {name}: {generation['status']}, {results.get('sessionsMatched', 0)} matched,"
        f" {results.get('examplesWritten', 0)} written"
    )
    if generation["status"] == "FAILED":
        raise SystemExit(f"Generation {generation_id} failed: {generation.get('errorDetails')}")
    return generation


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--passes", type=int, default=5, help="Sessions to sample from those the judge passed")
    parser.add_argument("--max-failures", type=int, default=100, help="Cap on sessions the judge failed")
    parser.add_argument("--timeout", type=int, default=1800, help="Seconds to wait for each job")
    parser.add_argument(
        "--accept-partial", action="store_true", help="Keep a cohort with unscored sessions or partial generations"
    )
    args = parser.parse_args()

    config = load_agent_config()
    client = boto3.client("bedrock-agentcore", region_name=config["region"])
    control = boto3.client("bedrock-agentcore-control", region_name=config["region"])
    logs = boto3.client("logs", region_name=config["region"])
    sessions = read_json(SESSIONS_FILE)["sessions"]
    case_by_session = {session["session_id"]: session["case_id"] for session in sessions}

    batch_arn, triage_status, results = triage(client, logs, config, list(case_by_session), args.timeout)
    # Exactly one Yes or No per session; anything else leaves that session out of both cohorts.
    labels = {s: values[0] for s, values in results.items() if len(values) == 1 and values[0] in ("Yes", "No")}
    problems = [] if triage_status == "COMPLETED" else [f"triage batch ended {triage_status}"]
    unscored = sorted(case_by_session[s] for s in case_by_session if s not in labels)
    if unscored:
        problems.append(f"triage has no single Yes or No label for {', '.join(unscored)}")
    dataset_id = create_dataset(control, args.timeout)
    max_scenarios = {"goal_not_met": args.max_failures, "goal_met_sample": args.passes}
    generations, reason_by_generation = {}, {}
    for name, (label, reason) in GENERATIONS.items():
        matched = sum(value == label for value in labels.values())
        if not matched:
            print(f"  {name}: skipped, no session scored {label}")
            generations[name] = {"skipped": f"no session scored {label}"}
            continue
        generation = generate(client, dataset_id, batch_arn, name, label, max_scenarios[name], args.timeout)
        generations[name] = {
            field: generation.get(field) for field in ("generationId", "status", "generationResults", "errorDetails")
        }
        reason_by_generation[generation["generationId"]] = reason
        if generation["status"] != "COMPLETED":
            problems.append(f"{name} ended {generation['status']}: {generation.get('errorDetails')}")
        counters = generation.get("generationResults", {})
        dropped = {key: counters.get(key, 0) for key in ("sessionsUnscored", "sessionsFailed") if counters.get(key)}
        if dropped:
            problems.append(f"{name} dropped sessions: {dropped}")

    candidates = []
    for example in list_examples(control, dataset_id):
        session_id = example["metadata"]["source"]["session_id"]
        candidates.append(
            {
                "case_id": case_by_session.get(session_id),
                "session_id": session_id,
                "example_id": example["exampleId"],
                "generation_id": example["metadata"]["generation_id"],
                "selection_reason": reason_by_generation[example["metadata"]["generation_id"]],
            }
        )
    if not candidates:
        raise SystemExit("Dataset generation selected no sessions; there is nothing to review.")
    unknown = [c["session_id"] for c in candidates if c["case_id"] is None]
    if unknown:
        raise SystemExit(f"Generated examples point at sessions missing from sessions.json: {unknown}")

    write_json(
        CANDIDATES_FILE,
        {
            "dataset_id": dataset_id,
            "triage_batch_arn": batch_arn,
            "complete": not problems,
            "problems": problems,
            "triage_labels": {case_by_session[s]: label for s, label in sorted(labels.items())},
            "generations": generations,
            "candidates": sorted(candidates, key=lambda c: c["case_id"]),
        },
    )
    for candidate in sorted(candidates, key=lambda c: c["case_id"]):
        print(f"    {candidate['case_id']}: {candidate['selection_reason']}")
    if problems and not args.accept_partial:
        raise SystemExit(
            "The review cohort is partial: " + "; ".join(problems) + ". Fix the cause and rerun, or pass "
            "--accept-partial to review it anyway; the comparison then reports INCOMPLETE."
        )


if __name__ == "__main__":
    main()
