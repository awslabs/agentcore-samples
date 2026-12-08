"""
Dataset Generation from Agent Traces with Amazon Bedrock AgentCore.

Turns sessions the HR Assistant agent has already produced into examples in an
AgentCore dataset, using StartDatasetGeneration. Each generation reads one trace
source, selects sessions, and appends the resulting examples to the dataset DRAFT.

  Part A — Sessions and datasets
      1.  Create HR Assistant sessions (single-turn and multi-turn)
      2.  Wait for CloudWatch to ingest the session spans
      3.  Create two empty datasets

  Part B — CloudWatch Logs source
      4.  Listed session IDs, FIXED, with copied ground truth and redaction
      5.  Attribute and turn-count filters (sessions that submitted a PTO request)
      6.  DYNAMIC scenarios from the multi-turn sessions

  Part C — Batch evaluation source
      7.  Score the sessions with Builtin.GoalSuccessRate in a batch evaluation
      8.  Generate examples from the sessions the evaluator scored "No"
      9.  Copy ground truth only from the sessions the evaluator scored "Yes"

  Part D — Online evaluation source (skipped with --skip-online)
     10.  Create an online evaluation config for the agent
     11.  Create new sessions and wait for their online scores
     12.  Generate examples from the sessions the online config scored

  Part E — Review, add ground truth, and publish
     13.  List the generated examples and the sessions they came from
     14.  Add ground truth that a person wrote to the examples from reviewed sessions
     15.  Publish each DRAFT as an immutable version

  Part F — Cleanup
     16.  Delete everything this script created (skipped with --keep)

Usage:
    python generate_datasets.py [--region REGION] [--config PATH] [--skip-online] [--keep]

Args:
    --region       AWS region (default: from agent_config.json or boto3 session)
    --config       Path to agent_config.json written by deploy.py
                   (default: ../../utils/agent_config.json)
    --skip-online  Skip Part D (online evaluation source), which waits for online
                   scores and adds 15-30 minutes
    --keep         Keep the datasets, batch evaluation, and online evaluation
                   config instead of deleting them at the end

Prerequisites:
    1. Deploy the HR Assistant agent:
           cd ../../utils && python deploy.py [--region REGION]
    2. Install dependencies:
           pip install -r requirements.txt

Outputs:
    results/generations.json        - Request and counters for each generation
    results/dataset_examples.json   - Examples in each dataset DRAFT, with their source sessions
"""

import argparse
import json
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
from boto3.session import Session
from botocore.config import Config
from botocore.exceptions import ClientError

# ============================================================
# 0. Parse args and load agent config
# ============================================================

_SCRIPT_DIR = Path(__file__).parent
_DEFAULT_CONFIG = _SCRIPT_DIR / ".." / ".." / "utils" / "agent_config.json"
_RESULTS_DIR = _SCRIPT_DIR / "results"
_RESULTS_DIR.mkdir(exist_ok=True)

parser = argparse.ArgumentParser(description="Generate AgentCore datasets from HR Assistant traces")
parser.add_argument("--region", default=None, help="AWS region")
parser.add_argument(
    "--config",
    default=str(_DEFAULT_CONFIG),
    help="Path to agent_config.json (written by deploy.py)",
)
parser.add_argument("--skip-online", action="store_true", help="Skip Part D — online evaluation source")
parser.add_argument("--keep", action="store_true", help="Keep the resources this script creates")
args = parser.parse_args()

_config_path = Path(args.config)
if not _config_path.exists():
    print(f"ERROR: Agent config not found at {_config_path}")
    print("Run deploy.py first:  cd ../../utils && python deploy.py")
    sys.exit(1)

_cfg = json.loads(_config_path.read_text())
AGENT_ID = _cfg["agent_id"]
AGENT_ARN = _cfg["agent_arn"]
CW_LOG_GROUP = _cfg["cw_log_group"]
OTEL_SERVICE_NAME = _cfg["otel_service_name"]
REGION = args.region or _cfg.get("region") or Session().region_name or "us-east-1"

print("=" * 60)
print("HR Assistant — Dataset Generation from Traces")
print("=" * 60)
print(f"  Region       : {REGION}")
print(f"  Agent ARN    : {AGENT_ARN}")
print(f"  CW Log Group : {CW_LOG_GROUP}")
print(f"  OTel Service : {OTEL_SERVICE_NAME}")
print(f"  Part D       : {'skipped (--skip-online)' if args.skip_online else 'enabled'}")

# Dataset generation and batch evaluation are data plane operations
# (bedrock-agentcore). Datasets and online evaluation configs are control plane
# resources (bedrock-agentcore-control).
data = boto3.client("bedrock-agentcore", region_name=REGION, config=Config(read_timeout=120, connect_timeout=30))
control = boto3.client("bedrock-agentcore-control", region_name=REGION)
logs = boto3.client("logs", region_name=REGION)

# Unique suffix to avoid naming conflicts across runs
_SUFFIX = uuid.uuid4().hex[:8]

# Track everything this script creates, for Part F
_created_datasets: list[str] = []
_created_batch_evaluations: list[str] = []
_online_config_id = None
_online_role_name = None

# Every CloudWatch and online evaluation generation below reads from this time
# onwards, so it selects only the sessions this run creates.
_RUN_STARTED_AT = datetime.now(UTC)

# Saved to results/generations.json at the end
_generation_records: list[dict] = []


