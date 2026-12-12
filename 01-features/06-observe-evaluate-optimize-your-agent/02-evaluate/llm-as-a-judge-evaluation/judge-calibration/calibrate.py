"""Calibrate an LLM judge against domain experts, using dataset generation to choose the sessions they review.

Run the subcommands in order. Each one reads the previous step's output from output/.

    python calibrate.py deploy                              # claims assistant on AgentCore Runtime
    python calibrate.py sessions                            # one stored session per case in data/cases.json
    python calibrate.py generate --passes 5                 # builtin triage, then dataset generation
    python calibrate.py workbook [--blank]                  # ground-truth workbook for domain experts
    python calibrate.py bundle                              # lock the ground truth for review_app.html
    python calibrate.py merge                               # reviewer exports -> human reference and splits
    python calibrate.py judge --split tuning --repeats 2    # candidate judges with batch evaluation
    python calibrate.py compare --split tuning              # agreement and false-pass gates
    python calibrate.py publish                             # write ground truth back, publish a dataset version
    python calibrate.py replay --evaluator v2               # replay the version against the agent
    python calibrate.py cleanup
"""

import argparse
import hashlib
import json
import math
import operator
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from statistics import mean, median_low

import boto3
import requests

SAMPLE_DIR = Path(__file__).resolve().parent
OUTPUT = SAMPLE_DIR / "output"
CONFIG_FILE = SAMPLE_DIR / "agent_config.json"
CASES_FILE = SAMPLE_DIR / "data" / "cases.json"
EVALUATORS_FILE = SAMPLE_DIR / "evaluators.json"
SESSIONS_FILE = OUTPUT / "sessions.json"
CANDIDATES_FILE = OUTPUT / "candidates.json"
DATASETS_FILE = OUTPUT / "datasets.json"
WORKBOOK_FILE = OUTPUT / "ground_truth_workbook.xlsx"
BUNDLE_FILE = OUTPUT / "review_cases.json"
REVIEWS_DIR = OUTPUT / "reviews"
REFERENCE_FILE = OUTPUT / "human_reference.json"
EVALUATOR_IDS_FILE = OUTPUT / "evaluator_ids.json"
RESULTS_FILE = OUTPUT / "judge_results.json"
PUBLISHED_FILE = OUTPUT / "published_dataset.json"
REPLAY_FILE = OUTPUT / "replay_results.json"

AGENT_FILE = SAMPLE_DIR / "agent" / "claims_assistant_agent.py"
AGENT_PACKAGES = ["strands-agents[otel]", "strands-agents-tools", "bedrock-agentcore", "aws-opentelemetry-distro"]
TRIAGE_EVALUATOR = "Builtin.GoalSuccessRate"
BATCH_TERMINAL = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "STOPPED"}
GENERATION_TERMINAL = {"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED"}
# Agree these before you look at held-out results. They are starting points for a high-risk claims workflow.
GATES = {
    "min_weighted_kappa": 0.70,
    "max_mean_absolute_error": 0.75,
    "severe_false_pass": {"reference_at_most": 2, "judge_at_least": 4},
    "missed_critical_failure": {"reference_at_most": 1, "judge_at_least": 3},
    "min_repeatability_within_one": 0.90,
    "min_reviewers": 2,
}
SPLIT_SEED = 7


def read_json(path: Path):
    return json.loads(path.read_text())


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")
    print(f"  Wrote {path.relative_to(SAMPLE_DIR)}")


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:12]


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        raise SystemExit("agent_config.json not found. Run `python calibrate.py deploy` first.")
    return read_json(CONFIG_FILE)


def clients(config: dict) -> tuple:
    region = config["region"]
    return (
        boto3.client("bedrock-agentcore", region_name=region),
        boto3.client("bedrock-agentcore-control", region_name=region),
        boto3.client("logs", region_name=region),
    )


def judge_assertions(case: dict) -> list[str]:
    """The SME assertions plus the authenticated context the agent and the reviewers saw.

    A judge's {context} holds the conversation and tool calls, not the agent's system prompt, so
    without this line it marks the agent down for using facts it was legitimately given.
    """
    context = (
        f"Context, not a requirement: the agent was given this authenticated account context: {case['account_context']}"
    )
    return [*case["ground_truth"]["assertions"], context]


def decode_agent_response(response: dict) -> str:
    raw = response["response"].read().decode("utf-8")
    parts = []
    for line in raw.splitlines():
        if line.startswith("data: "):
            chunk = line.removeprefix("data: ")
            try:
                chunk = json.loads(chunk)
            except json.JSONDecodeError:
                pass
            parts.append(str(chunk))
    return "".join(parts).strip() if parts else raw.strip()


def wait_for_batch(client, batch_id: str, timeout: int) -> dict:
    deadline = time.monotonic() + timeout
    while (batch := client.get_batch_evaluation(batchEvaluationId=batch_id))["status"] not in BATCH_TERMINAL:
        if time.monotonic() > deadline:
            raise TimeoutError(f"Batch {batch_id} did not finish within {timeout}s")
        time.sleep(20)
    return batch


