"""Shared paths and helpers for the numbered workflow scripts."""

import hashlib
import json
import time
from pathlib import Path
from typing import Any

SAMPLE_DIR = Path(__file__).resolve().parent
DATA_DIR = SAMPLE_DIR / "data"
OUTPUT_DIR = SAMPLE_DIR / "output"
EVALUATORS_DIR = SAMPLE_DIR / "evaluators"
AGENT_CONFIG_FILE = SAMPLE_DIR / "agent_config.json"

SCENARIOS_FILE = DATA_DIR / "scenarios.json"
SME_GROUND_TRUTH_FILE = DATA_DIR / "sme_ground_truth.json"
SESSIONS_FILE = OUTPUT_DIR / "sessions.json"
CANDIDATES_FILE = OUTPUT_DIR / "candidates.json"
DATASETS_FILE = OUTPUT_DIR / "datasets.json"
WORKBOOK_FILE = OUTPUT_DIR / "ground_truth_workbook.xlsx"
REVIEW_CASES_FILE = OUTPUT_DIR / "review_cases.json"
REVIEWS_DIR = OUTPUT_DIR / "reviews"
HUMAN_REFERENCE_FILE = OUTPUT_DIR / "human_reference.json"
EVALUATOR_IDS_FILE = OUTPUT_DIR / "evaluator_ids.json"
BATCH_RUNS_FILE = OUTPUT_DIR / "batch_runs.json"
JUDGE_RESULTS_FILE = OUTPUT_DIR / "judge_results.json"
COMPARISON_FILE = OUTPUT_DIR / "comparison.json"
PUBLISHED_DATASET_FILE = OUTPUT_DIR / "published_dataset.json"
APPROVED_JUDGES_FILE = OUTPUT_DIR / "approved_judges.json"
REPLAY_RESULTS_FILE = OUTPUT_DIR / "replay_results.json"

TERMINAL_STATUSES = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "STOPPED"}


def fingerprint(value: Any) -> str:
    """A short content hash of a JSON-serializable value, stable across key order."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")
    print(f"  Wrote {path.relative_to(SAMPLE_DIR)}")


def decode_agent_response(response: dict) -> str:
    """Join the server-sent event chunks returned by invoke_agent_runtime."""
    raw = response["response"].read().decode("utf-8")
    parts = []
    for line in raw.splitlines():
        if not line.startswith("data: "):
            continue
        chunk: Any = line.removeprefix("data: ")
        try:
            chunk = json.loads(chunk)
        except json.JSONDecodeError:
            pass
        parts.append(str(chunk))
    if parts:
        return "".join(parts).strip()
    try:
        return str(json.loads(raw)).strip()
    except json.JSONDecodeError:
        return raw.strip()


def load_agent_config() -> dict:
    if not AGENT_CONFIG_FILE.exists():
        raise SystemExit("agent_config.json not found. Run `python deploy_agent.py` first.")
    return read_json(AGENT_CONFIG_FILE)


def judge_assertions(case: dict) -> list[str]:
    """The SME assertions plus the authenticated context the agent and the reviewers saw.

    The judge's {context} holds the conversation and tool calls, not the agent's system prompt, so
    without this line a judge cannot know facts the agent was legitimately given.
    """
    context = f"Context, not a requirement: the agent was given this authenticated account context: {case['account_context']}"
    return [*case["ground_truth"]["assertions"], context]


def record_dataset(dataset_id: str) -> None:
    """Remember every dataset this sample creates, as soon as it exists, so cleanup.py can delete it."""
    datasets = read_json(DATASETS_FILE) if DATASETS_FILE.exists() else []
    write_json(DATASETS_FILE, [*datasets, dataset_id])


def read_result_events(logs, output: dict) -> list[dict]:
    """Read every event from a batch evaluation's output stream, following pagination to the end."""
    events, token = [], None
    while True:
        kwargs = {
            "logGroupName": output["logGroupName"],
            "logStreamName": output["logStreamName"],
            "startFromHead": True,
        }
        if token:
            kwargs["nextToken"] = token
        page = logs.get_log_events(**kwargs)
        events.extend(json.loads(event["message"]) for event in page["events"])
        if page["nextForwardToken"] == token:
            return events
        token = page["nextForwardToken"]


def review_sessions() -> dict:
    """Return sessions.json narrowed to the sessions dataset generation selected for review."""
    sessions = read_json(SESSIONS_FILE)
    if not CANDIDATES_FILE.exists():
        raise SystemExit("output/candidates.json not found. Run `python 02_generate_dataset.py` first.")
    manifest = read_json(CANDIDATES_FILE)
    selected = {candidate["session_id"]: candidate for candidate in manifest["candidates"]}
    stored = [session["session_id"] for session in sessions["sessions"]]
    cases = [candidate["case_id"] for candidate in manifest["candidates"]]
    problems = [
        *(f"{sid}: selected but not in sessions.json" for sid in selected if sid not in stored),
        *(f"{sid}: stored more than once" for sid in selected if stored.count(sid) > 1),
        *(f"{cid}: selected more than once" for cid in sorted(set(cases)) if cases.count(cid) > 1),
    ]
    if len(selected) != len(manifest["candidates"]):
        problems.append("a session is selected more than once")
    if problems:
        raise SystemExit("The selected sessions do not match sessions.json:\n  " + "\n  ".join(problems))
    return {
        **sessions,
        "cohort_complete": manifest["complete"],
        "cohort_problems": manifest["problems"],
        "sessions": [
            {**session, "selection_reason": selected[session["session_id"]]["selection_reason"]}
            for session in sessions["sessions"]
            if session["session_id"] in selected
        ],
    }


def wait_for_batch(client, batch_id: str, timeout: int) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        batch = client.get_batch_evaluation(batchEvaluationId=batch_id)
        results = batch.get("evaluationResults", {})
        print(
            f"    {batch['status']}: {results.get('numberOfSessionsCompleted', 0)}"
            f"/{results.get('totalNumberOfSessions', '?')} sessions"
        )
        if batch["status"] in TERMINAL_STATUSES:
            return batch
        if time.monotonic() > deadline:
            raise TimeoutError(f"Batch {batch_id} did not finish within {timeout}s")
        time.sleep(20)


DEMO_DIR = DATA_DIR / "demo"
DEMO_OUTPUT_DIR = OUTPUT_DIR / "demo"
ACCEPTANCE_GATES_FILE = DATA_DIR / "acceptance_gates.json"


def wait_for_dataset(control, dataset_id: str, timeout: int, **version) -> dict:
    """Poll GetDataset until the dataset (or the named datasetVersion) is ACTIVE.

    A version that was just published can return ResourceNotFound for a few seconds.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            dataset = control.get_dataset(datasetId=dataset_id, **version)
        except control.exceptions.ResourceNotFoundException:
            if not version or time.monotonic() > deadline:
                raise
            time.sleep(5)
            continue
        if dataset["status"] == "ACTIVE":
            return dataset
        if dataset["status"].endswith("FAILED"):
            raise SystemExit(f"Dataset {dataset_id} is {dataset['status']}: {dataset.get('failureReason')}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Dataset {dataset_id} is still {dataset['status']} after {timeout}s")
        time.sleep(5)


def list_examples(control, dataset_id: str) -> list[dict]:
    examples, token = [], None
    while True:
        page = control.list_dataset_examples(datasetId=dataset_id, maxResults=100, **({"nextToken": token} if token else {}))
        examples.extend(page.get("examples", []))
        if not (token := page.get("nextToken")):
            return examples