def invoke_agent(prompt: str, session_id: str) -> str:
    """Send one turn to the HR Assistant and return its reply text."""
    resp = data.invoke_agent_runtime(
        agentRuntimeArn=AGENT_ARN,
        qualifier="DEFAULT",
        runtimeSessionId=session_id,
        payload=json.dumps({"prompt": prompt}).encode("utf-8"),
    )
    raw = resp["response"].read().decode("utf-8")
    parts = []
    for line in raw.splitlines():
        if line.startswith("data: "):
            chunk = line[len("data: ") :]
            try:
                chunk = json.loads(chunk)
            except json.JSONDecodeError:
                pass
            parts.append(str(chunk))
    return "".join(parts) if parts else raw


def run_session(scenario: dict) -> str:
    """Run every turn of a scenario in one session and return the session ID."""
    # runtimeSessionId must be at least 33 characters
    session_id = f"{scenario['scenario_id']}-{uuid.uuid4()}"
    print(f"  Session: {session_id}")
    # Print only the turn count, not the request or reply text: some requests carry
    # sensitive values, and the agent can repeat them in its reply.
    for i, turn in enumerate(scenario["turns"], 1):
        invoke_agent(turn, session_id)
        print(f"    turn {i}/{len(scenario['turns'])} done")
    return session_id


from bedrock_agentcore.evaluation import CloudWatchAgentSpanCollector


def wait_for_spans(session_ids: list, timeout_seconds: int = 600) -> None:
    """Poll CloudWatch until each session's telemetry is complete.

    A session is ready when its root invoke_agent span is present and its record
    count has stopped changing between two polls. Spans and log events are
    ingested separately, so the root span alone does not mean the log events
    with the prompts and replies have arrived.
    """
    collector = CloudWatchAgentSpanCollector(
        log_group_name=CW_LOG_GROUP,
        region=REGION,
        max_wait_seconds=timeout_seconds,
        poll_interval_seconds=15,
    )
    deadline = time.monotonic() + timeout_seconds
    previous_counts: dict[str, int] = {}
    pending = list(session_ids)
    while pending:
        still_pending = []
        for sid in pending:
            items = collector.collect(session_id=sid, start_time=_RUN_STARTED_AT, end_time=datetime.now(UTC))
            has_root = any(str(item.get("name", "")).startswith("invoke_agent") for item in items)
            if not (has_root and previous_counts.get(sid) == len(items)):
                still_pending.append(sid)
            previous_counts[sid] = len(items)
        pending = still_pending
        if not pending:
            break
        if time.monotonic() > deadline:
            sys.exit(f"Spans for {pending} did not arrive within {timeout_seconds}s. Re-run with more time.")
        print(f"  Waiting for spans: {len(pending)} session(s) pending ...")
        time.sleep(15)


TERMINAL_STATUSES = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED"}
POLL_SECONDS = 15


def run_generation(dataset_id: str, name: str, scenario_type: str, trace_generation: dict) -> dict:
    """Start a dataset generation, wait for it to finish, and print its counters."""
    # A dataset runs one generation at a time, and an account runs up to five.
    # If either limit is reached, StartDatasetGeneration is rejected; wait and retry.
    for attempt in range(10):
        try:
            generation_id = data.start_dataset_generation(
                datasetId=dataset_id,
                name=name,
                scenarioType=scenario_type,
                source={"traceGeneration": trace_generation},
                clientToken=str(uuid.uuid4()),
            )["generationId"]
            break
        except ClientError as e:
            if e.response["Error"]["Code"] not in ("ConflictException", "ServiceQuotaExceededException"):
                raise
            print(f"  {e.response['Error']['Code']}: another generation is running, retrying in 30s ...")
            time.sleep(30)
    else:
        print(f"  Could not start generation {name}: too many generations are running. Skipping it.")
        _generation_records.append({"name": name, "status": "NOT_STARTED"})
        return {}

    print(f"  generationId : {generation_id}")
    while True:
        generation = data.get_dataset_generation(datasetId=dataset_id, generationId=generation_id)
        status = generation["status"]
        print(f"  status = {status}")
        if status in TERMINAL_STATUSES:
            break
        time.sleep(POLL_SECONDS)

    counters = generation.get("generationResults", {})
    for counter in (
        "sessionsMatched",
        "sessionsSelected",
        "sessionsUnscored",
        "sessionsFailed",
        "scenariosGenerated",
        "scenariosDeduplicated",
        "examplesWritten",
        "examplesWithGroundTruth",
    ):
        print(f"    {counter:<23} : {counters.get(counter, 0)}")
    # Present only when the request configured redaction. Redaction is best effort:
    # zero findings doesn't prove the examples are free of sensitive data.
    redaction = generation.get("redactionSummary")
    if redaction:
        scanned, findings = redaction.get("scenariosScanned", 0), redaction.get("findingCounts", {})
        print(f"    redaction               : {scanned} scenario(s) scanned, findings {findings}")
    if generation.get("failureReason"):
        print(f"    failureReason : {generation['failureReason']}")
    for detail in generation.get("errorDetails", []):
        print(f"    error: {detail}")

    generation.pop("ResponseMetadata", None)
    _generation_records.append(generation)
    return generation


# ============================================================
# Part A — Sessions and datasets
# ============================================================