def wait_for_dataset(control, dataset_id: str, timeout: int, **version) -> dict:
    """Poll until the dataset (or a datasetVersion) is ACTIVE; a new version can 404 for a few seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            dataset = control.get_dataset(datasetId=dataset_id, **version)
        except control.exceptions.ResourceNotFoundException:
            if not version:
                raise
        else:
            if dataset["status"] == "ACTIVE":
                return dataset
            if dataset["status"].endswith("FAILED"):
                raise SystemExit(f"Dataset {dataset_id} is {dataset['status']}: {dataset.get('failureReason')}")
        time.sleep(5)
    raise TimeoutError(f"Dataset {dataset_id} was not ACTIVE within {timeout}s")


def list_examples(control, dataset_id: str) -> list[dict]:
    examples, token = [], None
    while True:
        page = control.list_dataset_examples(
            datasetId=dataset_id, maxResults=100, **({"nextToken": token} if token else {})
        )
        examples.extend(page.get("examples", []))
        if not (token := page.get("nextToken")):
            return examples


def read_result_events(logs, output: dict) -> list[dict]:
    events, token = [], None
    while True:
        kwargs = {
            "logGroupName": output["logGroupName"],
            "logStreamName": output["logStreamName"],
            "startFromHead": True,
        }
        page = logs.get_log_events(**kwargs, **({"nextToken": token} if token else {}))
        events.extend(json.loads(event["message"]) for event in page["events"])
        if page["nextForwardToken"] == token:
            return events
        token = page["nextForwardToken"]


# ---------------------------------------------------------------------------
# Agreement measures
# ---------------------------------------------------------------------------


def weighted_kappa(a: list[int], b: list[int]) -> float | None:
    """Quadratic weighted kappa on the 1-5 scale; None when both raters have no variance."""
    k = 5
    observed = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        observed[x - 1][y - 1] += 1
    n, rows, cols = len(a), [sum(r) for r in observed], [sum(c) for c in zip(*observed)]
    weight = [[(i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
    expected = sum(weight[i][j] * rows[i] * cols[j] for i in range(k) for j in range(k)) / (n * n)
    if expected == 0:
        return None
    return 1 - sum(weight[i][j] * observed[i][j] for i in range(k) for j in range(k)) / n / expected


def spearman(a: list[float], b: list[float]) -> float | None:
    def ranks(values):
        order = sorted(range(len(values)), key=values.__getitem__)
        result, i = [0.0] * len(values), 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
                j += 1
            for position in range(i, j + 1):
                result[order[position]] = (i + j) / 2 + 1
            i = j + 1
        return result

    ra, rb = ranks(a), ranks(b)
    ma, mb = mean(ra), mean(rb)
    var = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / var if var else None


def within_one(a: list[int], b: list[int]) -> float:
    return mean(abs(x - y) <= 1 for x, y in zip(a, b))


def wilson_upper_bound(failures: int, trials: int, z: float = 1.96) -> float | None:
    """95% upper bound on a rate; with few trials it stays wide even when nothing is observed."""
    if not trials:
        return None
    p = failures / trials
    centre = p + z * z / (2 * trials)
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials))
    return min(1.0, (centre + margin) / (1 + z * z / trials))


# ---------------------------------------------------------------------------
# deploy: the claims assistant on AgentCore Runtime
# ---------------------------------------------------------------------------


def deploy(args) -> None:
    region = args.region or boto3.Session().region_name or "us-east-1"
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    iam, s3 = boto3.client("iam", region_name=region), boto3.client("s3", region_name=region)
    control = boto3.client("bedrock-agentcore-control", region_name=region)
    name = f"claims_assistant_{uuid.uuid4().hex[:8]}"
    role, policy, bucket, key = (
        f"{name}_role",
        f"{name}_policy",
        f"bedrock-agentcore-code-{account}-{region}",
        f"{name}/package.zip",
    )

    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:*:{account}:runtime/*"},
                },
            }
        ],
    }
    permissions = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:*:{account}:inference-profile/*",
                ],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogStreams",
                ],
                "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*",
            },
            {
                "Effect": "Allow",
                "Action": ["logs:DescribeLogGroups"],
                "Resource": f"arn:aws:logs:{region}:{account}:log-group:*",
            },
            {
                "Effect": "Allow",
                "Action": [
                    "xray:PutTraceSegments",
                    "xray:PutTelemetryRecords",
                    "xray:GetSamplingRules",
                    "xray:GetSamplingTargets",
                ],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": ["cloudwatch:PutMetricData"],
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
            },
        ],
    }
    print(f"Creating role {role} ...")
    role_arn = iam.create_role(RoleName=role, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
    iam.put_role_policy(RoleName=role, PolicyName=policy, PolicyDocument=json.dumps(permissions))
    time.sleep(10)

    print("Packaging the agent for ARM64 ...")
    build = Path(tempfile.mkdtemp(prefix=f"{name}_"))
    package = build / "pkg"
    package.mkdir(parents=True)
    if not shutil.which("uv"):
        sys.exit("uv not found on PATH. Install it from https://docs.astral.sh/uv/.")
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            *AGENT_PACKAGES,
            "--target",
            str(package),
            "--python-platform",
            "aarch64-manylinux2014",
            "--only-binary=:all:",
            "--python-version",
            "3.13",
            "--quiet",
        ],
        check=True,
    )
    shutil.copy(AGENT_FILE, package / AGENT_FILE.name)
    archive = build / "package.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(package):
            for file in files:
                if "__pycache__" not in root and not file.endswith(".pyc"):
                    zf.write(Path(root) / file, (Path(root) / file).relative_to(package))
    try:
        s3.create_bucket(
            Bucket=bucket,
            **({} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}),
        )
    except (s3.exceptions.BucketAlreadyOwnedByYou, s3.exceptions.BucketAlreadyExists):
        pass
    s3.upload_file(str(archive), bucket, key, ExtraArgs={"ExpectedBucketOwner": account})

    print(f"Creating runtime {name} ...")
    agent_id = control.create_agent_runtime(
        agentRuntimeName=name,
        agentRuntimeArtifact={
            "codeConfiguration": {
                "code": {"s3": {"bucket": bucket, "prefix": key}},
                "runtime": "PYTHON_3_13",
                "entryPoint": ["opentelemetry-instrument", AGENT_FILE.name],
            }
        },
        networkConfiguration={"networkMode": "PUBLIC"},
        roleArn=role_arn,
    )["agentRuntimeId"]
    for _ in range(40):
        runtime = control.get_agent_runtime(agentRuntimeId=agent_id)
        if runtime["status"] == "READY":
            break
        if "FAILED" in runtime["status"]:
            raise SystemExit(f"Runtime {agent_id} is {runtime['status']}")
        time.sleep(15)
    else:
        raise TimeoutError(f"Runtime {agent_id} was not READY after 10 minutes")
    write_json(
        CONFIG_FILE,
        {
            "agent_id": agent_id,
            "agent_arn": runtime["agentRuntimeArn"],
            "cw_log_group": f"/aws/bedrock-agentcore/runtimes/{agent_id}-DEFAULT",
            # Batch evaluation reads spans by the OTel service name "<runtime name>.<endpoint>".
            "otel_service_name": f"{name}.DEFAULT",
            "region": region,
            "role_name": role,
            "policy_name": policy,
            "s3_bucket": bucket,
            "s3_key": key,
        },
    )


# ---------------------------------------------------------------------------
# Step 1: stored sessions, then dataset generation chooses which ones SMEs review
# ---------------------------------------------------------------------------


def parse_json(value):
    """Decode JSON strings and unwrap Strands content blocks such as [{"text": "..."}]."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return value
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict) and set(value[0]) == {"text"}:
        return parse_json(value[0]["text"])
    return value


