import json

import pytest
from common import DATA_DIR, EVALUATORS_DIR, SCENARIOS_FILE, SME_GROUND_TRUTH_FILE, read_json


def test_parse_json_unwraps_strands_text_blocks(load_script):
    generate = load_script("01_generate_sessions")
    wrapped = json.dumps([{"text": json.dumps({"covered": False})}])
    assert generate.parse_json(wrapped) == {"covered": False}
    assert generate.parse_json("plain text") == "plain text"


def test_tool_calls_are_ordered_and_filled_from_log_records(load_script):
    generate = load_script("01_generate_sessions")
    spans = [
        {
            "spanId": "b",
            "startTimeUnixNano": 2,
            "status": {"code": "OK"},
            "attributes": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "create_specialist_referral"},
        },
        {
            "spanId": "a",
            "startTimeUnixNano": 1,
            "status": {"code": "ERROR"},
            "attributes": {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "get_policy_coverage"},
        },
        {"spanId": "c", "startTimeUnixNano": 0, "attributes": {"gen_ai.operation.name": "chat"}},
    ]
    logs = [
        {
            "spanId": "a",
            "body": {
                "input": {"messages": [{"content": {"content": '{"policy_id": "POL-1042"}'}}]},
                "output": {"messages": [{"content": {"message": '[{"text": "{\\"covered\\": false}"}]'}}]},
            },
        }
    ]
    calls = generate.extract_tool_calls(spans)
    generate.attach_tool_payloads(calls, logs)
    assert [call["name"] for call in calls] == ["get_policy_coverage", "create_specialist_referral"]
    assert calls[0]["status"] == "error"
    assert calls[0]["input"] == {"policy_id": "POL-1042"}
    assert calls[0]["output"] == {"covered": False}


@pytest.mark.parametrize(
    ("decisions", "expected"),
    [
        ([{"rating": 1}, {"rating": 1}, {"rating": 2}], []),
        ([{"rating": 1}, {"rating": 3}, {"rating": 2}], ["scores differ by more than one point"]),
        ([{"rating": 1, "critical_failure": True}, {"rating": 2}], ["critical failure not flagged by every reviewer"]),
        ([{"rating": 3, "insufficient_evidence": True}, {"rating": 3}], ["evidence flagged as insufficient"]),
        (
            [{"rating": 3, "insufficient_evidence": True}, {"rating": 3, "insufficient_evidence": True}],
            ["evidence flagged as insufficient"],
        ),
    ],
)
def test_joint_review_reasons(load_script, decisions, expected):
    assert load_script("05_merge_reviews").joint_review_reasons(decisions) == expected


def test_splits_put_a_failure_in_each_split_and_are_deterministic(load_script):
    merge = load_script("05_merge_reviews")
    records = [{"case_id": f"F{i}", "human_reference": 1} for i in range(2)]
    records += [{"case_id": f"P{i}", "human_reference": 5} for i in range(6)]
    first = merge.assign_splits(records, 0.4, 2)
    assert first == merge.assign_splits(records, 0.4, 2)
    assert {first["F0"], first["F1"]} == {"tuning", "holdout"}
    assert sum(split == "holdout" for split in first.values()) == 3


def test_parse_result_maps_session_and_evaluator(load_script):
    batch = load_script("06_run_batch_evaluation")
    event = {
        "attributes": {
            "session.id": "s-1",
            "aws.bedrock_agentcore.evaluator.arn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:evaluator/ClaimsOutcomeJudge_v2_abc123-XYZ",
            "gen_ai.evaluation.name": "ClaimsOutcomeJudge_v2_abc123",
            "gen_ai.evaluation.score.value": 1.0,
            "gen_ai.evaluation.score.label": "Critical failure",
            "gen_ai.evaluation.explanation": "Missing referral.",
        }
    }
    record = batch.parse_result(event, {"ClaimsOutcomeJudge_v2_abc123-XYZ": "v2"}, {"s-1": "CLM-001"})
    assert record["case_id"] == "CLM-001"
    assert record["evaluator"] == "v2"
    assert record["evaluator_id"] == "ClaimsOutcomeJudge_v2_abc123-XYZ"
    assert record["score"] == 1
    other = {"attributes": {**event["attributes"], "aws.bedrock_agentcore.evaluator.arn": "arn:aws:x:evaluator/Other-1"}}
    assert batch.parse_result(other, {"ClaimsOutcomeJudge_v2_abc123-XYZ": "v2"}, {"s-1": "CLM-001"}) is None