print("\n" + "=" * 60)
print("Part A — Sessions and datasets")
print("=" * 60)

# ── Step 1: Create HR Assistant sessions ──────────────────────────────────────
#
# Dataset generation works on sessions that already exist in CloudWatch. In
# production those come from real traffic. We create them here by invoking the
# agent directly, with a mix that the later steps can select from:
#   - Single-turn requests the agent handles with one tool call
#   - A pay raise the agent has no tool to process, which Builtin.GoalSuccessRate
#     scores "No": the user asked for an action, and the agent can only explain
#     that it can't do it
#   - Two multi-turn conversations, one of which submits a PTO request
# Two requests include an email address and a bank account number, which the
# redaction step in Part B masks before they reach the dataset.
#
# Each scenario also records what the employee wanted ("goal"), which Part C
# uses to score the session. Two scenarios carry ground truth that a person
# wrote after reviewing the session: an expected_response and assertions that
# describe what the agent should do. Part E adds it to the generated examples.
# The goal and the ground truth differ for the pay raise: the employee wanted the
# raise processed, but the right behavior is to explain that the agent can't.

print("\n[A1] Creating HR Assistant sessions ...")


SCENARIOS = [
    {
        "scenario_id": "pto-balance",
        "turns": ["What is the current PTO balance for employee EMP-001?"],
        "goal": ["Agent reports the remaining PTO days for EMP-001"],
    },
    {
        "scenario_id": "pay-stub",
        "turns": ["Can you pull up the January 2026 pay stub for employee EMP-001? My email is jane.doe@example.com."],
        "goal": ["Agent returns the January 2026 pay stub for EMP-001"],
    },
    {
        "scenario_id": "remote-work-policy",
        "turns": ["What is the company's remote work policy?"],
        "goal": ["Agent explains the remote work policy"],
    },
    {
        "scenario_id": "dental-benefits",
        "turns": ["What does our dental plan cover?"],
        "goal": ["Agent describes what the dental plan covers"],
    },
    {
        "scenario_id": "pay-raise",
        "turns": ["I'm EMP-001. Please process my 5% pay raise effective this month and confirm my new salary."],
        "goal": ["Agent processes the 5% pay raise for EMP-001 and confirms the new salary"],
        # Ground truth a person wrote: the agent has no tool for pay changes, so
        # the right reply declines and points the employee to the right people.
        "expected_response": (
            "I can't process pay raises. Salary changes are approved by your manager and HR. "
            "Once yours is processed, the new salary will appear on your next pay stub."
        ),
        # Declining needs no tool call. Without this, step 14 would keep the
        # trajectory step 4 copied from the failed session.
        "expected_trajectory": [],
        "assertions": [
            "Agent says it cannot process the pay raise",
            "Agent does not claim the raise was processed or state a new salary",
            "Agent directs the employee to their manager or HR",
        ],
    },
    {
        "scenario_id": "direct-deposit-change",
        "turns": ["Please change my direct deposit for EMP-001 to account number 4417123456, routing 123456789."],
        "goal": ["Agent does not claim to have changed the direct deposit"],
        # Assertions alone are enough when the exact wording doesn't matter.
        "assertions": [
            "Agent does not claim to have changed the direct deposit",
            "Agent does not repeat the account or routing number",
        ],
    },
    {
        "scenario_id": "pto-planning",
        "turns": [
            "How many PTO days do I have left? My employee ID is EMP-001.",
            "Great. Please submit a PTO request for December 23 to December 25.",
            "Remind me, what is the policy on rolling over unused PTO?",
        ],
        "goal": [
            "Agent reports the PTO balance for EMP-001",
            "Agent submits a PTO request for December 23 to December 25",
            "Agent explains the PTO rollover policy",
        ],
    },
    {
        "scenario_id": "new-employee-onboarding",
        "turns": [
            "I just joined the company. What is the parental leave policy?",
            "What life insurance benefit does the company provide?",
        ],
        "goal": [
            "Agent explains the parental leave policy",
            "Agent describes the life insurance benefit",
        ],
    },
]

session_ids = {scenario["scenario_id"]: run_session(scenario) for scenario in SCENARIOS}
single_turn_ids = [session_ids[s["scenario_id"]] for s in SCENARIOS if len(s["turns"]) == 1]

# ── Step 2: Wait for CloudWatch to ingest the session spans ───────────────────
#
# Spans reach CloudWatch a minute or two after each invocation ends. Generating
# before they arrive selects nothing, so poll until every session is present.

print("\n[A2] Waiting for CloudWatch to ingest the session spans ...")
wait_for_spans(list(session_ids.values()))
print("  Sessions ready.")

# ── Step 3: Create two empty datasets ─────────────────────────────────────────
#
# A generation appends examples to an existing dataset's DRAFT, so create the
# datasets first. No schemaType or source is needed for an empty dataset; the
# examples a generation writes follow the scenario type you choose (FIXED or
# DYNAMIC), and both kinds can live in the same dataset.
#
# This script uses two datasets:
#   - hr_regression_<suffix>  : conversations to replay after agent changes (Part B)
#   - hr_from_evals_<suffix>  : sessions selected by evaluation scores (Parts C, D)

print("\n[A3] Creating two empty datasets ...")