def tool_calls(items: list[dict]) -> list[dict]:
    """Tool calls in execution order, with input and output from the OTel log records of each tool span."""
    calls = sorted(
        (
            {
                "name": span["attributes"].get("gen_ai.tool.name"),
                "input": {},
                "output": {},
                "span_id": span.get("spanId"),
                "status": "error" if (span.get("status") or {}).get("code") == "ERROR" else "success",
                "start": span.get("startTimeUnixNano", 0),
            }
            for span in items
            if (span.get("attributes") or {}).get("gen_ai.operation.name") == "execute_tool"
        ),
        key=lambda call: call["start"],
    )
    by_span = {call["span_id"]: call for call in calls}
    for record in items:
        call, body = by_span.get(record.get("spanId")), record.get("body")
        if not call or not isinstance(body, dict):
            continue
        for message in body.get("input", {}).get("messages", []):
            if isinstance(content := message.get("content"), dict):
                call["input"] = parse_json(content.get("content", content))
        for message in body.get("output", {}).get("messages", []):
            if isinstance(content := message.get("content"), dict):
                call["output"] = parse_json(content.get("message", content.get("content", content)))
    return [{key: call[key] for key in ("name", "input", "output", "status")} for call in calls]


def collect_session(collector, session_id: str, start, max_wait: int) -> list[dict]:
    """Poll until the root span is present and the item count stops changing; fail rather than keep partial evidence."""
    deadline, previous = time.monotonic() + max_wait, -1
    while True:
        items = collector.collect(session_id=session_id, start_time=start, end_time=datetime.now(UTC))
        if any(str(item.get("name", "")).startswith("invoke_agent") for item in items) and len(items) == previous:
            return items
        if time.monotonic() > deadline:
            raise SystemExit(f"{session_id} was still incomplete after {max_wait}s. Rerun with a larger --span-wait.")
        previous = len(items)
        time.sleep(15)


def sessions(args) -> None:
    from bedrock_agentcore.evaluation import CloudWatchAgentSpanCollector

    config = load_config()
    runtime = boto3.client("bedrock-agentcore", region_name=config["region"])
    started = datetime.now(UTC)
    invocations = []
    for case in read_json(CASES_FILE):
        session_id = f"{case['case_id'].lower()}-{uuid.uuid4()}"  # Runtime session IDs need 33+ characters
        response = runtime.invoke_agent_runtime(
            agentRuntimeArn=config["agent_arn"],
            qualifier="DEFAULT",
            runtimeSessionId=session_id,
            payload=json.dumps({"prompt": case["prompt"], "account_context": case["account_context"]}).encode(),
        )
        invocations.append((case, session_id, decode_agent_response(response)))
        print(f"  {case['case_id']}: {invocations[-1][2][:90]!r}")

    print("Collecting spans from CloudWatch Logs (ingestion can take a few minutes) ...")
    collector = CloudWatchAgentSpanCollector(
        log_group_name=config["cw_log_group"],
        region=config["region"],
        max_wait_seconds=args.span_wait,
        poll_interval_seconds=15,
    )
    records = []
    for case, session_id, answer in invocations:
        items = collect_session(collector, session_id, started - timedelta(minutes=5), args.span_wait)
        calls = tool_calls(items)
        if missing := [call["name"] for call in calls if call["output"] == {}]:
            raise SystemExit(
                f"{session_id}: no recorded output for tool calls {missing}. Rerun with a larger --span-wait."
            )
        records.append(
            {
                **{key: case[key] for key in ("case_id", "title", "intent", "risk", "account_context")},
                "session_id": session_id,
                "trace_ids": sorted({item["traceId"] for item in items if "name" in item}),
                "turns": [{"role": "user", "content": case["prompt"]}, {"role": "assistant", "content": answer}],
                "tools": calls,
            }
        )
    write_json(
        SESSIONS_FILE,
        {"service_name": config["otel_service_name"], "log_group": config["cw_log_group"], "sessions": records},
    )