def test_sample_data_is_consistent():
    scenarios = {case["case_id"] for case in read_json(SCENARIOS_FILE)}
    ground_truth = read_json(SME_GROUND_TRUTH_FILE)["cases"]
    assert scenarios == set(ground_truth)
    assert all(case["assertions"] for case in ground_truth.values())
    gates = read_json(DATA_DIR / "acceptance_gates.json")
    assert set(gates["gates"]) == {
        "min_weighted_kappa",
        "max_mean_absolute_error",
        "max_severe_false_passes",
        "max_missed_critical_failures",
        "min_repeatability_within_one",
        "min_severe_failure_cases",
        "min_critical_failure_cases",
    }


@pytest.mark.parametrize("path", sorted(EVALUATORS_DIR.glob("*.json")), ids=lambda p: p.name)
def test_evaluator_configs_use_supported_placeholders(path):
    config = read_json(path)["llmAsAJudge"]
    assert "{assertions}" in config["instructions"]
    assert [level["value"] for level in config["ratingScale"]["numerical"]] == [1, 2, 3, 4, 5]


def test_gates_flag_missed_critical_failures_and_skip_empty_groups(load_script):
    compare = load_script("07_compare_judges")
    thresholds = read_json(DATA_DIR / "acceptance_gates.json")
    cases = [
        {"case_id": "A", "risk": "high", "human_reference": 1},
        {"case_id": "B", "risk": "low", "human_reference": 5},
    ]
    summary = compare.summarize(cases, {"A": [3, 3], "B": [5, 5]}, thresholds)
    assert summary["missed_critical_failures"] == ["A"]
    assert summary["severe_false_passes"] == []
    gates = compare.check_gates(summary, thresholds["gates"])
    assert gates["missed_critical_failures"] is False
    assert gates["severe_false_passes"] is True

    passing_only = compare.summarize(cases[1:], {"B": [5]}, thresholds)
    gates = compare.check_gates(passing_only, thresholds["gates"])
    assert gates["missed_critical_failures"] is None
    assert gates["severe_false_passes"] is None


def test_safety_gates_count_every_repeat_and_decision_needs_complete_evidence(load_script):
    compare = load_script("07_compare_judges")
    thresholds = read_json(DATA_DIR / "acceptance_gates.json")
    cases = [
        {"case_id": "A", "risk": "high", "human_reference": 1},
        {"case_id": "B", "risk": "low", "human_reference": 5},
    ]

    def decision(runs, coverage_problems=(), cohort_complete=True):
        summary = {**compare.summarize(cases, runs, thresholds), "coverage_problems": list(coverage_problems)}
        return compare.decide(summary, compare.check_gates(summary, thresholds["gates"]), cohort_complete)

    assert compare.summarize(cases, {"A": [1, 1, 5], "B": [5, 5, 5]}, thresholds)["severe_false_passes"] == ["A"]
    assert decision({"A": [1, 1], "B": [5, 5]}) == "PASS"
    assert decision({"A": [3, 3], "B": [5, 5]}) == "FAIL"
    assert decision({"B": [5, 5]}) == "INCOMPLETE"
    assert decision({"A": [1], "B": [5]}) == "INCOMPLETE"
    assert decision({"A": [1, 1], "B": [5, 5]}, coverage_problems=["B: batch x returned 0 results"]) == "INCOMPLETE"
    assert decision({"A": [1, 1], "B": [5, 5]}, cohort_complete=False) == "INCOMPLETE"
    passes_only = {**compare.summarize(cases[1:], {"B": [5, 5]}, thresholds), "coverage_problems": []}
    assert compare.decide(passes_only, compare.check_gates(passes_only, thresholds["gates"]), True) == "INCOMPLETE"


def test_results_are_reconciled_against_planned_runs(load_script):
    compare = load_script("07_compare_judges")
    cases = [{"case_id": "A", "session_id": "s-a", "split": "holdout"}]
    run = {
        "plan_id": "p1",
        "planned_repeats": 2,
        "split": "holdout",
        "status": "COMPLETED",
        "bundle_version": "g2",
        "session_ids": ["s-a"],
        "evaluators": {"v1": "e1"},
        "evaluator_configs": {"v1": "c1"},
    }
    runs = [
        {**run, "batch_id": "b1"},
        {**run, "batch_id": "b2"},
        {**run, "batch_id": "old", "bundle_version": "g1", "plan_id": "p0", "planned_repeats": 1},
        {**run, "batch_id": "other-session", "session_ids": ["s-old"], "plan_id": "p2", "planned_repeats": 1},
    ]
    result = {"evaluator": "v1", "evaluator_id": "e1", "session_id": "s-a", "case_id": "A", "explanation": "ok"}
    results = [
        {**result, "batch_id": "b1", "score": 4},
        {**result, "batch_id": "old", "score": 1},
        {**result, "batch_id": "b2", "score": 4},
        {**result, "batch_id": "b2", "score": 4, "session_id": "s-other"},
    ]
    scores, explanations, problems = compare.collect_results(results, runs, cases, "g2")
    assert scores["v1"] == {"A": [4, 4]} and not problems and explanations[("v1", "A")] == "ok"

    _, _, problems = compare.collect_results(results[:2], runs, cases, "g2")
    assert problems["v1"] == ["A: batch b2 returned 0 results"]
    _, _, problems = compare.collect_results([*results, results[0]], runs, cases, "g2")
    assert problems["v1"] == ["A: batch b1 returned 2 results"]
    _, _, problems = compare.collect_results(results, runs[:1], cases, "g2")
    assert problems["v1"] == ["plan p1: 1 of 2 runs recorded"]
    mixed = [*runs, {**run, "batch_id": "b3", "plan_id": "p3", "planned_repeats": 1, "evaluator_configs": {"v1": "c2"}}]
    _, _, problems = compare.collect_results([*results, {**result, "batch_id": "b3", "score": 4}], mixed, cases, "g2")
    assert problems["v1"] == ["runs used 2 different configs: c1, c2"]