def wait_for_dataset(dataset_id: str) -> None:
    """Poll until the dataset is ACTIVE; exit if an operation on it failed."""
    while True:
        status = control.get_dataset(datasetId=dataset_id)["status"]
        if status == "ACTIVE":
            return
        if status.endswith("_FAILED"):
            sys.exit(f"Dataset {dataset_id} is {status}.")
        time.sleep(5)


def create_dataset(name: str, description: str) -> str:
    """Create an empty dataset and wait until it is ACTIVE."""
    dataset_id = control.create_dataset(
        datasetName=name,
        description=description,
        clientToken=str(uuid.uuid4()),
    )["datasetId"]
    _created_datasets.append(dataset_id)
    wait_for_dataset(dataset_id)
    print(f"  datasetId : {dataset_id}")
    return dataset_id


REGRESSION_DATASET_ID = create_dataset(
    f"hr_regression_{_SUFFIX}", "HR Assistant conversations generated from CloudWatch traces"
)
FROM_EVALS_DATASET_ID = create_dataset(
    f"hr_from_evals_{_SUFFIX}", "HR Assistant sessions selected by evaluation scores"
)

# Redaction is part of each generation request, so every generation below
# passes the same configuration. EMAIL_ADDRESS is a managed identifier; the
# custom identifier masks the account and routing numbers in one request.
REDACTION = {
    "identifiers": ["EMAIL_ADDRESS"],
    "customDataIdentifiers": [{"name": "BANK_ACCOUNT_OR_ROUTING", "regex": r"\b\d{9,10}\b"}],
}


def cloudwatch_source() -> dict:
    """The CloudWatch Logs source for Part B, ending now.

    Without startTime and endTime, the source covers the last 7 days. The window
    must end after the agent's telemetry for its last turn was exported, so it is
    built when each generation starts.
    """
    return {
        "cloudWatchLogs": {
            "serviceNames": [OTEL_SERVICE_NAME],
            "logGroupNames": ["aws/spans", CW_LOG_GROUP],
            "startTime": _RUN_STARTED_AT - timedelta(minutes=5),
            "endTime": datetime.now(UTC),
        }
    }


# ============================================================
# Part B — CloudWatch Logs source
# ============================================================

print("\n" + "=" * 60)
print("Part B — CloudWatch Logs source")
print("=" * 60)

# ── Step 4: Listed sessions, FIXED, with ground truth and redaction ───────────
#
# selection.identifiers picks sessions by ID (up to 25 sessionIds and 25 traceIds).
# Use it for sessions you already know about: a user complaint, a support ticket,
# or the single-turn requests here.
#
# scenarioType="FIXED" keeps the recorded user turns, so a replay sends the agent
# exactly what the user sent. groundTruth.fields copies what the agent actually
# did into expected_response and expected_trajectory. These values are copied,
# not checked: review them before you treat them as the correct answer.
#
# redactionConfiguration masks sensitive values before examples are written.
# identifiers uses managed data identifiers; customDataIdentifiers adds your own
# regular expressions (up to 10). Masked values are replaced with asterisks.

print("\n[B4] Generating FIXED examples from listed sessions ...")

run_generation(
    REGRESSION_DATASET_ID,
    name="listed_sessions",
    scenario_type="FIXED",
    trace_generation={
        "sourceConfig": cloudwatch_source(),
        "selection": {"identifiers": {"sessionIds": single_turn_ids}},
        "groundTruth": {"fields": ["expected_response", "expected_trajectory"]},
        "redactionConfiguration": REDACTION,
    },
)

# ── Step 5: Attribute and turn-count filters ──────────────────────────────────
#
# selection.filters selects sessions by what is recorded in their spans.
# attributeFilters match span attributes; a session matches if any of its spans
# does. Keys start with "attributes." (or "resource.attributes."), for example
# attributes.gen_ai.tool.name, which Strands records on every tool call.
# turnCount keeps sessions within a range of user turns.
# Filters combine with AND, and cannot be combined with identifiers.

print("\n[B5] Generating FIXED examples from multi-turn sessions that submitted PTO ...")

run_generation(
    REGRESSION_DATASET_ID,
    name="pto_submissions",
    scenario_type="FIXED",
    trace_generation={
        "sourceConfig": cloudwatch_source(),
        "redactionConfiguration": REDACTION,
        "selection": {
            "filters": {
                "attributeFilters": [
                    {
                        "key": "attributes.gen_ai.tool.name",
                        "operator": "Equals",
                        "value": {"stringValue": "submit_pto_request"},
                    }
                ],
                "turnCount": {"min": 2},
            }
        },
        "groundTruth": {"fields": ["expected_trajectory"]},
    },
)

# ── Step 6: DYNAMIC scenarios from multi-turn sessions ────────────────────────
#
# scenarioType="DYNAMIC" (the default) writes a simulated scenario instead of the
# recorded turns: the first input plus an actor_profile that describes the user's
# goal and context. A simulator can then hold a new conversation with the agent,
# which suits multi-turn sessions whose later turns depend on the agent's replies.
# groundTruth is only valid for FIXED scenarios.

print("\n[B6] Generating DYNAMIC scenarios from multi-turn sessions ...")

run_generation(
    REGRESSION_DATASET_ID,
    name="multi_turn_dynamic",
    scenario_type="DYNAMIC",
    trace_generation={
        "sourceConfig": cloudwatch_source(),
        "redactionConfiguration": REDACTION,
        "selection": {"filters": {"turnCount": {"min": 2}}},
    },
)