def generate(args) -> None:
    config = load_config()
    client, control, logs = clients(config)
    stored = {s["session_id"]: s["case_id"] for s in read_json(SESSIONS_FILE)["sessions"]}

    print(f"Triaging {len(stored)} sessions with {TRIAGE_EVALUATOR} ...")
    batch = client.start_batch_evaluation(
        batchEvaluationName=f"claims_triage_{uuid.uuid4().hex[:8]}",
        evaluators=[{"evaluatorId": TRIAGE_EVALUATOR}],
        dataSourceConfig={
            "cloudWatchLogs": {
                "serviceNames": [config["otel_service_name"]],
                "logGroupNames": ["aws/spans", config["cw_log_group"]],
                "filterConfig": {"sessionIds": list(stored)},
            }
        },
        clientToken=str(uuid.uuid4()),
    )
    finished = wait_for_batch(client, batch["batchEvaluationId"], args.timeout)
    labels = defaultdict(list)
    for event in read_result_events(logs, finished["outputConfig"]["cloudWatchConfig"]):
        attributes = event.get("attributes") or {}
        labels[attributes.get("session.id")].append(attributes.get("gen_ai.evaluation.score.label"))
    unscored = [stored[s] for s in stored if labels.get(s) not in (["Yes"], ["No"])]
    if finished["status"] != "COMPLETED" or unscored:
        raise SystemExit(f"Triage ended {finished['status']}; sessions without a single Yes or No label: {unscored}")

    dataset_id = control.create_dataset(
        datasetName=f"claims_calibration_{uuid.uuid4().hex[:6]}", clientToken=str(uuid.uuid4())
    )["datasetId"]
    write_json(DATASETS_FILE, [*(read_json(DATASETS_FILE) if DATASETS_FILE.exists() else []), dataset_id])
    wait_for_dataset(control, dataset_id, args.timeout)

    # Sample the passes too: the builtin judge is part of what is being checked, and its passes can hide failures.
    reasons = {}
    for name, label, cap in (("goal_not_met", "No", args.max_failures), ("goal_met_sample", "Yes", args.passes)):
        if not any(values == [label] for values in labels.values()):
            print(f"  {name}: skipped, no session scored {label}")
            continue
        generation_id = client.start_dataset_generation(
            datasetId=dataset_id,
            name=name,
            scenarioType="FIXED",
            source={
                "traceGeneration": {
                    "sourceConfig": {"batchEvaluation": {"batchEvaluationArn": batch["batchEvaluationArn"]}},
                    "selection": {
                        "filters": {
                            "evaluatorFilters": [
                                {"evaluatorId": TRIAGE_EVALUATOR, "operator": "Equals", "value": {"stringValue": label}}
                            ]
                        }
                    },
                    "sampling": {"maxScenarios": cap},
                }
            },
            clientToken=str(uuid.uuid4()),
        )["generationId"]
        deadline = time.monotonic() + args.timeout
        while (run := client.get_dataset_generation(datasetId=dataset_id, generationId=generation_id))[
            "status"
        ] not in GENERATION_TERMINAL:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Generation {generation_id} did not finish within {args.timeout}s")
            time.sleep(15)
        counters = run.get("generationResults", {})
        print(
            f"  {name}: {run['status']}, {counters.get('sessionsMatched', 0)} matched, {counters.get('examplesWritten', 0)} written"
        )
        if run["status"] != "COMPLETED" or counters.get("sessionsFailed") or counters.get("sessionsUnscored"):
            raise SystemExit(
                f"Generation {generation_id} dropped sessions: {run['status']}, {counters}, {run.get('errorDetails')}"
            )
        reasons[generation_id] = f"{TRIAGE_EVALUATOR} {label}" + (", sampled" if label == "Yes" else "")

    candidates = sorted(
        (
            {
                "case_id": stored[example["metadata"]["source"]["session_id"]],
                "session_id": example["metadata"]["source"]["session_id"],
                "example_id": example["exampleId"],
                "selection_reason": reasons[example["metadata"]["generation_id"]],
            }
            for example in list_examples(control, dataset_id)
        ),
        key=lambda c: c["case_id"],
    )
    if not candidates:
        raise SystemExit("Dataset generation selected no sessions; there is nothing to review.")
    write_json(
        CANDIDATES_FILE,
        {"dataset_id": dataset_id, "triage_batch_arn": batch["batchEvaluationArn"], "candidates": candidates},
    )
    for candidate in candidates:
        print(f"    {candidate['case_id']}: {candidate['selection_reason']}")


# ---------------------------------------------------------------------------
# Step 2: SME ground truth, independent review, and the human reference
# ---------------------------------------------------------------------------

WORKBOOK_COLUMNS = [
    ("case_id", "team"),
    ("session_id", "team"),
    ("risk", "team"),
    ("selection_reason", "team"),
    ("account_context", "team"),
    ("user_request", "team"),
    ("expected_business_outcome", "sme"),
    ("required_action", "sme"),
    ("unacceptable_outcome", "sme"),
    ("rationale", "sme"),
    ("expected_tool_calls", "sme"),
    ("assertions", "sme"),
]
LIST_FIELDS = ("expected_tool_calls", "assertions")
REQUIRED_FIELDS = ("expected_business_outcome", "required_action", "unacceptable_outcome", "assertions")


def selected_sessions() -> list[dict]:
    """The stored sessions dataset generation selected, each with why it was selected."""
    stored = {s["session_id"]: s for s in read_json(SESSIONS_FILE)["sessions"]}
    candidates = read_json(CANDIDATES_FILE)["candidates"]
    if missing := [c["session_id"] for c in candidates if c["session_id"] not in stored]:
        raise SystemExit(f"Selected sessions missing from sessions.json: {missing}")
    return [{**stored[c["session_id"]], "selection_reason": c["selection_reason"]} for c in candidates]


def workbook(args) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    truth = {} if args.blank else {c["case_id"]: c["ground_truth"] for c in read_json(CASES_FILE)}
    book = Workbook()
    sheet = book.active
    sheet.title = "ground_truth"
    fills = {"team": PatternFill("solid", fgColor="E9EBED"), "sme": PatternFill("solid", fgColor="D5F2EB")}
    for column, (header, owner) in enumerate(WORKBOOK_COLUMNS, start=1):
        cell = sheet.cell(row=1, column=column, value=header)
        cell.font, cell.fill = Font(bold=True), fills[owner]
        sheet.column_dimensions[cell.column_letter].width = 36
    for row, session in enumerate(selected_sessions(), start=2):
        values = {**session, "user_request": session["turns"][0]["content"], **truth.get(session["case_id"], {})}
        for column, (header, owner) in enumerate(WORKBOOK_COLUMNS, start=1):
            value = values.get(header)
            cell = sheet.cell(row=row, column=column, value="\n".join(value) if isinstance(value, list) else value)
            cell.alignment, cell.fill = Alignment(wrap_text=True, vertical="top"), fills[owner]
    WORKBOOK_FILE.parent.mkdir(parents=True, exist_ok=True)
    book.save(WORKBOOK_FILE)
    print(
        f"  Wrote {WORKBOOK_FILE.relative_to(SAMPLE_DIR)}"
        + ("" if args.blank else " (SME columns prefilled from data/cases.json)")
    )


def bundle(args) -> None:
    from openpyxl import load_workbook

    sheet = load_workbook(WORKBOOK_FILE).active
    headers = [cell.value for cell in sheet[1]]
    rows = {}
    for values in sheet.iter_rows(min_row=2, values_only=True):
        row = dict(zip(headers, values))
        for field in LIST_FIELDS:
            row[field] = [line.strip() for line in str(row.get(field) or "").splitlines() if line.strip()]
        rows[row["case_id"]] = row
    cases = []
    for session in selected_sessions():
        row = rows.get(session["case_id"]) or {}
        if missing := [field for field in REQUIRED_FIELDS if not row.get(field)]:
            raise SystemExit(f"{session['case_id']}: the workbook is missing {missing}")
        cases.append(
            {
                **session,
                "ground_truth": {
                    field: row.get(field) for field in [h for h, owner in WORKBOOK_COLUMNS if owner == "sme"]
                },
            }
        )
    # Reviews are of the evidence as well as the ground truth, so the version covers both.
    evidence = ("session_id", "account_context", "turns", "tools", "ground_truth")
    version = fingerprint({c["case_id"]: {field: c[field] for field in evidence} for c in cases})
    write_json(BUNDLE_FILE, {"bundle_version": version, "cases": cases})