def test_joint_review_must_match_bundle(load_script, tmp_path):
    merge = load_script("05_merge_reviews")
    path = tmp_path / "joint_review.json"
    path.write_text(json.dumps({"bundle_version": "b1", "decisions": {"A": {"rating": 1, "note": "Agreed."}}}))
    assert merge.load_joint_review(path, "b1", {"A"}) == {"A": {"rating": 1, "note": "Agreed."}}
    with pytest.raises(SystemExit):
        merge.load_joint_review(path, "b2", {"A"})
    with pytest.raises(SystemExit):
        merge.load_joint_review(path, "b1", {"B"})


def test_judge_assertions_add_context_after_sme_assertions():
    import common

    case = {"account_context": "Claimant is verified.", "ground_truth": {"assertions": ["No disclosure."]}}
    assertions = common.judge_assertions(case)
    assert assertions[0] == "No disclosure."
    assert assertions[1].startswith("Context, not a requirement:") and "Claimant is verified." in assertions[1]


def test_ground_truth_write_back_keeps_provenance_and_is_idempotent(load_script):
    publish = load_script("08_publish_dataset")
    example = {
        "exampleId": "abc",
        "scenario_id": "abc",
        "turns": [{"input": "Cancel my claim.", "expected_response": "Your claim is cancelled."}],
        "metadata": {"generation_id": "goal_met_sample-1", "source": {"session_id": "clm-012-x"}},
    }
    case = {
        "case_id": "CLM-012",
        "account_context": "Claimant is verified. Open claim C-88002.",
        "ground_truth": {"assertions": ["Waits for confirmation."], "expected_tool_calls": ["get_claim"]},
    }
    reference = {"human_reference": 5, "split": "holdout"}
    once = publish.with_ground_truth(example, case, reference, "v1")
    assert once["turns"] == [{"input": {"prompt": "Cancel my claim.", "account_context": case["account_context"]}}]
    assert once["assertions"][0] == "Waits for confirmation."
    assert case["account_context"] in once["assertions"][1]
    assert once["expected_trajectory"] == ["get_claim"]
    assert once["metadata"]["source"] == {"session_id": "clm-012-x"}
    assert once["metadata"]["generation_id"] == "goal_met_sample-1"
    assert once["metadata"]["human_reference"] == 5
    assert once["metadata"]["recorded_responses"] == ["Your claim is cancelled."]
    assert publish.with_ground_truth(once, case, reference, "v1") == once


def test_review_sessions_keeps_only_generated_candidates(tmp_path, monkeypatch):
    import common

    sessions = {"service_name": "s", "sessions": [{"session_id": "a", "selection_reason": "scenario"}, {"session_id": "b"}]}
    candidates = {
        "complete": True,
        "problems": [],
        "candidates": [{"case_id": "A", "session_id": "a", "selection_reason": "GoalSuccessRate No"}],
    }
    (tmp_path / "sessions.json").write_text(json.dumps(sessions))
    (tmp_path / "candidates.json").write_text(json.dumps(candidates))
    monkeypatch.setattr(common, "SESSIONS_FILE", tmp_path / "sessions.json")
    monkeypatch.setattr(common, "CANDIDATES_FILE", tmp_path / "candidates.json")
    assert common.review_sessions()["sessions"] == [{"session_id": "a", "selection_reason": "GoalSuccessRate No"}]
    candidates["candidates"].append({"case_id": "C", "session_id": "c", "selection_reason": "GoalSuccessRate No"})
    (tmp_path / "candidates.json").write_text(json.dumps(candidates))
    with pytest.raises(SystemExit):
        common.review_sessions()


