"""Offline teardown tests for Market Trends cleanup.py and deploy.py records.

Every AWS call goes through a real botocore client with a Stubber, so each test lists the exact
requests cleanup makes, in order, and any unexpected call (such as an extra delete) fails.
"""

from datetime import datetime

import boto3
import cleanup
import deploy
import pytest
from botocore.stub import Stubber

ACCOUNT = "123456789012"
REGION = "us-west-2"
RUNTIME_ID = "custom_agent-0123456789"
RUNTIME_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{RUNTIME_ID}"
V2_ID = "custom_agent_v2-0123456789"
V2_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{V2_ID}"
OTHER_ID = "other_agent-0123456789"
OTHER_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{OTHER_ID}"
ROLE_NAME = "CustomMarketRole"
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/sample/{ROLE_NAME}"
BUCKET = f"agentcore-market-trends-{ACCOUNT}-{REGION}"
KEY = "custom_agent/market_trends_agent.zip"
NOW = datetime.fromisoformat("2026-01-01T00:00:00+00:00")


class StubbedSession:
    """Stands in for boto3.Session and checks that regional clients use the ARN's Region."""

    def __init__(self):
        # The default Region deliberately differs from the ARN's Region.
        base = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name="eu-west-1")
        self.clients = {name: base.client(name) for name in ("sts", "bedrock-agentcore-control", "s3", "iam")}
        self.stubs = {name: Stubber(client) for name, client in self.clients.items()}
        for stub in self.stubs.values():
            stub.activate()

    def client(self, name, region_name=None):
        if name in {"bedrock-agentcore-control", "s3"}:
            assert region_name == REGION
        return self.clients[name]

    def run(self, root, *, remove_role=False):
        self.stubs["sts"].add_response("get_caller_identity", {"Account": ACCOUNT})
        cleanup.cleanup(self, root, dry_run=False, remove_role=remove_role)

    def verify(self):
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()

    @property
    def control(self):
        return self.stubs["bedrock-agentcore-control"]

    @property
    def s3(self):
        return self.stubs["s3"]

    @property
    def iam(self):
        return self.stubs["iam"]

    def get_runtime(self, runtime_id=RUNTIME_ID, status="READY", role_arn=ROLE_ARN, prefix=None):
        arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{runtime_id}"
        response = {
            "agentRuntimeArn": arn,
            "agentRuntimeName": runtime_id.rsplit("-", 1)[0],
            "agentRuntimeId": runtime_id,
            "agentRuntimeVersion": "1",
            "createdAt": NOW,
            "lastUpdatedAt": NOW,
            "roleArn": role_arn,
            "status": status,
            "lifecycleConfiguration": {},
        }
        if prefix:
            response["agentRuntimeArtifact"] = {
                "codeConfiguration": {
                    "code": {"s3": {"bucket": BUCKET, "prefix": prefix}},
                    "runtime": "PYTHON_3_13",
                    "entryPoint": ["market_trends_agent.py"],
                }
            }
        self.control.add_response("get_agent_runtime", response, {"agentRuntimeId": runtime_id})

    def runtime_absent(self, runtime_id=RUNTIME_ID):
        self.control.add_client_error(
            "get_agent_runtime",
            service_error_code="ResourceNotFoundException",
            http_status_code=404,
            expected_params={"agentRuntimeId": runtime_id},
        )

    def delete_succeeds(self, runtime_id=RUNTIME_ID):
        self.get_runtime(runtime_id)
        self.control.add_response("delete_agent_runtime", {"status": "DELETING"}, {"agentRuntimeId": runtime_id})
        self.runtime_absent(runtime_id)

    def list_runtimes(self, *runtime_ids):
        summaries = [
            {
                "agentRuntimeArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{runtime_id}",
                "agentRuntimeId": runtime_id,
                "agentRuntimeVersion": "1",
                "agentRuntimeName": runtime_id.rsplit("-", 1)[0],
                "description": "Market Trends",
                "lastUpdatedAt": NOW,
                "status": "READY",
            }
            for runtime_id in runtime_ids
        ]
        self.control.add_response("list_agent_runtimes", {"agentRuntimes": summaries}, {})

    def get_role(self, role_id="AROAORIGINAL00001"):
        role = {"Path": "/sample/", "RoleName": ROLE_NAME, "RoleId": role_id, "Arn": ROLE_ARN, "CreateDate": NOW}
        self.iam.add_response("get_role", {"Role": role}, {"RoleName": ROLE_NAME})

    def role_deleted(self):
        name = {"RoleName": ROLE_NAME}
        self.get_role()
        self.iam.add_response("list_role_policies", {"PolicyNames": [cleanup.POLICY_NAME], "IsTruncated": False}, name)
        self.iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, name)
        self.iam.add_response("list_instance_profiles_for_role", {"InstanceProfiles": []}, name)
        self.iam.add_response("delete_role_policy", {}, {**name, "PolicyName": cleanup.POLICY_NAME})
        self.iam.add_response("delete_role", {}, name)