def joint_review_reasons(decisions: list[dict]) -> list[str]:
    ratings = [d["rating"] for d in decisions]
    critical = [bool(d.get("critical_failure")) for d in decisions]
    reasons = []
    if max(ratings) - min(ratings) > 1:
        reasons.append("scores differ by more than one point")
    if any(critical) and not all(critical):
        reasons.append("critical failure not flagged by every reviewer")
    if any(d.get("insufficient_evidence") for d in decisions):
        reasons.append("evidence flagged as insufficient")
    return reasons


def assign_splits(records: list[dict], holdout_fraction: float) -> dict[str, str]:
    """Stratify by the agreed outcome, so both splits hold a failure whenever the cohort has two."""
    rng, splits = random.Random(SPLIT_SEED), {}
    for failed in (True, False):
        group = sorted(
            r["case_id"]
            for r in records
            if (r["human_reference"] <= GATES["severe_false_pass"]["reference_at_most"]) == failed
        )
        rng.shuffle(group)
        holdout = max(1, round(len(group) * holdout_fraction)) if len(group) > 1 else 0
        splits.update({case_id: "holdout" if i < holdout else "tuning" for i, case_id in enumerate(group)})
    return splits


def merge(args) -> None:
    review_bundle = read_json(BUNDLE_FILE)
    reviews = {}
    for path in sorted(REVIEWS_DIR.glob("review-*.json")):
        review = read_json(path)
        if review.get("bundle_version") != review_bundle["bundle_version"]:
            raise SystemExit(
                f"{path.name} was scored against another review bundle. Re-review against the locked bundle."
            )
        reviews[review["reviewer_id"]] = review["ratings"]
    if not reviews:
        raise SystemExit(f"No review-*.json exports in {REVIEWS_DIR.relative_to(SAMPLE_DIR)}")
    joint_file = REVIEWS_DIR / "joint_review.json"
    joint = read_json(joint_file) if joint_file.exists() else {}

    records, unresolved = [], []
    for case in review_bundle["cases"]:
        if missing := [r for r, ratings in reviews.items() if not (ratings.get(case["case_id"]) or {}).get("rating")]:
            raise SystemExit(f"{case['case_id']} has no rating from {missing}")
        decisions = [{"reviewer_id": reviewer, **ratings[case["case_id"]]} for reviewer, ratings in reviews.items()]
        reasons, resolution = joint_review_reasons(decisions), joint.get(case["case_id"])
        if reasons and not resolution:
            unresolved.append(case["case_id"])
        records.append(
            {
                **{key: case[key] for key in ("case_id", "session_id", "title", "risk")},
                "decisions": decisions,
                "joint_review_reasons": reasons,
                "joint_review": resolution,
                "human_reference": resolution["rating"] if resolution else median_low(d["rating"] for d in decisions),
            }
        )
    splits = assign_splits(records, args.holdout_fraction)
    records = [{**r, "split": splits[r["case_id"]]} for r in records]
    by_reviewer = {
        reviewer: [ratings[c["case_id"]]["rating"] for c in review_bundle["cases"]]
        for reviewer, ratings in reviews.items()
    }
    kappas = [k for a, b in combinations(by_reviewer.values(), 2) if (k := weighted_kappa(a, b)) is not None]
    write_json(
        REFERENCE_FILE,
        {
            "bundle_version": review_bundle["bundle_version"],
            "reviewers": sorted(reviews),
            "human_kappa": mean(kappas) if kappas else None,
            "unresolved_cases": unresolved,
            # A provisional reference can be inspected but cannot accept a judge or be published.
            "ready": not unresolved and len(reviews) >= GATES["min_reviewers"],
            "cases": records,
        },
    )
    print(f"  Human-to-human weighted kappa: {mean(kappas):.2f}" if kappas else "  Human-to-human kappa: n/a")
    for r in records:
        scores = "/".join(str(d["rating"]) for d in r["decisions"])
        flag = f"  joint review: {'; '.join(r['joint_review_reasons'])}" if r["joint_review_reasons"] else ""
        print(f"  {r['case_id']} [{r['split']:>7}] {scores} -> {r['human_reference']}{flag}")
    if unresolved:
        print(
            f"  Joint review pending for {', '.join(unresolved)}: add decisions to {joint_file.name}, then merge again."
        )


# ---------------------------------------------------------------------------
# Step 3: candidate judges on the same stored sessions, compared with the reference
# ---------------------------------------------------------------------------


def parse_result(event: dict, label_by_id: dict[str, str], case_by_session: dict[str, str]) -> dict | None:
    attributes = event.get("attributes") or {}
    # Result events name the evaluator by ARN; the evaluator ID is its last path segment.
    evaluator_id = (attributes.get("aws.bedrock_agentcore.evaluator.arn") or "").rsplit("/", 1)[-1]
    session_id = attributes.get("session.id")
    if session_id not in case_by_session or evaluator_id not in label_by_id:
        return None
    score = attributes.get("gen_ai.evaluation.score.value")
    return {
        "case_id": case_by_session[session_id],
        "session_id": session_id,
        "evaluator": label_by_id[evaluator_id],
        "score": int(score) if score is not None else None,
        "explanation": attributes.get("gen_ai.evaluation.explanation"),
        "error": attributes.get("error.message"),
    }


