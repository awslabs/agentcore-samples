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

    def run(self, root, *, dry_run=False):
        self.stubs["sts"].add_response("get_caller_identity", {"Account": ACCOUNT})
        cleanup.cleanup(self, root, dry_run=dry_run)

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


def test_cleanup_deletes_runtime_and_exact_package_but_never_the_role(aws, tmp_path, capsys):
    # The IAM stub has no queued responses, so any IAM call fails the test.
    aws.get_runtime(prefix=KEY)
    aws.s3.add_response("head_object", {"ETag": '"abc"', "VersionId": "v1"}, package_target())
    aws.delete_succeeds()
    aws.s3.add_response("delete_object", {}, package_target(VersionId="v1", IfMatch='"abc"'))
    aws.run(tmp_path)
    out = capsys.readouterr().out
    assert f"Preserve execution role: {ROLE_ARN}" in out
    assert f"Preserved execution role(s): {ROLE_ARN}" in out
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


def test_removes_every_recorded_runtime_and_keeps_their_shared_role(aws, tmp_path, capsys):
    (tmp_path / ".agent_arns").write_text(f"{RUNTIME_ARN}\n{V2_ARN}\n")
    aws.get_runtime()
    aws.get_runtime(V2_ID)
    aws.delete_succeeds()
    aws.delete_succeeds(V2_ID)
    aws.run(tmp_path)
    assert f"Preserved execution role(s): {ROLE_ARN}." in capsys.readouterr().out
    assert not (tmp_path / ".agent_arn").exists()
    assert not (tmp_path / ".agent_arns").exists()


def test_retry_after_timeout_uses_saved_plan(aws, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cleanup, "WAIT_ATTEMPTS", 2)
    aws.get_runtime()
    aws.get_runtime()
    aws.control.add_response("delete_agent_runtime", {"status": "DELETING"}, {"agentRuntimeId": RUNTIME_ID})
    aws.get_runtime(status="DELETING")
    with pytest.raises(TimeoutError, match="still DELETING"):
        aws.run(tmp_path)
    assert ROLE_ARN in (tmp_path / cleanup.PENDING).read_text()

    aws.runtime_absent()
    aws.run(tmp_path)
    assert f"Preserve execution role: {ROLE_ARN}" in capsys.readouterr().out
    assert not (tmp_path / cleanup.PENDING).exists()
    assert not (tmp_path / ".agent_arn").exists()


def test_deploy_keeps_first_runtime_and_records_every_runtime(tmp_path):
    assert deploy.record_runtime(tmp_path, RUNTIME_ARN)
    assert not deploy.record_runtime(tmp_path, V2_ARN)
    assert deploy.record_runtime(tmp_path, RUNTIME_ARN)
    assert (tmp_path / ".agent_arn").read_text() == RUNTIME_ARN
    assert (tmp_path / ".agent_arns").read_text().split() == [RUNTIME_ARN, V2_ARN]
    assert cleanup.recorded_arns(tmp_path) == [RUNTIME_ARN, V2_ARN]


def deployer_with_stubbed_control(monkeypatch):
    control = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing", region_name=REGION).client(
        "bedrock-agentcore-control"
    )
    stub = Stubber(control)
    stub.activate()
    monkeypatch.setattr(deploy.boto3, "client", lambda *a, **k: control)
    deployer = deploy.MarketTrendsAgentDeployer.__new__(deploy.MarketTrendsAgentDeployer)
    deployer.region = REGION
    return deployer, stub


def interrupt_wait(*_):
    raise KeyboardInterrupt


def test_interrupted_create_wait_leaves_runtime_findable_by_cleanup(aws, tmp_path, monkeypatch):
    (tmp_path / ".agent_arn").unlink()
    deployer, stub = deployer_with_stubbed_control(monkeypatch)
    monkeypatch.setattr(deployer, "_wait_until_ready", interrupt_wait)
    stub.add_response("list_agent_runtimes", {"agentRuntimes": []}, {})
    stub.add_response(
        "create_agent_runtime",
        {
            "agentRuntimeArn": RUNTIME_ARN,
            "agentRuntimeId": RUNTIME_ID,
            "agentRuntimeVersion": "1",
            "createdAt": NOW,
            "status": "CREATING",
        },
    )
    with pytest.raises(KeyboardInterrupt):
        deployer._ensure_runtime(
            "custom_agent", ROLE_ARN, BUCKET, KEY, lambda arn: deploy.record_runtime(tmp_path, arn)
        )
    stub.assert_no_pending_responses()
    assert (tmp_path / ".agent_arn").read_text() == RUNTIME_ARN

    # cleanup --dry-run now finds the CREATING runtime.
    aws.get_runtime(status="CREATING")
    aws.run(tmp_path, dry_run=True)
    assert cleanup.recorded_arns(tmp_path) == [RUNTIME_ARN]


def test_interrupted_update_wait_records_existing_runtime(tmp_path, monkeypatch):
    deployer, stub = deployer_with_stubbed_control(monkeypatch)
    monkeypatch.setattr(deployer, "_wait_until_ready", interrupt_wait)
    stub.add_response(
        "list_agent_runtimes",
        {
            "agentRuntimes": [
                {
                    "agentRuntimeArn": RUNTIME_ARN,
                    "agentRuntimeId": RUNTIME_ID,
                    "agentRuntimeVersion": "1",
                    "agentRuntimeName": "custom_agent",
                    "description": "Market Trends",
                    "lastUpdatedAt": NOW,
                    "status": "READY",
                }
            ]
        },
        {},
    )
    stub.add_response(
        "update_agent_runtime",
        {
            "agentRuntimeArn": RUNTIME_ARN,
            "agentRuntimeId": RUNTIME_ID,
            "agentRuntimeVersion": "2",
            "createdAt": NOW,
            "lastUpdatedAt": NOW,
            "status": "UPDATING",
        },
    )
    with pytest.raises(KeyboardInterrupt):
        deployer._ensure_runtime(
            "custom_agent", ROLE_ARN, BUCKET, KEY, lambda arn: deploy.record_runtime(tmp_path, arn)
        )
    assert cleanup.recorded_arns(tmp_path) == [RUNTIME_ARN]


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
    assert "This script never deletes the execution role" in help_text
    assert "deleted MarketTrendsAgentRole by default; that default has changed" in help_text
    assert "--skip-iam is deprecated and has no effect" in help_text


def test_delete_role_flag_is_gone():
    with pytest.raises(SystemExit):
        cleanup.main(["--delete-role", "--dry-run"])