@pytest.fixture
def aws(tmp_path, monkeypatch):
    (tmp_path / ".agent_arn").write_text(RUNTIME_ARN)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    monkeypatch.setattr(cleanup.time, "sleep", lambda _: None)
    session = StubbedSession()
    yield session
    session.verify()


def package_target(**extra):
    return {"Bucket": BUCKET, "Key": KEY, "ExpectedBucketOwner": ACCOUNT, **extra}


def test_default_cleanup_deletes_runtime_and_exact_package_but_not_role(aws, tmp_path):
    aws.get_runtime(prefix=KEY)
    aws.s3.add_response("head_object", {"ETag": '"abc"', "VersionId": "v1"}, package_target())
    aws.delete_succeeds()
    aws.s3.add_response("delete_object", {}, package_target(VersionId="v1", IfMatch='"abc"'))
    aws.run(tmp_path)
    assert not (tmp_path / ".agent_arn").exists()
    assert not (tmp_path / cleanup.PENDING).exists()


def test_replaced_package_is_preserved_on_412(aws, tmp_path, capsys):
    aws.get_runtime(prefix=KEY)
    aws.s3.add_response("head_object", {"ETag": '"abc"'}, package_target())
    aws.delete_succeeds()
    aws.s3.add_client_error(
        "delete_object",
        service_error_code="PreconditionFailed",
        http_status_code=412,
        expected_params=package_target(IfMatch='"abc"'),
    )
    aws.run(tmp_path)
    assert "Preserved the replacement code package" in capsys.readouterr().out
    assert not (tmp_path / ".agent_arn").exists()


def test_missing_package_is_not_deleted(aws, tmp_path):
    aws.get_runtime(prefix=KEY)
    aws.s3.add_client_error("head_object", service_error_code="404", http_status_code=404)
    aws.delete_succeeds()
    aws.run(tmp_path)


def test_package_at_another_key_is_not_touched(aws, tmp_path):
    aws.get_runtime(prefix="someone_else/market_trends_agent.zip")
    aws.delete_succeeds()
    aws.run(tmp_path)


def test_waits_through_updating_and_conflict(aws, tmp_path):
    aws.get_runtime()
    aws.get_runtime(status="UPDATING")
    aws.get_runtime()
    aws.control.add_client_error("delete_agent_runtime", service_error_code="ConflictException", http_status_code=409)
    aws.delete_succeeds()
    aws.run(tmp_path)


def test_delete_role_refuses_role_shared_with_another_runtime(aws, tmp_path):
    aws.get_runtime()
    aws.get_role()
    aws.list_runtimes(RUNTIME_ID, OTHER_ID)
    aws.get_runtime(OTHER_ID)
    with pytest.raises(ValueError, match=f"also used by {OTHER_ARN}"):
        aws.run(tmp_path, remove_role=True)
    assert (tmp_path / ".agent_arn").read_text() == RUNTIME_ARN
    assert not (tmp_path / cleanup.PENDING).exists()