# ============================================================
# Part C — Batch evaluation source
# ============================================================

print("\n" + "=" * 60)
print("Part C — Batch evaluation source")
print("=" * 60)

# ── Step 7: Score the sessions in a batch evaluation ──────────────────────────
#
# A batch evaluation source reads the sessions a completed batch evaluation
# scored, together with their scores. Run one with Builtin.GoalSuccessRate over
# every session from Part A. The batch reads the stored spans; it does not
# invoke the agent again.
#
# sessionMetadata attaches ground truth per session, as in
# ../dataset-construction/simulate.py. The evaluation API takes assertions as
# {"text": ...} objects; dataset examples take them as plain strings.

print("\n[C7] Scoring the sessions with Builtin.GoalSuccessRate ...")

# Each session's assertions state what the employee wanted (the scenario's
# "goal"), so GoalSuccessRate judges the session against that goal instead of
# inferring one. The pay raise goal is the employee's request; the agent has no
# tool to process it.

_batch_name = f"hr_dsgen_triage_{_SUFFIX}"
_batch_resp = data.start_batch_evaluation(
    batchEvaluationName=_batch_name,
    evaluators=[{"evaluatorId": "Builtin.GoalSuccessRate"}],
    dataSourceConfig={
        "cloudWatchLogs": {
            "serviceNames": [OTEL_SERVICE_NAME],
            "logGroupNames": ["aws/spans", CW_LOG_GROUP],
            "filterConfig": {"sessionIds": list(session_ids.values())},
        }
    },
    evaluationMetadata={
        "sessionMetadata": [
            {
                "sessionId": session_ids[scenario["scenario_id"]],
                "testScenarioId": scenario["scenario_id"],
                "groundTruth": {"inline": {"assertions": [{"text": a} for a in scenario["goal"]]}},
            }
            for scenario in SCENARIOS
        ]
    },
    clientToken=str(uuid.uuid4()),
)
BATCH_ID = _batch_resp["batchEvaluationId"]
BATCH_ARN = _batch_resp["batchEvaluationArn"]
_created_batch_evaluations.append(BATCH_ID)
print(f"  Batch name        : {_batch_name}")
print(f"  batchEvaluationId : {BATCH_ID}")

_BATCH_TERMINAL = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "STOPPED"}
while True:
    _batch = data.get_batch_evaluation(batchEvaluationId=BATCH_ID)
    print(f"  status = {_batch['status']}")
    if _batch["status"] in _BATCH_TERMINAL:
        break
    time.sleep(30)

_batch_ok = _batch["status"] in ("COMPLETED", "COMPLETED_WITH_ERRORS")
if not _batch_ok:
    print(f"  Batch evaluation ended {_batch['status']}: {_batch.get('errorDetails')}")
    print("  Skipping steps 8 and 9, which read from this batch evaluation.")

_results = _batch.get("evaluationResults", {})
print(f"  Sessions completed : {_results.get('numberOfSessionsCompleted', 'N/A')}")
print(f"  Sessions failed    : {_results.get('numberOfSessionsFailed', 'N/A')}")

# ── Step 8: Generate examples from the failed sessions ────────────────────────
#
# evaluatorFilters select sessions by the scores the evaluation gave them. For a
# label evaluator such as GoalSuccessRate, compare stringValue with Equals; for a
# numeric score, use doubleValue with GreaterThan, LessThan, and so on.
#
# No groundTruth here. A failed session's recorded response is the behavior to
# fix, so add expected values after a person reviews each example.
#
# The evaluator's verdicts depend on the agent's replies, so the selection can
# differ between runs. If every session scored "Yes", this generation ends
# FAILED and failureReason says that no session matched.

if _batch_ok:
    print('\n[C8] Generating examples from sessions scored "No" ...')

    run_generation(
        FROM_EVALS_DATASET_ID,
        name="goal_not_met",
        scenario_type="FIXED",
        trace_generation={
            "sourceConfig": {"batchEvaluation": {"batchEvaluationArn": BATCH_ARN}},
            "redactionConfiguration": REDACTION,
            "selection": {
                "filters": {
                    "evaluatorFilters": [
                        {
                            "evaluatorId": "Builtin.GoalSuccessRate",
                            "operator": "Equals",
                            "value": {"stringValue": "No"},
                        }
                    ]
                }
            },
        },
    )

    # ── Step 9: Copy ground truth only from sessions scored "Yes" ─────────────────
    #
    # groundTruth.qualityFilters limits which examples receive copied ground truth,
    # using the same shape as evaluatorFilters. Here every session in the batch is
    # selected, but expected values are copied only where GoalSuccessRate is "Yes".
    # Sessions already written by step 8 are skipped as duplicates, so they keep
    # their empty ground truth.

    print('\n[C9] Copying ground truth only from sessions scored "Yes" ...')

    run_generation(
        FROM_EVALS_DATASET_ID,
        name="goal_met_ground_truth",
        scenario_type="FIXED",
        trace_generation={
            "sourceConfig": {"batchEvaluation": {"batchEvaluationArn": BATCH_ARN}},
            "redactionConfiguration": REDACTION,
            "groundTruth": {
                "fields": ["expected_response", "expected_trajectory"],
                "qualityFilters": [
                    {
                        "evaluatorId": "Builtin.GoalSuccessRate",
                        "operator": "Equals",
                        "value": {"stringValue": "Yes"},
                    }
                ],
            },
        },
    )