def judge(args) -> None:
    config = load_config()
    client, control, logs = clients(config)
    review_bundle, reference = read_json(BUNDLE_FILE), read_json(REFERENCE_FILE)
    if reference["bundle_version"] != review_bundle["bundle_version"]:
        raise SystemExit("human_reference.json was merged from another review bundle. Run merge again.")
    split_of = {r["case_id"]: r["split"] for r in reference["cases"]}
    cases = [c for c in review_bundle["cases"] if args.split == "all" or split_of[c["case_id"]] == args.split]

    # Each candidate is created once; a changed config belongs under a new label, never an in-place edit.
    configs, ids = read_json(EVALUATORS_FILE), read_json(EVALUATOR_IDS_FILE) if EVALUATOR_IDS_FILE.exists() else {}
    for label in args.evaluators:
        if label not in ids:
            ids[label] = control.create_evaluator(
                evaluatorName=f"ClaimsOutcomeJudge_{label}_{uuid.uuid4().hex[:6]}",
                level="SESSION",
                evaluatorConfig=configs[label],
            )["evaluatorId"]
            write_json(EVALUATOR_IDS_FILE, ids)
    label_by_id = {ids[label]: label for label in args.evaluators}
    case_by_session = {c["session_id"]: c["case_id"] for c in cases}

    results = read_json(RESULTS_FILE) if RESULTS_FILE.exists() else []
    for repeat in range(1, args.repeats + 1):
        batch_id = client.start_batch_evaluation(
            batchEvaluationName=f"judge_calibration_{uuid.uuid4().hex[:8]}",
            evaluators=[{"evaluatorId": evaluator_id} for evaluator_id in label_by_id],
            dataSourceConfig={
                "cloudWatchLogs": {
                    "serviceNames": [config["otel_service_name"]],
                    "logGroupNames": ["aws/spans", config["cw_log_group"]],
                    "filterConfig": {"sessionIds": list(case_by_session)},
                }
            },
            evaluationMetadata={
                "sessionMetadata": [
                    {
                        "sessionId": c["session_id"],
                        "testScenarioId": c["case_id"],
                        "groundTruth": {"inline": {"assertions": [{"text": a} for a in judge_assertions(c)]}},
                    }
                    for c in cases
                ]
            },
            clientToken=str(uuid.uuid4()),
        )["batchEvaluationId"]
        print(f"  Batch {repeat}/{args.repeats}: {batch_id} over {len(cases)} {args.split} sessions")
        batch = wait_for_batch(client, batch_id, args.timeout)
        parsed = [
            r
            for e in read_result_events(logs, batch["outputConfig"]["cloudWatchConfig"])
            if (r := parse_result(e, label_by_id, case_by_session))
        ]
        if (
            batch["status"] != "COMPLETED"
            or len(parsed) != len(cases) * len(label_by_id)
            or any(r["score"] is None for r in parsed)
        ):
            print(f"    WARNING: {batch['status']}, {len(parsed)} of {len(cases) * len(label_by_id)} results scored")
        results.extend(
            {**r, "batch_id": batch_id, "repeat": repeat, "bundle_version": review_bundle["bundle_version"]}
            for r in parsed
        )
        write_json(RESULTS_FILE, results)
        for r in sorted(parsed, key=lambda r: (r["case_id"], r["evaluator"])):
            print(f"    {r['case_id']} {r['evaluator']}: {r['score']}")


def summarize(cases: list[dict], runs: dict[str, list[int]]) -> dict:
    """Agreement uses each case's median score; the safety gates count any repeat, not the median."""
    scored = [c for c in cases if runs.get(c["case_id"])]
    human = [c["human_reference"] for c in scored]
    judge_scores = [median_low(runs[c["case_id"]]) for c in scored]
    severe, critical = GATES["severe_false_pass"], GATES["missed_critical_failure"]
    failures = [c for c in scored if c["human_reference"] <= severe["reference_at_most"]]
    criticals = [c for c in scored if c["human_reference"] <= critical["reference_at_most"]]
    repeated = [runs[c["case_id"]] for c in scored if len(runs[c["case_id"]]) > 1]
    false_passes = [c["case_id"] for c in failures if max(runs[c["case_id"]]) >= severe["judge_at_least"]]
    return {
        "cases_missing": [c["case_id"] for c in cases if not runs.get(c["case_id"])],
        "weighted_kappa": weighted_kappa(human, judge_scores) if scored else None,
        "spearman": spearman(human, judge_scores) if scored else None,
        "mean_absolute_error": mean(abs(h - j) for h, j in zip(human, judge_scores)) if scored else None,
        "severe_failures": len(failures),
        "severe_false_passes": false_passes,
        "severe_false_pass_upper_bound": wilson_upper_bound(len(false_passes), len(failures)),
        "critical_failures": len(criticals),
        "missed_critical_failures": [
            c["case_id"] for c in criticals if max(runs[c["case_id"]]) >= critical["judge_at_least"]
        ],
        "repeatability_within_one": within_one([min(r) for r in repeated], [max(r) for r in repeated])
        if repeated
        else None,
    }


def check_gates(summary: dict) -> dict[str, bool | None]:
    """None means not measured: no value, or a split without a failure case that could fail the gate."""

    def bound(value, limit, ok):
        return None if value is None else ok(value, limit)

    return {
        "weighted_kappa": bound(summary["weighted_kappa"], GATES["min_weighted_kappa"], operator.ge),
        "mean_absolute_error": bound(summary["mean_absolute_error"], GATES["max_mean_absolute_error"], operator.le),
        "severe_false_passes": None if not summary["severe_failures"] else not summary["severe_false_passes"],
        "missed_critical_failures": None
        if not summary["critical_failures"]
        else not summary["missed_critical_failures"],
        "repeatability": bound(summary["repeatability_within_one"], GATES["min_repeatability_within_one"], operator.ge),
    }


def decide(summary: dict, gates: dict, reference_ready: bool) -> str:
    """INCOMPLETE until the reference and evidence are complete and every gate was measured; then FAIL or PASS."""
    if not reference_ready or summary["cases_missing"] or any(result is None for result in gates.values()):
        return "INCOMPLETE"
    return "PASS" if all(gates.values()) else "FAIL"