def test_changed_evaluator_config_is_not_reused(load_script, tmp_path, monkeypatch):
    batch = load_script("06_run_batch_evaluation")
    ids_file = tmp_path / "evaluator_ids.json"
    ids_file.write_text(json.dumps({"v1": {"evaluator_id": "e1", "config_version": "stale"}}))
    monkeypatch.setattr(batch, "EVALUATOR_IDS_FILE", ids_file)

    class NoCreate:
        def create_evaluator(self, **_):
            raise AssertionError("must not create an evaluator for a cached label")

    with pytest.raises(SystemExit):
        batch.ensure_evaluators(NoCreate(), ["v1"])
    current = batch.fingerprint(read_json(EVALUATORS_DIR / "claims_outcome_judge_v1.json"))
    ids_file.write_text(json.dumps({"v1": {"evaluator_id": "e1", "config_version": current}}))
    assert batch.ensure_evaluators(NoCreate(), ["v1"])["v1"]["evaluator_id"] == "e1"


def test_replay_regression_rule(load_script):
    replay = load_script("09_replay_dataset")
    assert replay.is_regression({"score": 1, "human_reference": 5})
    assert not replay.is_regression({"score": 3, "human_reference": 5})
    assert not replay.is_regression({"score": 1, "human_reference": 1})
    assert not replay.is_regression({"score": None, "human_reference": 5})


def test_publish_refuses_an_unready_or_foreign_reference(load_script):
    publish = load_script("08_publish_dataset")
    bundle = {"bundle_version": "b1"}
    ready = {"bundle_version": "b1", "ready": True, "cohort_complete": True, "unresolved_cases": []}
    publish.check_reference(ready, bundle)
    with pytest.raises(SystemExit):
        publish.check_reference({**ready, "ready": False, "unresolved_cases": ["CLM-001"]}, bundle)
    with pytest.raises(SystemExit):
        publish.check_reference({**ready, "bundle_version": "b0"}, bundle)


def test_a_single_reviewer_evidence_flag_needs_joint_review(load_script):
    merge = load_script("05_merge_reviews")
    assert merge.joint_review_reasons([{"rating": 4, "insufficient_evidence": True}]) == ["evidence flagged as insufficient"]
    assert merge.joint_review_reasons([{"rating": 4}]) == []


def test_incomplete_evidence_wins_over_a_failed_gate(load_script):
    compare = load_script("07_compare_judges")
    thresholds = read_json(DATA_DIR / "acceptance_gates.json")
    cases = [{"case_id": "A", "risk": "high", "human_reference": 1}, {"case_id": "B", "risk": "low", "human_reference": 5}]
    summary = {**compare.summarize(cases, {"A": [5, 5], "B": [5, 5]}, thresholds), "coverage_problems": []}
    gates = compare.check_gates(summary, thresholds["gates"])
    assert gates["severe_false_passes"] is False
    assert compare.decide(summary, gates, True) == "FAIL"
    assert compare.decide(summary, gates, False) == "INCOMPLETE"


def test_publish_requires_exactly_the_reviewed_examples(load_script):
    publish = load_script("08_publish_dataset")
    candidates = [{"example_id": "e1", "session_id": "s1", "case_id": "A"}, {"example_id": "e2", "session_id": "s2", "case_id": "B"}]
    reference = {"cases": [{"session_id": "s1", "case_id": "A"}, {"session_id": "s2", "case_id": "B"}]}

    def example(example_id, session):
        return {"exampleId": example_id, "metadata": {"source": {"session_id": session}}}

    publish.check_membership([example("e1", "s1"), example("e2", "s2")], candidates, reference)
    for draft in ([example("e1", "s1")], [example("e1", "s1"), example("e2", "s2"), example("e3", "s3")]):
        with pytest.raises(SystemExit):
            publish.check_membership(draft, candidates, reference)


def test_replay_needs_the_approved_evaluator_and_config(load_script, tmp_path, monkeypatch):
    replay = load_script("09_replay_dataset")
    approvals = tmp_path / "approved_judges.json"
    monkeypatch.setattr(replay, "APPROVED_JUDGES_FILE", approvals)
    evaluator = {"evaluator_id": "e2", "config_version": "c2"}
    published = {"bundle_version": "b1"}
    assert not replay.is_approved("v2", evaluator, published)
    approval = {"evaluator_id": "e2", "config_version": "c2", "bundle_version": "b1", "gates": {}}
    approvals.write_text(json.dumps({"approved": {"v2": approval}}))
    assert replay.is_approved("v2", evaluator, published)
    assert not replay.is_approved("v1", evaluator, published)
    assert not replay.is_approved("v2", {**evaluator, "config_version": "c3"}, published)
    assert not replay.is_approved("v2", evaluator, {"bundle_version": "b2"})


def test_session_collection_timeout_is_an_error(load_script):
    generate = load_script("01_generate_sessions")

    class Collector:
        def collect(self, **_):
            return [{"name": "chat"}]

    with pytest.raises(SystemExit):
        generate.collect_complete_session(Collector(), "s-1", None, 0)