def test_delete_role_removes_both_recorded_runtimes_then_their_shared_role(aws, tmp_path):
    (tmp_path / ".agent_arns").write_text(f"{RUNTIME_ARN}\n{V2_ARN}\n")
    aws.get_runtime()
    aws.get_role()
    aws.get_runtime(V2_ID)
    aws.get_role()
    aws.list_runtimes(RUNTIME_ID, V2_ID, OTHER_ID)
    aws.get_runtime(OTHER_ID, role_arn=f"arn:aws:iam::{ACCOUNT}:role/OtherRole")
    aws.delete_succeeds()
    aws.delete_succeeds(V2_ID)
    aws.list_runtimes()
    aws.role_deleted()
    aws.run(tmp_path, remove_role=True)
    assert not (tmp_path / ".agent_arn").exists()
    assert not (tmp_path / ".agent_arns").exists()


def test_retry_with_delete_role_refreshes_role_while_runtime_exists(aws, tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "WAIT_ATTEMPTS", 2)
    aws.get_runtime()
    aws.get_runtime()
    aws.control.add_response("delete_agent_runtime", {"status": "DELETING"}, {"agentRuntimeId": RUNTIME_ID})
    aws.get_runtime(status="DELETING")
    with pytest.raises(TimeoutError, match="still DELETING"):
        aws.run(tmp_path)
    assert (tmp_path / cleanup.PENDING).exists()

    aws.get_runtime(status="DELETING")
    aws.get_role()
    aws.list_runtimes(RUNTIME_ID)
    aws.runtime_absent()
    aws.list_runtimes()
    aws.role_deleted()
    aws.run(tmp_path, remove_role=True)
    assert not (tmp_path / cleanup.PENDING).exists()


def test_retry_with_delete_role_after_runtime_is_gone_keeps_role_arn(aws, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cleanup, "WAIT_ATTEMPTS", 2)
    aws.get_runtime()
    aws.get_runtime()
    aws.control.add_response("delete_agent_runtime", {"status": "DELETING"}, {"agentRuntimeId": RUNTIME_ID})
    aws.get_runtime(status="DELETING")
    with pytest.raises(TimeoutError):
        aws.run(tmp_path)

    aws.runtime_absent()
    with pytest.raises(ValueError, match=f"cannot verify {ROLE_ARN}"):
        aws.run(tmp_path, remove_role=True)
    assert ROLE_ARN in (tmp_path / cleanup.PENDING).read_text()

    aws.runtime_absent()
    aws.run(tmp_path)
    assert f"Preserve execution role: {ROLE_ARN}" in capsys.readouterr().out
    assert not (tmp_path / cleanup.PENDING).exists()


def test_delete_role_preserves_replacement_role(aws, tmp_path, capsys):
    aws.get_runtime()
    aws.get_role()
    aws.list_runtimes(RUNTIME_ID)
    aws.delete_succeeds()
    aws.list_runtimes()
    aws.get_role("AROAREPLACEMENT01")
    aws.run(tmp_path, remove_role=True)
    assert f"Preserved replacement role at {ROLE_ARN}" in capsys.readouterr().out


def test_deploy_keeps_first_runtime_and_records_every_runtime(tmp_path):
    assert deploy.record_runtime(tmp_path, RUNTIME_ARN)
    assert not deploy.record_runtime(tmp_path, V2_ARN)
    assert deploy.record_runtime(tmp_path, RUNTIME_ARN)
    assert (tmp_path / ".agent_arn").read_text() == RUNTIME_ARN
    assert (tmp_path / ".agent_arns").read_text().split() == [RUNTIME_ARN, V2_ARN]
    assert cleanup.recorded_arns(tmp_path) == [RUNTIME_ARN, V2_ARN]


def test_skip_iam_is_a_deprecated_no_op(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cleanup, "ROOT", tmp_path)
    assert cleanup.main(["--skip-iam", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "--skip-iam is deprecated and has no effect" in out
    assert "No recorded Market Trends runtime" in out


def test_help_calls_out_role_default_change(capsys):
    with pytest.raises(SystemExit):
        cleanup.main(["--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "deleted MarketTrendsAgentRole by default; that default has changed" in help_text
    assert "--skip-iam is deprecated and has no effect" in help_text