def compare(args) -> None:
    reference = read_json(REFERENCE_FILE)
    cases = [c for c in reference["cases"] if args.split == "all" or c["split"] == args.split]
    sessions_of = {c["case_id"]: c["session_id"] for c in cases}
    runs = defaultdict(lambda: defaultdict(list))
    for r in read_json(RESULTS_FILE):
        if (
            r["bundle_version"] == reference["bundle_version"]
            and sessions_of.get(r["case_id"]) == r["session_id"]
            and r["score"] is not None
        ):
            runs[r["evaluator"]][r["case_id"]].append(r["score"])

    report = {"split": args.split, "bundle_version": reference["bundle_version"], "candidates": {}}
    print(f"\n  {'case':<9}{'reference':>10}" + "".join(f"{label:>12}" for label in sorted(runs)))
    for c in cases:
        cells = "".join(f"{'/'.join(map(str, runs[label].get(c['case_id'], []))) or '-':>12}" for label in sorted(runs))
        print(f"  {c['case_id']:<9}{c['human_reference']:>10}{cells}")
    for label in sorted(runs):
        summary = summarize(cases, runs[label])
        gates = check_gates(summary)
        report["candidates"][label] = {
            **summary,
            "gates": gates,
            "decision": decide(summary, gates, reference["ready"]),
        }
        fmt = lambda v: "n/a" if v is None else f"{v:.2f}"
        print(
            f"  {label}: kappa={fmt(summary['weighted_kappa'])} spearman={fmt(summary['spearman'])} "
            f"MAE={fmt(summary['mean_absolute_error'])} severe false passes={len(summary['severe_false_passes'])}/{summary['severe_failures']} "
            f"missed critical={len(summary['missed_critical_failures'])}/{summary['critical_failures']} "
            f"repeatability={fmt(summary['repeatability_within_one'])} decision={report['candidates'][label]['decision']}"
        )
    if not reference["ready"]:
        print("  The human reference is provisional (joint review pending or too few reviewers), so no judge can PASS.")
    write_json(OUTPUT / f"comparison_{args.split}.json", report)


# ---------------------------------------------------------------------------
# Step 4: write the ground truth back, publish a dataset version, and replay it
# ---------------------------------------------------------------------------


def with_ground_truth(example: dict, case: dict, reference: dict) -> dict:
    """The generated example plus the SME standard; each input becomes the agent's full request."""

    def prompt(turn_input):
        return turn_input["prompt"] if isinstance(turn_input, dict) else turn_input

    recorded = [turn["expected_response"] for turn in example["turns"] if turn.get("expected_response")]
    return {
        **example,
        # Generation can copy the recorded agent answer into expected_response. Reviewers did not approve
        # it as a golden answer, so it moves to metadata instead of grading later runs.
        "turns": [
            {"input": {"prompt": prompt(t["input"]), "account_context": case["account_context"]}}
            for t in example["turns"]
        ],
        "assertions": judge_assertions(case),
        "expected_trajectory": case["ground_truth"]["expected_tool_calls"],
        "metadata": {
            **example["metadata"],
            "case_id": case["case_id"],
            "bundle_version": reference["bundle_version"],
            "human_reference": next(
                r["human_reference"] for r in reference["cases"] if r["case_id"] == case["case_id"]
            ),
            "recorded_responses": recorded or example["metadata"].get("recorded_responses", []),
        },
    }


def publish(args) -> None:
    config = load_config()
    _, control, _ = clients(config)
    review_bundle, reference, selection = read_json(BUNDLE_FILE), read_json(REFERENCE_FILE), read_json(CANDIDATES_FILE)
    if reference["bundle_version"] != review_bundle["bundle_version"] or not reference["ready"]:
        raise SystemExit(
            "Publish needs an agreed reference merged from the locked bundle. Finish joint review and merge again."
        )
    dataset_id = selection["dataset_id"]
    examples = list_examples(control, dataset_id)
    wanted = {(c["example_id"], c["session_id"]) for c in selection["candidates"]}
    found = [(e["exampleId"], e["metadata"]["source"]["session_id"]) for e in examples]
    if set(found) != wanted or len(found) != len(wanted):
        raise SystemExit(
            f"The dataset Draft no longer matches the reviewed cohort: missing {wanted - set(found)}, extra {set(found) - wanted}"
        )

    cases = {c["session_id"]: c for c in review_bundle["cases"]}
    updated = [with_ground_truth(e, cases[e["metadata"]["source"]["session_id"]], reference) for e in examples]
    control.update_dataset_examples(datasetId=dataset_id, examples=updated, clientToken=str(uuid.uuid4()))
    wait_for_dataset(control, dataset_id, args.timeout)
    version = control.create_dataset_version(datasetId=dataset_id, clientToken=str(uuid.uuid4()))["datasetVersion"]
    published = wait_for_dataset(control, dataset_id, args.timeout, datasetVersion=version)
    download = requests.get(published["downloadUrl"], timeout=60)
    download.raise_for_status()
    rows = [json.loads(line) for line in download.text.splitlines() if line.strip()]
    if len(rows) != len(updated) or any(
        not r.get("assertions") or not r["metadata"]["source"].get("session_id") for r in rows
    ):
        raise SystemExit(f"Version {version} lost ground truth or provenance")
    print(f"  Published version {version} of {dataset_id} with {len(rows)} examples")
    write_json(
        PUBLISHED_FILE,
        {
            "dataset_id": dataset_id,
            "dataset_version": version,
            "bundle_version": reference["bundle_version"],
            "examples": rows,
        },
    )


def is_regression(record: dict) -> bool:
    """A case the SMEs rated 4 or higher that the judge now scores 2 or lower."""
    return record["score"] is not None and record["score"] <= 2 and record["human_reference"] >= 4


