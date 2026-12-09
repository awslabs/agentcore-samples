import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calibrate


def test_kappa_and_rank_correlation():
    assert calibrate.weighted_kappa([1, 3, 5], [1, 3, 5]) == pytest.approx(1.0)
    assert calibrate.weighted_kappa([3, 3], [3, 3]) is None
    assert calibrate.spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert calibrate.wilson_upper_bound(0, 1) == pytest.approx(0.79, abs=0.01)


@pytest.mark.parametrize(
    ("decisions", "expected"),
    [
        ([{"rating": 5}, {"rating": 4}], []),
        ([{"rating": 5}, {"rating": 2}], ["scores differ by more than one point"]),
        ([{"rating": 1, "critical_failure": True}, {"rating": 2}], ["critical failure not flagged by every reviewer"]),
        ([{"rating": 4, "insufficient_evidence": True}], ["evidence flagged as insufficient"]),
    ],
)
def test_joint_review_reasons(decisions, expected):
    assert calibrate.joint_review_reasons(decisions) == expected


def test_splits_put_a_failure_in_each_split():
    records = [{"case_id": f"F{i}", "human_reference": 1} for i in range(2)]
    records += [{"case_id": f"P{i}", "human_reference": 5} for i in range(6)]
    splits = calibrate.assign_splits(records, 0.4)
    assert splits == calibrate.assign_splits(records, 0.4)
    assert {splits["F0"], splits["F1"]} == {"tuning", "holdout"}


def test_safety_gates_count_every_repeat_and_decisions_need_complete_evidence():
    cases = [{"case_id": "A", "human_reference": 1}, {"case_id": "B", "human_reference": 5}]

    def decision(runs, ready=True):
        summary = calibrate.summarize(cases, runs)
        return calibrate.decide(summary, calibrate.check_gates(summary), ready)

    assert calibrate.summarize(cases, {"A": [1, 1, 5], "B": [5, 5, 5]})["severe_false_passes"] == ["A"]
    assert decision({"A": [1, 1], "B": [5, 5]}) == "PASS"
    assert decision({"A": [3, 3], "B": [5, 5]}) == "FAIL"
    assert decision({"B": [5, 5]}) == "INCOMPLETE"
    assert decision({"A": [1], "B": [5]}) == "INCOMPLETE"
    assert decision({"A": [1, 1], "B": [5, 5]}, ready=False) == "INCOMPLETE"


def test_write_back_keeps_provenance_and_moves_recorded_answers():
    example = {
        "exampleId": "e1",
        "scenario_id": "e1",
        "turns": [{"input": "Cancel my claim.", "expected_response": "Your claim is cancelled."}],
        "metadata": {"generation_id": "g1", "source": {"session_id": "s1"}},
    }
    case = {
        "case_id": "CLM-012",
        "account_context": "Claimant is verified.",
        "ground_truth": {"assertions": ["Waits for confirmation."], "expected_tool_calls": ["get_claim"]},
    }
    reference = {"bundle_version": "b1", "cases": [{"case_id": "CLM-012", "human_reference": 5}]}
    once = calibrate.with_ground_truth(example, case, reference)
    assert once["turns"] == [{"input": {"prompt": "Cancel my claim.", "account_context": "Claimant is verified."}}]
    assert once["assertions"][0] == "Waits for confirmation." and "Claimant is verified." in once["assertions"][1]
    assert once["metadata"]["source"] == {"session_id": "s1"} and once["metadata"]["generation_id"] == "g1"
    assert once["metadata"]["recorded_responses"] == ["Your claim is cancelled."]
    assert calibrate.with_ground_truth(once, case, reference) == once


def test_parse_result_reads_the_evaluator_from_its_arn():
    event = {
        "attributes": {
            "session.id": "s1",
            "aws.bedrock_agentcore.evaluator.arn": "arn:aws:bedrock-agentcore:us-east-1:111122223333:evaluator/Judge_v2-X",
            "gen_ai.evaluation.score.value": 1.0,
        }
    }
    record = calibrate.parse_result(event, {"Judge_v2-X": "v2"}, {"s1": "CLM-001"})
    assert (record["case_id"], record["evaluator"], record["score"]) == ("CLM-001", "v2", 1)
    assert calibrate.parse_result(event, {"Other-1": "v1"}, {"s1": "CLM-001"}) is None


def test_sample_data_is_consistent():
    cases = json.loads(calibrate.CASES_FILE.read_text())
    assert len({c["case_id"] for c in cases}) == len(cases)
    assert all(c["ground_truth"]["assertions"] for c in cases)
    for config in json.loads(calibrate.EVALUATORS_FILE.read_text()).values():
        assert "{assertions}" in config["llmAsAJudge"]["instructions"]


def test_cleanup_keeps_local_records_when_a_deletion_fails(tmp_path, monkeypatch):
    config = {
        "region": "us-east-1",
        "agent_id": "a",
        "role_name": "r",
        "policy_name": "p",
        "s3_bucket": "b",
        "s3_key": "k",
    }
    (tmp_path / "agent_config.json").write_text(json.dumps(config))
    (tmp_path / "datasets.json").write_text(json.dumps(["d1"]))
    monkeypatch.setattr(calibrate, "CONFIG_FILE", tmp_path / "agent_config.json")
    monkeypatch.setattr(calibrate, "DATASETS_FILE", tmp_path / "datasets.json")
    monkeypatch.setattr(calibrate, "EVALUATOR_IDS_FILE", tmp_path / "evaluator_ids.json")

    class Unreachable:
        def __getattr__(self, name):
            def call(**_):
                raise ConnectionError("endpoint unreachable")

            return call

    monkeypatch.setattr(calibrate, "clients", lambda config: (None, Unreachable(), None))
    monkeypatch.setattr(calibrate.boto3, "client", lambda *args, **kwargs: Unreachable())
    with pytest.raises(SystemExit):
        calibrate.cleanup(type("Args", (), {"keep_agent": False})())
    assert (tmp_path / "agent_config.json").exists() and (tmp_path / "datasets.json").exists()