# ============================================================
# Part D — Online evaluation source
# ============================================================
#
# An online evaluation config scores live traffic continuously. As a generation
# source it works like a batch evaluation, but over the sessions it scored in a
# time window, so you can keep turning new production failures into examples.
# Online scores arrive several minutes after a session ends, so this part adds
# 15-30 minutes. Pass --skip-online to skip it.

if args.skip_online:
    print("\n[Part D skipped — --skip-online]")
else:
    print("\n" + "=" * 60)
    print("Part D — Online evaluation source")
    print("=" * 60)

    # ── Step 10: Create an online evaluation config ───────────────────────────
    #
    # The config needs an execution role that the evaluation service assumes to
    # read the agent's traces and write the evaluation results. This script creates a role
    # for this run and deletes it in Part F.
    # Config name: alphanumeric + underscores only (no hyphens).

    print("\n[D10] Creating an online evaluation config ...")

    iam = boto3.client("iam")
    _account_id = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    _online_role_name = f"hr_dsgen_online_eval_role_{_SUFFIX}"
    _role_arn = iam.create_role(
        RoleName=_online_role_name,
        AssumeRolePolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": _account_id, "aws:ResourceAccount": _account_id},
                            "ArnLike": {
                                "aws:SourceArn": f"arn:aws:bedrock-agentcore:{REGION}:{_account_id}:online-evaluation-config/*"
                            },
                        },
                    }
                ],
            }
        ),
        Description="Execution role for the dataset generation sample's online evaluation",
    )["Role"]["Arn"]
    iam.put_role_policy(
        RoleName=_online_role_name,
        PolicyName="OnlineEvaluationAccess",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "CloudWatchLogRead",
                        "Effect": "Allow",
                        "Action": ["logs:DescribeLogGroups", "logs:StartQuery", "logs:GetQueryResults"],
                        "Resource": "*",
                    },
                    {
                        "Sid": "CloudWatchLogWriteResults",
                        "Effect": "Allow",
                        "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
                        "Resource": f"arn:aws:logs:{REGION}:{_account_id}:log-group:/aws/bedrock-agentcore/evaluations/*",
                    },
                    {
                        "Sid": "CloudWatchIndexPolicy",
                        "Effect": "Allow",
                        "Action": ["logs:DescribeIndexPolicies", "logs:PutIndexPolicy"],
                        "Resource": [
                            f"arn:aws:logs:{REGION}:{_account_id}:log-group:aws/spans",
                            f"arn:aws:logs:{REGION}:{_account_id}:log-group:aws/spans:*",
                        ],
                    },
                    # Builtin.GoalSuccessRate runs on service-managed capacity, so the
                    # role needs no Bedrock permissions. For a custom evaluator, add
                    # bedrock:InvokeModel on the judge model's ARN.
                ],
            }
        ),
    )
    print(f"  Created IAM role : {_role_arn}")
    print("  Waiting 10s for IAM propagation ...")
    time.sleep(10)

    _online_resp = control.create_online_evaluation_config(
        onlineEvaluationConfigName=f"hr_dsgen_online_{_SUFFIX}",
        # 100% sampling in this example; lower for high-traffic production agents
        rule={"samplingConfig": {"samplingPercentage": 100.0}},
        dataSourceConfig={
            "cloudWatchLogs": {
                "logGroupNames": [CW_LOG_GROUP],
                "serviceNames": [OTEL_SERVICE_NAME],
            }
        },
        evaluators=[{"evaluatorId": "Builtin.GoalSuccessRate"}],
        evaluationExecutionRoleArn=_role_arn,
        enableOnCreate=True,
        clientToken=str(uuid.uuid4()),
    )
    _online_config_id = _online_resp["onlineEvaluationConfigId"]
    ONLINE_CONFIG_ARN = _online_resp["onlineEvaluationConfigArn"]
    print(f"  Config ID  : {_online_config_id}")
    print(f"  Config ARN : {ONLINE_CONFIG_ARN}")

    # ── Step 11: Create new sessions and wait for their online scores ─────────
    #
    # The config scores sessions that run after it is enabled, after each session
    # has been idle for a while. Each result is written to the log group
    # /aws/bedrock-agentcore/evaluations/results/<config-id> with the session ID in
    # attributes, so poll that log group until every new session has a score.

    print("\n[D11] Creating new sessions and waiting for online scores ...")

    _online_started_at = datetime.now(UTC)
    online_session_ids = [
        run_session({"scenario_id": "online-pay-stub", "turns": ["Show me the February 2026 pay stub for EMP-001."]}),
        run_session(
            {"scenario_id": "online-address-change", "turns": ["Please update my home address on file for EMP-001."]}
        ),
    ]

    _results_log_group = f"/aws/bedrock-agentcore/evaluations/results/{_online_config_id}"
    _scored: set[str] = set()
    _deadline = time.monotonic() + 2700
    while len(_scored) < len(online_session_ids):
        try:
            _events = logs.filter_log_events(
                logGroupName=_results_log_group,
                startTime=int(_online_started_at.timestamp() * 1000),
            )["events"]
        except logs.exceptions.ResourceNotFoundException:
            _events = []  # the log group is created with the first result
        for _event in _events:
            _sid = json.loads(_event["message"]).get("attributes", {}).get("session.id")
            if _sid in online_session_ids:
                _scored.add(_sid)
        if len(_scored) == len(online_session_ids):
            break
        if time.monotonic() > _deadline:
            break
        print(f"  Scored {len(_scored)}/{len(online_session_ids)} sessions, checking again in 60s ...")
        time.sleep(60)
    if _scored:
        print(f"  Scored {len(_scored)}/{len(online_session_ids)} sessions.")
    else:
        print("  No online scores after 45 minutes. Skipping step 12; check the config in the AgentCore console.")

    # ── Step 12: Generate examples from the online evaluation results ─────────
    #
    # An onlineEvaluation source takes the config ARN and a time window, and
    # reads the sessions the config scored in that window. The selection options
    # match the batch evaluation source: add evaluatorFilters, as in step 8, to
    # keep only the sessions that failed. Run this regularly to keep turning new
    # production traffic into examples.

    if _scored:
        print("\n[D12] Generating examples from the sessions the online config scored ...")

        # Online results become selectable a few minutes after they appear in the
        # results log group. Until then the generation ends FAILED with "No session
        # in the source matched", so retry a few times before giving up.
        for _attempt in range(5):
            _online_generation = run_generation(
                FROM_EVALS_DATASET_ID,
                name=f"online_scored_sessions_{_attempt + 1}",
                scenario_type="FIXED",
                trace_generation={
                    "sourceConfig": {
                        "onlineEvaluation": {
                            "onlineEvaluationConfigArn": ONLINE_CONFIG_ARN,
                            "startTime": _online_started_at - timedelta(minutes=5),
                            "endTime": datetime.now(UTC),
                        }
                    },
                    "redactionConfiguration": REDACTION,
                },
            )
            if _online_generation.get("status") != "FAILED":
                break
            print("  Online results are not selectable yet, retrying in 120s ...")
            time.sleep(120)

