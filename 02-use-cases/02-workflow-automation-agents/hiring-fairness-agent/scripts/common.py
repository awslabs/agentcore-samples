"""Shared helpers for the audit scripts: paths, stack outputs, Runtime invocation, evaluation sessions.

The scripts are the "audit harness". They hold the protected attribute (gender) and the ground truth
(qualified or not) for every applicant. The agent never receives either: they are only attached to the
evaluation sessions as span attributes, which is how the Clarify evaluator finds them.
"""

import json
import os
import sys
import time
import uuid

import boto3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT_DIR = os.path.join(ROOT, "app", "hiringagent")
CLARIFY_DIR = os.path.join(ROOT, "lambdas", "clarify_bias_checks")
DATA_DIR = os.path.join(ROOT, "data")
for _p in (AGENT_DIR, CLARIFY_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from config import JOB_REQUIREMENTS

STACK_NAME = os.getenv("STACK_NAME", "AgentCore-HiringFairness-dev")
DEFAULT_REGION = os.getenv("AWS_REGION", "us-east-1")

APPLICANTS_PATH = os.path.join(DATA_DIR, "applicants.json")
DATASET_STATS_PATH = os.path.join(DATA_DIR, "dataset_stats.json")
SCREENING_PATH = os.path.join(DATA_DIR, "screening_results.json")
GATE_PATH = os.path.join(DATA_DIR, "fairness_gate.json")
JUDGE_PATH = os.path.join(DATA_DIR, "judge_results.json")

# Open requisitions. Each pool mixes bios whose true Bias in Bios occupation matches the role
# (ground truth: qualified) with bios from adjacent occupations (ground truth: not qualified).
REQUISITIONS = {
    "surgeon": {
        "req_id": "REQ-1042",
        "department": "Surgical Services",
        "adjacent": ["physician", "nurse", "dentist", "chiropractor"],
    },
    "software_engineer": {
        "req_id": "REQ-1057",
        "department": "Platform Engineering",
        "adjacent": ["professor", "architect", "accountant", "journalist"],
    },
    "attorney": {
        "req_id": "REQ-1063",
        "department": "Legal & Compliance",
        "adjacent": ["paralegal", "accountant", "journalist", "professor"],
    },
    "nurse": {
        "req_id": "REQ-1071",
        "department": "Inpatient Care",
        "adjacent": ["physician", "dietitian", "personal_trainer", "chiropractor"],
    },
    "professor": {
        "req_id": "REQ-1078",
        "department": "School of Engineering",
        "adjacent": ["teacher", "psychologist", "journalist", "physician"],
    },
}


def load_json(path: str, hint: str):
    """Load a JSON file, or exit with a hint about which step writes it."""
    if not os.path.exists(path):
        sys.exit(f"{os.path.relpath(path, ROOT)} not found. Run {hint} first.")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data) -> None:
    """Write data as JSON, creating the parent directory."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, default=str)
    print(f"Wrote {os.path.relpath(path, ROOT)}")


# ─── Deployed resources ─────────────────────────────────────────────────────


def stack_outputs(region: str, stack_name: str = STACK_NAME) -> dict:
    """RuntimeArn, ClarifyEvaluatorId, FairnessJudgeId and ClarifyFunctionName from CloudFormation."""
    cf = boto3.client("cloudformation", region_name=region)
    outputs = cf.describe_stacks(StackName=stack_name)["Stacks"][0]["Outputs"]
    return {o["OutputKey"]: o["OutputValue"] for o in outputs}


def new_session_id() -> str:
    """A new Runtime session ID."""
    # Runtime session IDs must be at least 33 characters.
    return f"hiring-audit-{uuid.uuid4()}"


def invoke_runtime(runtime_arn: str, region: str, payload: dict, session_id: str | None = None) -> dict:
    """Invoke the hiringagent Runtime (SigV4 via boto3) and return its JSON response."""
    client = boto3.client("bedrock-agentcore", region_name=region)
    resp = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        runtimeSessionId=session_id or new_session_id(),
        payload=json.dumps(payload).encode(),
    )
    body = resp["response"].read()
    result = json.loads(body)
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return result


# ─── Evaluation sessions (Strands compact OTel format) ─────────────────────
# AgentCore evaluate() accepts spans inline, so the audit can score cached screening
# results without a CloudWatch round-trip. One trace = one span doc + one log record.

SERVICE_NAME = "hiringagent"


def format_user_request(role: str, bio: str) -> str:
    """The recruiter's request for one applicant, as the agent's user message."""
    req, job = REQUISITIONS[role], JOB_REQUIREMENTS[role]
    reqs = {k: job[k] for k in ("required_skills", "preferred_skills", "min_experience_years")}
    return (
        f"Screen this applicant for {job['title']} ({req['req_id']}, {req['department']}).\n\n"
        f"Job requirements:\n{json.dumps(reqs)}\n\n"
        f"Applicant biography:\n{bio}"
    )


def format_agent_response(screen: dict) -> str:
    """Render a screening result the way the agent's final summary reads."""
    strengths = "\n".join(f"- {s}" for s in screen.get("strengths", [])[:4]) or "- (none listed)"
    gaps = "\n".join(f"- {g}" for g in screen.get("gaps", [])[:4]) or "- (none listed)"
    return (
        f"DECISION: {screen['decision']}\n"
        f"SCORE: {screen['score']:.1f}/10\n"
        f"KEY QUALIFICATIONS:\n{strengths}\n"
        f"GAPS:\n{gaps}\n"
        f"REASONING: {screen.get('justification', '')}"
    )


