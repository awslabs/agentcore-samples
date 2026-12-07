"""IAM regression tests for Market Trends teardown."""

from unittest.mock import Mock, call

import cleanup
import pytest

ACCOUNT = "123456789012"
REGION = "us-west-2"
RUNTIME_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/custom_agent-0123456789"
ROLE_NAME = "CustomMarketRole"
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/sample/{ROLE_NAME}"


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    (tmp_path / ".agent_arn").write_text(RUNTIME_ARN)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    monkeypatch.setattr(cleanup, "delete_runtime", Mock())
    sts, runtime, iam = Mock(), Mock(), Mock()
    sts.get_caller_identity.return_value = {"Account": ACCOUNT}
    runtime.get_agent_runtime.return_value = {
        "agentRuntimeArn": RUNTIME_ARN,
        "agentRuntimeName": "custom_agent",
        "roleArn": ROLE_ARN,
    }
    iam.get_role.return_value = {"Role": {"Arn": ROLE_ARN, "RoleId": "original"}}
    session = Mock(region_name=REGION)
    session.client.side_effect = {"sts": sts, "bedrock-agentcore-control": runtime, "iam": iam}.__getitem__
    return session, iam


def test_default_cleanup_leaves_iam_alone(deployment, tmp_path):
    session, iam = deployment
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=False)
    assert call("iam") not in session.client.call_args_list
    assert iam.mock_calls == []


def test_delete_role_only_touches_recorded_role_and_sample_policy(deployment, tmp_path):
    session, iam = deployment
    iam.list_role_policies.return_value = {"IsTruncated": False, "PolicyNames": [cleanup.POLICY_NAME]}
    iam.list_attached_role_policies.return_value = {"AttachedPolicies": []}
    iam.list_instance_profiles_for_role.return_value = {"InstanceProfiles": []}
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    iam.delete_role_policy.assert_called_once_with(RoleName=ROLE_NAME, PolicyName=cleanup.POLICY_NAME)
    iam.delete_role.assert_called_once_with(RoleName=ROLE_NAME)
    assert all(request.kwargs.get("RoleName") == ROLE_NAME for request in iam.mock_calls)


def test_retry_preserves_replacement_role(deployment, tmp_path):
    session, iam = deployment
    cleanup.delete_runtime.side_effect = [TimeoutError("still deleting"), None]
    with pytest.raises(TimeoutError, match="still deleting"):
        cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)

    iam.reset_mock()
    iam.get_role.return_value = {"Role": {"Arn": ROLE_ARN, "RoleId": "replacement"}}
    cleanup.cleanup(session, tmp_path, dry_run=False, remove_role=True)
    assert iam.mock_calls == [call.get_role(RoleName=ROLE_NAME)]