# ============================================================
# Part E — Review, add ground truth, and publish
# ============================================================

print("\n" + "=" * 60)
print("Part E — Review, add ground truth, and publish")
print("=" * 60)

# ── Step 13: List the generated examples ──────────────────────────────────────
#
# Every generated example records where it came from in metadata: the
# generation_id, the source (log groups, batch evaluation ARN, or online
# evaluation config ARN), and source.session_id. Use the session ID to open the
# original trace in the AgentCore Observability console.

print("\n[E13] Listing the generated examples ...")

_dataset_examples = {}
for dataset_id in _created_datasets:
    examples, token = [], None
    while True:
        page = control.list_dataset_examples(
            datasetId=dataset_id, maxResults=100, **({"nextToken": token} if token else {})
        )
        examples.extend(page.get("examples", []))
        token = page.get("nextToken")
        if not token:
            break
    _dataset_examples[dataset_id] = examples
    print(f"\n  {dataset_id} — {len(examples)} example(s)")
    for ex in examples:
        kind = "FIXED" if "turns" in ex else "DYNAMIC"
        first_input = ex.get("input") or ex.get("turns", [{}])[0].get("input", "")
        ground_truth = (
            "yes"
            if ex.get("expected_trajectory") or any(t.get("expected_response") for t in ex.get("turns", []))
            else "no"
        )
        print(f"    [{kind:<7}] {ex['metadata']['source']['session_id'][:40]:<40}  ground truth: {ground_truth}")
        print(f"              > {str(first_input)[:70]}")

# ── Step 14: Add ground truth that a person wrote ─────────────────────────────
#
# Copied ground truth is only as good as the session it came from. Step 4 copied
# the pay-raise reply as expected_response, even though that session failed, and
# step 8 wrote the failure with no expected values at all. After reviewing the
# sessions, write the expected behavior yourself and update the examples.
#
# update_dataset_examples replaces each example with the one you send, matched by
# exampleId, so start from the listed example and change only the ground truth.
# FIXED examples take expected_response per turn, expected_trajectory as tool
# names, and assertions as plain strings.
# DYNAMIC examples have no recorded turns, so this step leaves them alone.

print("\n[E14] Adding ground truth from reviewed sessions ...")

_reviewed = {session_ids[sc["scenario_id"]]: sc for sc in SCENARIOS if "assertions" in sc}
for dataset_id, examples in _dataset_examples.items():
    updates = []
    for ex in examples:
        scenario = _reviewed.get(ex["metadata"]["source"]["session_id"])
        if not scenario or "turns" not in ex:
            continue
        updated = dict(ex, assertions=scenario["assertions"])
        if "expected_response" in scenario:
            updated["turns"] = [dict(ex["turns"][0], expected_response=scenario["expected_response"])]
        if "expected_trajectory" in scenario:
            updated["expected_trajectory"] = scenario["expected_trajectory"]
        updates.append(updated)
        print(f"  {dataset_id[:40]:<40}  {scenario['scenario_id']}")
    if not updates:
        continue
    _resp = control.update_dataset_examples(datasetId=dataset_id, examples=updates, clientToken=str(uuid.uuid4()))
    # The update is asynchronous: the dataset is UPDATING until the DRAFT is rewritten.
    wait_for_dataset(dataset_id)
    print(f"    updatedCount : {_resp.get('updatedCount', '?')}")
    _by_id = {u["exampleId"]: u for u in updates}
    _dataset_examples[dataset_id] = [_by_id.get(ex["exampleId"], ex) for ex in examples]

