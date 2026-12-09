"""Phase 6: replay the published dataset against the agent and score it with the selected judge.

Loads the pinned dataset version, sends each example's request to the agent runtime as a new
session, and scores those sessions in one batch evaluation that carries each example's
assertions and expected tool calls as ground truth. Run it after every prompt, model, or tool
change. A score of 2 or lower on a case the SMEs rated 4 or higher is a regression to inspect.
The script exits nonzero unless every published example was invoked and scored exactly once, and
also when it finds a regression, unless --report-only is passed. The judge must have passed
held-out calibration for the review bundle the dataset was published from (output/approved_judges.json);
--uncalibrated allows an exploratory replay and labels its decision UNCALIBRATED.

Usage:
    python 09_replay_dataset.py [--evaluator v2]

Output:
    output/replay_results.json
"""

import argparse
import json
import uuid
from datetime import datetime, timezone

import boto3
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
from common import (
    APPROVED_JUDGES_FILE,
    EVALUATOR_IDS_FILE,
    PUBLISHED_DATASET_FILE,
    REPLAY_RESULTS_FILE,
    decode_agent_response,
    load_agent_config,
    read_json,
    write_json,
)


def is_approved(label: str, evaluator: dict, published: dict) -> bool:
    """True when this exact evaluator and config passed held-out for the bundle the dataset came from."""
    if not APPROVED_JUDGES_FILE.exists():
        return False
    approval = read_json(APPROVED_JUDGES_FILE)["approved"].get(label)
    return bool(approval) and approval == {
        **approval,
        "evaluator_id": evaluator["evaluator_id"],
        "config_version": evaluator["config_version"],
        "bundle_version": published["bundle_version"],
    }


def is_regression(record: dict) -> bool:
    """A case the SMEs rated 4 or higher that the judge now scores 2 or lower."""
    return record["score"] is not None and record["score"] <= 2 and record["human_reference"] >= 4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--evaluator", default="v2", help="Candidate label in output/evaluator_ids.json")
    parser.add_argument("--timeout", type=int, default=1800, help="Seconds to wait for the batch evaluation")
    parser.add_argument("--report-only", action="store_true", help="Record regressions without failing the command")
    parser.add_argument(
        "--uncalibrated", action="store_true", help="Replay with a judge that has not passed held-out calibration"
    )
    args = parser.parse_args()

    config = load_agent_config()
    published = read_json(PUBLISHED_DATASET_FILE)
    evaluator = read_json(EVALUATOR_IDS_FILE)[args.evaluator]
    evaluator_id = evaluator["evaluator_id"]
    calibrated = is_approved(args.evaluator, evaluator, published)
    if not calibrated and not args.uncalibrated:
        raise SystemExit(
            f"Judge {args.evaluator} has not passed held-out calibration for this dataset's review bundle. "
            "Run 07_compare_judges.py --split holdout, or pass --uncalibrated for an exploratory replay."
        )
    runtime = boto3.client("bedrock-agentcore", region_name=config["region"])

    def invoke(request: AgentInvokerInput) -> AgentInvokerOutput:
        response = runtime.invoke_agent_runtime(
            agentRuntimeArn=config["agent_arn"],
            qualifier="DEFAULT",
            runtimeSessionId=request.session_id,
            payload=json.dumps(request.payload).encode("utf-8"),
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
                service_names=[config["otel_service_name"]],
                log_group_names=["aws/spans", config["cw_log_group"]],
            ),
            polling_timeout_seconds=args.timeout,
        ),
        dataset=dataset,
        agent_invoker=invoke,
    )
    print(f"  Batch {result.batch_evaluation_id}: {result.status}")

    example_by_scenario = {example["scenario_id"]: example for example in published["examples"]}
    records = []
    for event in runner.fetch_evaluation_events(result):
        attributes = event.get("attributes") or {}
        session_id = attributes.get("session.id", "")
        example = next((e for sid, e in example_by_scenario.items() if session_id.startswith(f"{sid}-")), None)
        if example is None:
            continue
        score = attributes.get("gen_ai.evaluation.score.value")
        records.append(
            {
                "case_id": example["metadata"]["case_id"],
                "session_id": session_id,
                "source_session_id": example["metadata"]["source"]["session_id"],
                "human_reference": example["metadata"]["human_reference"],
                "score": int(score) if score is not None else None,
                "label": attributes.get("gen_ai.evaluation.score.label"),
                "explanation": attributes.get("gen_ai.evaluation.explanation"),
                "error": attributes.get("error.message"),
            }
        )
    expected = {example["metadata"]["case_id"] for example in published["examples"]}
    scored = [record["case_id"] for record in records if record["score"] is not None]
    problems = {
        "batch_status": [] if result.status == "COMPLETED" else [result.status],
        "invocation_failures": [failure.scenario_id for failure in result.agent_invocation_failures],
        "evaluation_errors": sorted(record["case_id"] for record in records if record["error"]),
        "missing_results": sorted(expected - set(scored)),
        "duplicate_results": sorted({case_id for case_id in scored if scored.count(case_id) > 1}),
    }
    regressions = sorted(record["case_id"] for record in records if is_regression(record))
    decision = "INCOMPLETE" if any(problems.values()) else "REGRESSION" if regressions else "PASS"
    if not calibrated:
        decision = f"UNCALIBRATED_{decision}"
    write_json(
        REPLAY_RESULTS_FILE,
        {
            "batch_evaluation_id": result.batch_evaluation_id,
            "status": result.status,
            "dataset_id": published["dataset_id"],
            "dataset_version": published["dataset_version"],
            "evaluator": {args.evaluator: evaluator_id},
            "calibrated": calibrated,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "invocation_failures": [failure.model_dump() for failure in result.agent_invocation_failures],
            "error_details": result.error_details,
            "problems": problems,
            "regressions": regressions,
            "decision": decision,
            "results": sorted(records, key=lambda r: r["case_id"]),
        },
    )
    for record in sorted(records, key=lambda r: r["case_id"]):
        flag = "  REGRESSION" if is_regression(record) else ""
        print(f"    {record['case_id']}: replay {record['score']} (SME reference for the source session {record['human_reference']}){flag}")
    print(f"  Decision: {decision}")
    if any(problems.values()):
        found = {name: value for name, value in problems.items() if value}
        raise SystemExit(f"Replay is incomplete: {found}")
    if regressions and not args.report_only:
        raise SystemExit(f"Regressions: {', '.join(regressions)}")


if __name__ == "__main__":
    main()
