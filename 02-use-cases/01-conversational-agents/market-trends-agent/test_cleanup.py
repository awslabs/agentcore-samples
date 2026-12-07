"""Exercise cleanup against exact AWS requests using local botocore stubs."""

from contextlib import ExitStack
from datetime import datetime
from unittest.mock import Mock

import boto3
import cleanup
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

REGION = "us-west-2"
ACCOUNT = "123456789012"
RUNTIME_ID = "custom_market_agent-0123456789"
ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{RUNTIME_ID}"
ROLE = {"RoleName": "CustomMarketRole"}
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/sample/{ROLE['RoleName']}"
NOW = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
RUNTIME = {
    "agentRuntimeArn": ARN,
    "agentRuntimeId": RUNTIME_ID,
    "agentRuntimeName": "custom_market_agent",
    "agentRuntimeVersion": "1",
    "roleArn": ROLE_ARN,
    "createdAt": NOW,
    "lastUpdatedAt": NOW,
    "status": "READY",
    "networkConfiguration": {"networkMode": "PUBLIC"},
    "lifecycleConfiguration": {},
    "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": "example/image:v1"}},
}
RUNTIME_REQUEST = {"agentRuntimeId": RUNTIME_ID}
OBJECT = {
    "Bucket": f"agentcore-market-trends-{ACCOUNT}-{REGION}",
    "Key": "custom_market_agent/market_trends_agent.zip",
    "ExpectedBucketOwner": ACCOUNT,
}


@pytest.fixture
def aws(tmp_path, monkeypatch):
    (tmp_path / ".agent_arn").write_text(ARN)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    credentials = boto3.Session(region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")
    session = Mock(region_name=REGION)
    clients = {}
    stubs = {}
    with ExitStack() as stack:
        for service in ("sts", "bedrock-agentcore-control", "s3", "iam"):
            clients[service] = credentials.client(service)
            stubs[service] = stack.enter_context(Stubber(clients[service]))
        session.client.side_effect = clients.__getitem__
        yield session, stubs
        for stub in stubs.values():
            stub.assert_no_pending_responses()


def record_runtime(stubs, runtime=RUNTIME):
    stubs["sts"].add_response("get_caller_identity", {"Account": ACCOUNT}, {})
    stubs["bedrock-agentcore-control"].add_response("get_agent_runtime", runtime, RUNTIME_REQUEST)


def expect_runtime_deletion(stubs, runtime=RUNTIME):
    control = stubs["bedrock-agentcore-control"]
    control.add_response("get_agent_runtime", runtime, RUNTIME_REQUEST)
    control.add_response("delete_agent_runtime", {"status": "DELETING"}, RUNTIME_REQUEST)
    control.add_client_error("get_agent_runtime", "ResourceNotFoundException", expected_params=RUNTIME_REQUEST)


def expect_role(iam, role_id="AROATESTROLE00000001"):
    iam.add_response(
        "get_role", {"Role": {**ROLE, "RoleId": role_id, "Arn": ROLE_ARN, "CreateDate": NOW, "Path": "/sample/"}}, ROLE
    )


def test_default_deletes_only_recorded_runtime_and_exact_zip(aws, tmp_path):
    session, stubs = aws
    runtime = {
        **RUNTIME,
        "agentRuntimeArtifact": {
            "codeConfiguration": {
                "runtime": "PYTHON_3_13",
                "entryPoint": ["market_trends_agent.py"],
                "code": {"s3": {"bucket": OBJECT["Bucket"], "prefix": OBJECT["Key"]}},
            }
        },
    }
    record_runtime(stubs, runtime)
    stubs["s3"].add_response("head_object", {"ETag": '"original"'}, OBJECT)
    expect_runtime_deletion(stubs, runtime)
    stubs["s3"].add_response("delete_object", {}, {**OBJECT, "IfMatch": '"original"'})
    (tmp_path / "Dockerfile").write_text("keep")
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=False)
    assert [path.name for path in tmp_path.iterdir()] == ["Dockerfile"]
    assert "iam" not in [call.args[0] for call in session.client.call_args_list]


def test_only_recorded_role_and_sample_policy_can_be_deleted(aws, tmp_path):
    session, stubs = aws
    record_runtime(stubs)
    iam = stubs["iam"]
    expect_role(iam)
    expect_runtime_deletion(stubs)
    expect_role(iam)
    iam.add_response("list_role_policies", {"IsTruncated": False, "PolicyNames": [cleanup.POLICY_NAME]}, ROLE)
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, ROLE)
    iam.add_response("list_instance_profiles_for_role", {"InstanceProfiles": []}, ROLE)
    iam.add_response("delete_role_policy", {}, {**ROLE, "PolicyName": cleanup.POLICY_NAME})
    iam.add_response("delete_role", {}, ROLE)
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)


@pytest.mark.parametrize("dry_run", [False, True])
def test_preview_or_cancel_keeps_state_and_makes_no_changes(aws, tmp_path, monkeypatch, dry_run):
    session, stubs = aws
    record_runtime(stubs)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    cleanup.cleanup(session, tmp_path, dry_run=dry_run, remove_role=False)
    assert [p.name for p in tmp_path.iterdir()] == [".agent_arn"]


def test_retry_preserves_replacement_role(aws, tmp_path):
    session, stubs = aws
    record_runtime(stubs)
    expect_role(stubs["iam"])
    expect_runtime_deletion(stubs)
    stubs["iam"].add_client_error("get_role", "Throttling", expected_params=ROLE)
    with pytest.raises(ClientError, match="Throttling"):
        cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    assert (tmp_path / ".market-trends-cleanup.json").is_file()
    stubs["sts"].add_response("get_caller_identity", {"Account": ACCOUNT}, {})
    stubs["bedrock-agentcore-control"].add_client_error(
        "get_agent_runtime", "ResourceNotFoundException", expected_params=RUNTIME_REQUEST
    )
    expect_role(stubs["iam"], "AROAREPLACEMENT00001")
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    assert list(tmp_path.iterdir()) == []


def test_shared_role_keeps_all_its_policies(aws, tmp_path):
    session, stubs = aws
    record_runtime(stubs)
    expect_role(stubs["iam"])
    expect_runtime_deletion(stubs)
    expect_role(stubs["iam"])
    stubs["iam"].add_response(
        "list_role_policies", {"IsTruncated": False, "PolicyNames": [cleanup.POLICY_NAME, "AnotherDeployment"]}, ROLE
    )
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)


def test_wrong_account_stops_before_any_deletion(aws, tmp_path):
    session, stubs = aws
    stubs["sts"].add_response("get_caller_identity", {"Account": "999999999999"}, {})
    with pytest.raises(ValueError, match=ACCOUNT):
        cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    assert (tmp_path / ".agent_arn").read_text() == ARN


def test_checkout_without_state_does_not_contact_aws(aws, tmp_path):
    session, _ = aws
    (tmp_path / ".agent_arn").unlink()
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    session.client.assert_not_called()


def test_pending_cleanup_blocks_redeployment(tmp_path, monkeypatch):
    import deploy

    monkeypatch.setattr(deploy, "__file__", str(tmp_path / "deploy.py"))
    (tmp_path / ".market-trends-cleanup.json").write_text("{}")
    deployer = Mock(spec=deploy.MarketTrendsAgentDeployer)
    assert deploy.MarketTrendsAgentDeployer.deploy_agent(deployer, "custom_market_agent") is None
    assert not deployer.mock_calls