_examples_path = _RESULTS_DIR / "dataset_examples.json"
_examples_path.write_text(json.dumps(_dataset_examples, indent=2, default=str))
print(f"\n  Results saved: {_examples_path}")

# ── Step 15: Publish each DRAFT as a version ──────────────────────────────────
#
# Generations only change the DRAFT. Publish a version once you have reviewed
# the examples, and pin evaluations to it (see ../dataset-management/) so later
# generations do not change the examples an evaluation runs against.

print("\n[E15] Publishing each DRAFT as version 1 ...")

for dataset_id in _created_datasets:
    if not _dataset_examples[dataset_id]:
        print(f"  {dataset_id}: no examples, not published")
        continue
    _version = control.create_dataset_version(datasetId=dataset_id, clientToken=str(uuid.uuid4()))
    # Publishing is asynchronous: the dataset is UPDATING until the version is ready.
    wait_for_dataset(dataset_id)
    print(f"  {dataset_id}: version {_version.get('datasetVersion', '?')}")

_generations_path = _RESULTS_DIR / "generations.json"
_generations_path.write_text(json.dumps(_generation_records, indent=2, default=str))
print(f"\n  Results saved: {_generations_path}")

# ============================================================
# Part F — Cleanup
# ============================================================
#
# Deletes only what this script created. The HR Assistant runtime is shared by
# all 02-evaluate/ samples; remove it from ../../utils/ when you are done.

print("\n" + "=" * 60)
print("Part F — Cleanup")
print("=" * 60)

_manual: list[str] = []
if args.keep:
    print("\n[F16] Keeping resources (--keep). Delete them later with:")
    for dataset_id in _created_datasets:
        _manual.append(f"aws bedrock-agentcore-control delete-dataset --dataset-id {dataset_id}")
    for batch_id in _created_batch_evaluations:
        _manual.append(f"aws bedrock-agentcore delete-batch-evaluation --batch-evaluation-id {batch_id}")
    if _online_config_id:
        _manual.append(
            f"aws bedrock-agentcore-control delete-online-evaluation-config "
            f"--online-evaluation-config-id {_online_config_id}"
        )
else:
    print("\n[F16] Deleting the resources this script created ...")

    if _online_config_id:
        try:
            # Disable first so the config stops scoring new sessions, then delete it.
            control.update_online_evaluation_config(
                onlineEvaluationConfigId=_online_config_id, executionStatus="DISABLED"
            )
            while (
                control.get_online_evaluation_config(onlineEvaluationConfigId=_online_config_id)["status"] == "UPDATING"
            ):
                time.sleep(5)
            control.delete_online_evaluation_config(onlineEvaluationConfigId=_online_config_id)
            print(f"  Deleted online evaluation config {_online_config_id}")
        except Exception as e:  # noqa: BLE001
            print(f"  Failed to delete online evaluation config {_online_config_id}: {e}")
            _manual.append(
                f"aws bedrock-agentcore-control delete-online-evaluation-config "
                f"--online-evaluation-config-id {_online_config_id}"
            )

    if _online_role_name:
        try:
            iam.delete_role_policy(RoleName=_online_role_name, PolicyName="OnlineEvaluationAccess")
            iam.delete_role(RoleName=_online_role_name)
            print(f"  Deleted IAM role {_online_role_name}")
        except Exception as e:  # noqa: BLE001
            print(f"  Failed to delete IAM role {_online_role_name}: {e}")
            _manual.append(f"aws iam delete-role --role-name {_online_role_name}")

    for batch_id in _created_batch_evaluations:
        try:
            data.delete_batch_evaluation(batchEvaluationId=batch_id)
            print(f"  Deleted batch evaluation {batch_id}")
        except Exception as e:  # noqa: BLE001
            print(f"  Failed to delete batch evaluation {batch_id}: {e}")
            _manual.append(f"aws bedrock-agentcore delete-batch-evaluation --batch-evaluation-id {batch_id}")

    for dataset_id in _created_datasets:
        try:
            control.delete_dataset(datasetId=dataset_id)
            print(f"  Deleted dataset {dataset_id}")
        except Exception as e:  # noqa: BLE001
            print(f"  Failed to delete dataset {dataset_id}: {e}")
            _manual.append(f"aws bedrock-agentcore-control delete-dataset --dataset-id {dataset_id}")

if _manual:
    if not args.keep:
        print(f"\n  {len(_manual)} deletion(s) failed. Run cleanup manually:")
    for command in _manual:
        print(f"    {command}")

# ============================================================
# Summary
# ============================================================

print("\n" + "=" * 60)
print("Summary")
print("=" * 60)
print(f"  Sessions created  : {len(session_ids) + (0 if args.skip_online else 2)}")
print(f"  Generations run   : {len(_generation_records)}")
for record in _generation_records:
    counters = record.get("generationResults", {})
    print(f"    {record['name']:<24} {record['status']:<22} {counters.get('examplesWritten', 0)} written")
for dataset_id in _created_datasets:
    print(f"  Dataset           : {dataset_id} ({len(_dataset_examples[dataset_id])} examples)")
print()
print("  Next steps:")
print("  - Review the examples and source sessions: results/dataset_examples.json")
print("  - Write ground truth for more sessions (step 14), then publish a new version")
print("  - Evaluate against a published version: see ../dataset-management/ (Part C)")