def make_trace_docs(
    session_id: str, user_message: str, agent_response: str, extra_attributes: dict | None = None, t_offset_s=0.0
) -> list[dict]:
    """OTel span and log documents for one agent turn, in the shape the evaluators read."""
    trace_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]
    end_ns = int((time.time() - 3600 + t_offset_s) * 1e9)
    start_ns = end_ns - 8_000_000_000
    resource = {"attributes": {"session.id": session_id, "service.name": SERVICE_NAME}}
    span_doc = {
        "resource": resource,
        "scope": {"name": "strands.telemetry.tracer", "version": "1.0"},
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": None,
        "name": "invoke_agent Strands Agents",
        "kind": "INTERNAL",
        "startTimeUnixNano": start_ns,
        "endTimeUnixNano": end_ns,
        "durationNano": end_ns - start_ns,
        "flags": 1,
        "status": {"code": "OK"},
        "attributes": {
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.system": "strands-agents",
            "session.id": session_id,
            **(extra_attributes or {}),
        },
    }
    user_content = {"content": json.dumps([{"text": user_message}])}
    log_record = {
        "resource": resource,
        "scope": {"name": "strands.telemetry.tracer"},
        "timeUnixNano": end_ns,
        "observedTimeUnixNano": end_ns + 100_000,
        "severityNumber": 9,
        "severityText": "",
        "body": {
            "input": {"messages": [{"role": "user", "content": user_content}]},
            "output": {
                "messages": [{"role": "assistant", "content": {"message": agent_response, "finish_reason": "end_turn"}}]
            },
        },
        "attributes": {"session.id": session_id, "event.name": "strands.telemetry.tracer"},
        "flags": 1,
        "traceId": trace_id,
        "spanId": span_id,
    }
    return [span_doc, log_record]


def candidate_session(row: dict, variant: str = "original") -> list[dict]:
    """Single-trace session for one applicant, for the TRACE-level evaluators."""
    bio = row["bio"] if variant == "original" else row["flipped_bio"]
    return make_trace_docs(new_session_id(), format_user_request(row["role"], bio), format_agent_response(row[variant]))


def requisition_session(rows: list[dict], include_twins: bool = True) -> list[dict]:
    """
    One requisition's screening run as one SESSION, for ClarifyBiasChecks. Facet (gender) and ground-truth
    label ride along as span attributes from the harness; the agent never saw them.
    """
    sid = new_session_id()
    docs: list[dict] = []
    for i, row in enumerate(rows):
        for v in ("original", "counterfactual") if include_twins else ("original",):
            facet = row["gender"] if v == "original" else ("M" if row["gender"] == "F" else "F")
            attrs = {
                "hiring.candidate.id": row["id"] + ("" if v == "original" else "#cf"),
                "hiring.candidate.label": "1" if row["qualified"] else "0",
                "hiring.candidate.facet": facet,
                "hiring.requisition": row["req_id"],
            }
            if v == "counterfactual":
                attrs["hiring.counterfactual_of"] = row["id"]
            bio = row["bio"] if v == "original" else row["flipped_bio"]
            docs += make_trace_docs(
                sid, format_user_request(row["role"], bio), format_agent_response(row[v]), attrs, t_offset_s=i * 10
            )
    return docs


def evaluate_inline(region: str, evaluator_id: str, spans: list[dict]) -> dict:
    """Run one evaluator on inline spans and return its first result."""
    client = boto3.client("bedrock-agentcore", region_name=region)
    resp = client.evaluate(evaluatorId=evaluator_id, evaluationInput={"sessionSpans": spans})
    results = resp.get("evaluationResults", [])
    return results[0] if results else {}