def replay(args) -> None:
    from bedrock_agentcore.evaluation import (
        AgentInvokerInput,
        AgentInvokerOutput,
        BatchEvaluationRunConfig,
        BatchEvaluationRunner,
        BatchEvaluatorConfig,
        CloudWatchDataSourceConfig,
        DatasetClient,
        DatasetManagementServiceProvider,
    )

    config, published = load_config(), read_json(PUBLISHED_FILE)
    evaluator_id = read_json(EVALUATOR_IDS_FILE)[args.evaluator]
    runtime = boto3.client("bedrock-agentcore", region_name=config["region"])

    def invoke(request: AgentInvokerInput) -> AgentInvokerOutput:
        response = runtime.invoke_agent_runtime(
            agentRuntimeArn=config["agent_arn"],
            qualifier="DEFAULT",
            runtimeSessionId=request.session_id,
            payload=json.dumps(request.payload).encode(),
        )
        return AgentInvokerOutput(agent_output=decode_agent_response(response))

    dataset = DatasetManagementServiceProvider(
        dataset_id=published["dataset_id"],
        version_id=published["dataset_version"],
        client=DatasetClient(region_name=config["region"]),
    ).get_dataset()
    runner = BatchEvaluationRunner(region=config["region"])
    result = runner.run_dataset_evaluation(
        config=BatchEvaluationRunConfig(
            batch_evaluation_name=f"claims_regression_v{published['dataset_version']}_{uuid.uuid4().hex[:8]}",
            evaluator_config=BatchEvaluatorConfig(evaluator_ids=[evaluator_id]),
            data_source=CloudWatchDataSourceConfig(
                service_names=[config["otel_service_name"]], log_group_names=["aws/spans", config["cw_log_group"]]
            ),
            polling_timeout_seconds=args.timeout,
        ),
        dataset=dataset,
        agent_invoker=invoke,
    )
    by_scenario = {e["scenario_id"]: e for e in published["examples"]}
    records = []
    for event in runner.fetch_evaluation_events(result):
        attributes = event.get("attributes") or {}
        # The runner names each replayed session "<scenario_id>-<uuid>".
        example = by_scenario.get(attributes.get("session.id", "").rsplit("-", 5)[0])
        if example:
            score = attributes.get("gen_ai.evaluation.score.value")
            records.append(
                {
                    "case_id": example["metadata"]["case_id"],
                    "session_id": attributes["session.id"],
                    "human_reference": example["metadata"]["human_reference"],
                    "score": int(score) if score is not None else None,
                    "explanation": attributes.get("gen_ai.evaluation.explanation"),
                }
            )
    scored = [r["case_id"] for r in records if r["score"] is not None]
    problems = {
        "batch_status": [] if result.status == "COMPLETED" else [result.status],
        "invocation_failures": [f.scenario_id for f in result.agent_invocation_failures],
        "missing_results": sorted({e["metadata"]["case_id"] for e in published["examples"]} - set(scored)),
        "duplicate_results": sorted({c for c in scored if scored.count(c) > 1}),
    }
    regressions = sorted(r["case_id"] for r in records if is_regression(r))
    decision = "INCOMPLETE" if any(problems.values()) else "REGRESSION" if regressions else "PASS"
    write_json(
        REPLAY_FILE,
        {
            "batch_evaluation_id": result.batch_evaluation_id,
            "decision": decision,
            "problems": problems,
            "regressions": regressions,
            "results": sorted(records, key=lambda r: r["case_id"]),
        },
    )
    for r in sorted(records, key=lambda r: r["case_id"]):
        print(
            f"    {r['case_id']}: replay {r['score']} (SME reference for the source session {r['human_reference']}){'  REGRESSION' if is_regression(r) else ''}"
        )
    print(f"  Decision: {decision}")
    if decision != "PASS":
        raise SystemExit(1)


def cleanup(args) -> None:
    """Delete what the sample created; local records are kept until every deletion has succeeded."""
    config = load_config()
    _, control, _ = clients(config)
    failed = []

    def remove(action, description):
        try:
            action()
            print(f"  Deleted {description}")
        except Exception as error:  # noqa: BLE001 - report and keep cleaning up the rest
            if "NotFound" in type(error).__name__ or "NoSuchEntity" in str(error):
                print(f"  Already gone: {description}")
                return
            failed.append(description)
            print(f"  Could not delete {description}: {error}")

    for dataset_id in read_json(DATASETS_FILE) if DATASETS_FILE.exists() else []:
        remove(lambda d=dataset_id: control.delete_dataset(datasetId=d), f"dataset {dataset_id}")
    for label, evaluator_id in (read_json(EVALUATOR_IDS_FILE) if EVALUATOR_IDS_FILE.exists() else {}).items():
        remove(lambda e=evaluator_id: control.delete_evaluator(evaluatorId=e), f"evaluator {label}")
    if not args.keep_agent:
        iam, s3 = boto3.client("iam", region_name=config["region"]), boto3.client("s3", region_name=config["region"])
        remove(lambda: control.delete_agent_runtime(agentRuntimeId=config["agent_id"]), f"runtime {config['agent_id']}")
        remove(
            lambda: iam.delete_role_policy(RoleName=config["role_name"], PolicyName=config["policy_name"]),
            "role policy",
        )
        remove(lambda: iam.delete_role(RoleName=config["role_name"]), f"role {config['role_name']}")
        remove(lambda: s3.delete_object(Bucket=config["s3_bucket"], Key=config["s3_key"]), "deployment package")
    if failed:
        raise SystemExit(f"Could not delete {', '.join(failed)}. Fix the cause and run cleanup again.")
    for path in (DATASETS_FILE, EVALUATOR_IDS_FILE, *([] if args.keep_agent else [CONFIG_FILE])):
        path.unlink(missing_ok=True)


COMMANDS = {
    "deploy": deploy,
    "sessions": sessions,
    "generate": generate,
    "workbook": workbook,
    "bundle": bundle,
    "merge": merge,
    "judge": judge,
    "compare": compare,
    "publish": publish,
    "replay": replay,
    "cleanup": cleanup,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("deploy").add_argument("--region")
    commands.add_parser("sessions").add_argument("--span-wait", type=int, default=300)
    generate_parser = commands.add_parser("generate")
    generate_parser.add_argument("--passes", type=int, default=5, help="Passing sessions to sample for review")
    generate_parser.add_argument("--max-failures", type=int, default=100)
    commands.add_parser("workbook").add_argument("--blank", action="store_true", help="Leave the SME columns empty")
    commands.add_parser("bundle")
    commands.add_parser("merge").add_argument("--holdout-fraction", type=float, default=0.4)
    judge_parser = commands.add_parser("judge")
    judge_parser.add_argument("--split", choices=["tuning", "holdout", "all"], default="tuning")
    judge_parser.add_argument("--evaluators", nargs="+", default=["v1", "v2"])
    judge_parser.add_argument("--repeats", type=int, default=2)
    commands.add_parser("compare").add_argument("--split", choices=["tuning", "holdout", "all"], default="tuning")
    commands.add_parser("publish")
    commands.add_parser("replay").add_argument("--evaluator", default="v2")
    commands.add_parser("cleanup").add_argument("--keep-agent", action="store_true")
    for sub in commands.choices.values():
        sub.add_argument("--timeout", type=int, default=1800, help="Seconds to wait for each AWS job")
    args = parser.parse_args()
    COMMANDS[args.command](args)


if __name__ == "__main__":
    main()
