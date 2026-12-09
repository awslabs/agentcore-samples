"""
Offline tests for the boto3 Runtime deployment helpers (utils/agentcore_runtime.py) and
the IAM policies built by the two deploy scripts.

No AWS calls are made: clients are botocore Stubber clients with fake credentials, so every
request is also validated against the service model (operation and parameter names).

Run from the sample root:  python -m pytest test/test_runtime_deploy_offline.py
"""

import contextlib
import datetime
import importlib.util
import json
import sys
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import ANY, Stubber

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from utils import agentcore_runtime as rt

ACCOUNT = "111122223333"
REGION = "us-west-2"
ROLE_ID = "AROAEXAMPLE0123456789"
NOW = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)  # noqa: UP017 (datetime.UTC needs Python 3.11)


def load_script(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


deploy_mcp = load_script("deployment/4-mcp-lakehouse-server/deploy_runtime.py")
deploy_agent = load_script("deployment/6-lakehouse-agent/deploy_lakehouse_agent.py")
cleanup_mcp = load_script("deployment/4-mcp-lakehouse-server/cleanup_runtime.py")
cleanup_agent = load_script("deployment/6-lakehouse-agent/cleanup_agent.py")


def client(service):
    return boto3.Session(aws_access_key_id="test", aws_secret_access_key="test", region_name=REGION).client(
        service, region_name=REGION
    )


class FakeSession:
    """Hands out one stubbed client per service."""

    def __init__(self, *services):
        self.region_name = REGION
        self.clients = {name: client(name) for name in services}
        self.stubs = {name: Stubber(c) for name, c in self.clients.items()}
        for stub in self.stubs.values():
            stub.activate()

    def client(self, name, region_name=None):
        return self.clients[name]

    def stub(self, name):
        return self.stubs[name]

    def assert_all_used(self):
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()


def make_receipt(tmp_path, **extra):
    receipt = rt.Receipt(tmp_path)
    state = {
        "deployment_id": "abc123",
        "account_id": ACCOUNT,
        "region": REGION,
        "runtime_name": "lakehouse_test",
        "role_policy": "AgentCoreRuntimePermissions",
        "bucket": "lakehouse-test-code-bucket",
        "key": "lakehouse_test/code.zip",
    }
    state.update(extra)
    receipt.reserve(state)
    return receipt


FULL = {
    "role_name": "role-x",
    "role_arn": f"arn:aws:iam::{ACCOUNT}:role/role-x",
    "role_id": ROLE_ID,
    "bucket_created": True,
    "etag": '"e"',
    "runtime_id": "rt-1",
    "runtime_arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/rt-1",
    "runtime_created_at": NOW.isoformat(),
    "ssm": {"/app/lakehouse-agent/p1": "v1"},
}

# The names the cleanup step under test is allowed to delete.
NAMES = {"role_name": "role-x", "ssm_names": {"/app/lakehouse-agent/p1"}}


def runtime_response(**override):
    response = {
        "agentRuntimeArn": FULL["runtime_arn"],
        "agentRuntimeId": "rt-1",
        "agentRuntimeName": "lakehouse_test",
        "agentRuntimeVersion": "1",
        "createdAt": NOW,
        "lastUpdatedAt": NOW,
        "roleArn": FULL["role_arn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "status": "READY",
        "lifecycleConfiguration": {},
        "workloadIdentityDetails": {"workloadIdentityArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:x"},
    }
    response.update(override)
    return response


# ── Receipt ──────────────────────────────────────────────────────────────────


def test_receipt_is_private_and_never_overwritten(tmp_path):
    receipt = make_receipt(tmp_path)
    assert receipt.path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(SystemExit):
        rt.Receipt(tmp_path).reserve({"x": 1})
    assert json.loads(receipt.path.read_text())["deployment_id"] == "abc123"


def test_exclusive_lock_blocks_a_second_run(tmp_path):
    receipt = rt.Receipt(tmp_path)
    with receipt.exclusive(), pytest.raises(SystemExit), rt.Receipt(tmp_path).exclusive():
        pass
    assert not receipt.lock_path.exists()


def rejected(code, status):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Op")


def test_pending_marker_survives_ambiguous_failures_only(tmp_path):
    receipt = make_receipt(tmp_path)
    with pytest.raises(ClientError), receipt.creating("thing"):
        raise rejected("AccessDenied", 403)
    assert "pending" not in json.loads(receipt.path.read_text())
    for error in (
        rejected("InternalFailure", 500),
        rejected("ConflictException", 409),
        rejected("EntityAlreadyExists", 409),
    ):
        with pytest.raises(ClientError), receipt.creating("thing"):
            raise error
        assert json.loads(receipt.path.read_text())["pending"] == "thing"
        del receipt.state["pending"]


def test_empty_receipt_is_discarded_but_a_pending_one_is_kept(tmp_path):
    receipt = make_receipt(tmp_path)
    receipt.discard_if_empty()
    assert not receipt.path.exists()
    receipt = make_receipt(tmp_path, pending="IAM role")
    receipt.discard_if_empty()
    assert receipt.path.exists()


# ── Create paths ─────────────────────────────────────────────────────────────


def test_existing_role_is_never_adopted(tmp_path):
    session = FakeSession("iam")
    session.stub("iam").add_response(
        "get_role",
        {
            "Role": {
                "Path": "/",
                "RoleName": "r",
                "RoleId": "AROAEXISTING0123456",
                "Arn": f"arn:aws:iam::{ACCOUNT}:role/r",
                "CreateDate": NOW,
            }
        },
    )
    receipt = make_receipt(tmp_path)
    with pytest.raises(SystemExit):
        rt.create_execution_role(
            session.client("iam"),
            receipt,
            role_name="r",
            description="d",
            trust_policy={},
            policy_name="p",
            policy={},
        )
    session.assert_all_used()  # create_role / put_role_policy were not called (they are not stubbed)
    assert "role_id" not in receipt.state


def test_role_creation_records_the_role_id(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.time, "sleep", lambda _: None)
    session = FakeSession("iam")
    iam = session.stub("iam")
    iam.add_client_error("get_role", service_error_code="NoSuchEntity", http_status_code=404)
    trust, policy = {"Version": "2012-10-17"}, {"Version": "2012-10-17", "Statement": []}
    iam.add_response(
        "create_role",
        {
            "Role": {
                "Path": "/",
                "RoleName": "r",
                "RoleId": "AROANEWROLE01234567",
                "Arn": f"arn:aws:iam::{ACCOUNT}:role/r",
                "CreateDate": NOW,
            }
        },
        {"RoleName": "r", "AssumeRolePolicyDocument": json.dumps(trust), "Description": "d"},
    )
    iam.add_response("put_role_policy", {}, {"RoleName": "r", "PolicyName": "p", "PolicyDocument": json.dumps(policy)})
    receipt = make_receipt(tmp_path)
    rt.create_execution_role(
        session.client("iam"),
        receipt,
        role_name="r",
        description="d",
        trust_policy=trust,
        policy_name="p",
        policy=policy,
    )
    session.assert_all_used()
    saved = json.loads(receipt.path.read_text())
    assert saved["role_id"] == "AROANEWROLE01234567" and "pending" not in saved


def test_retried_create_role_that_finds_the_role_keeps_the_pending_marker(tmp_path):
    session = FakeSession("iam")
    iam = session.stub("iam")
    iam.add_client_error("get_role", service_error_code="NoSuchEntity", http_status_code=404)
    iam.add_client_error("create_role", service_error_code="EntityAlreadyExists", http_status_code=409)
    receipt = make_receipt(tmp_path)
    with pytest.raises(ClientError):
        rt.create_execution_role(
            session.client("iam"), receipt, role_name="r", description="d", trust_policy={}, policy_name="p", policy={}
        )
    receipt.discard_if_empty()
    assert json.loads(receipt.path.read_text())["pending"] == "IAM role"


def test_bucket_is_private_tagged_and_recorded(tmp_path):
    session = FakeSession("s3")
    s3 = session.stub("s3")
    owner = {"Bucket": "lakehouse-test-code-bucket", "ExpectedBucketOwner": ACCOUNT}
    s3.add_response(
        "create_bucket",
        {},
        {"Bucket": "lakehouse-test-code-bucket", "CreateBucketConfiguration": {"LocationConstraint": REGION}},
    )
    s3.add_response(
        "put_public_access_block",
        {},
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
            **owner,
        },
    )
    s3.add_response(
        "put_bucket_tagging", {}, {"Tagging": {"TagSet": [{"Key": rt.BUCKET_TAG_KEY, "Value": "abc123"}]}, **owner}
    )
    receipt = make_receipt(tmp_path)
    rt.create_code_bucket(session.client("s3"), receipt)
    session.assert_all_used()
    assert json.loads(receipt.path.read_text())["bucket_created"] is True


def test_runtime_request_shape_and_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.time, "sleep", lambda _: None)
    session = FakeSession("bedrock-agentcore-control")
    control = session.stub("bedrock-agentcore-control")
    expected = {
        "agentRuntimeName": "lakehouse_test",
        "agentRuntimeArtifact": {
            "codeConfiguration": {
                "code": {"s3": {"bucket": "lakehouse-test-code-bucket", "prefix": "lakehouse_test/code.zip"}},
                "runtime": "PYTHON_3_13",
                "entryPoint": ["server.py"],
            }
        },
        "roleArn": FULL["role_arn"],
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "description": "d",
        "protocolConfiguration": {"serverProtocol": "MCP"},
        "environmentVariables": {"A": "b"},
        "authorizerConfiguration": {"customJWTAuthorizer": {"discoveryUrl": "https://example.invalid/.well-known"}},
        "clientToken": ANY,
    }
    control.add_response(
        "create_agent_runtime",
        {
            "agentRuntimeArn": FULL["runtime_arn"],
            "agentRuntimeId": "rt-1",
            "agentRuntimeVersion": "1",
            "createdAt": NOW,
            "status": "CREATING",
            "workloadIdentityDetails": {"workloadIdentityArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:x"},
        },
        expected,
    )
    control.add_response("get_agent_runtime", runtime_response(status="CREATING"), {"agentRuntimeId": "rt-1"})
    control.add_response("get_agent_runtime", runtime_response(), {"agentRuntimeId": "rt-1"})
    control.add_response(
        "list_agent_runtime_endpoints",
        {
            "runtimeEndpoints": [
                {
                    "name": "DEFAULT",
                    "id": "e1",
                    "agentRuntimeEndpointArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:e",
                    "agentRuntimeArn": FULL["runtime_arn"],
                    "status": "READY",
                    "createdAt": NOW,
                    "lastUpdatedAt": NOW,
                }
            ]
        },
        {"agentRuntimeId": "rt-1"},
    )
    receipt = make_receipt(tmp_path, role_arn=FULL["role_arn"])
    arn, runtime_id = rt.create_runtime(
        session.client("bedrock-agentcore-control"),
        receipt,
        description="d",
        entry_point="server.py",
        protocol="MCP",
        environment={"A": "b"},
        authorizerConfiguration=expected["authorizerConfiguration"],
    )
    session.assert_all_used()
    saved = json.loads(receipt.path.read_text())
    assert (arn, runtime_id) == (FULL["runtime_arn"], "rt-1")
    assert saved["runtime_id"] == "rt-1" and saved["runtime_created_at"] == NOW.isoformat()
    assert "pending" not in saved


def stub_runtime_ready(control):
    control.add_response("get_agent_runtime", runtime_response(), {"agentRuntimeId": "rt-1"})
    control.add_response(
        "list_agent_runtime_endpoints",
        {
            "runtimeEndpoints": [
                {
                    "name": "DEFAULT",
                    "id": "e1",
                    "agentRuntimeEndpointArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:e",
                    "agentRuntimeArn": FULL["runtime_arn"],
                    "status": "READY",
                    "createdAt": NOW,
                    "lastUpdatedAt": NOW,
                }
            ]
        },
        {"agentRuntimeId": "rt-1"},
    )


def role_not_assumable(control):
    control.add_client_error(
        "create_agent_runtime",
        service_error_code="ValidationException",
        service_message="Role validation failed for the provided role ARN",
        http_status_code=400,
    )


def capture_client_tokens(session):
    tokens = []
    session.client("bedrock-agentcore-control").meta.events.register(
        "before-parameter-build.bedrock-agentcore-control.CreateAgentRuntime",
        lambda params, **_: tokens.append(params.get("clientToken")),
    )
    return tokens


def create_test_runtime(session, receipt):
    return rt.create_runtime(session.client("bedrock-agentcore-control"), receipt, description="d", entry_point="s.py")


def test_runtime_create_is_retried_while_the_role_propagates(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(rt.time, "sleep", sleeps.append)
    session = FakeSession("bedrock-agentcore-control")
    control = session.stub("bedrock-agentcore-control")
    tokens = capture_client_tokens(session)
    role_not_assumable(control)
    role_not_assumable(control)
    control.add_response(
        "create_agent_runtime",
        {
            "agentRuntimeArn": FULL["runtime_arn"],
            "agentRuntimeId": "rt-1",
            "agentRuntimeVersion": "1",
            "createdAt": NOW,
            "status": "CREATING",
            "workloadIdentityDetails": {"workloadIdentityArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:x"},
        },
    )
    stub_runtime_ready(control)
    receipt = make_receipt(tmp_path, role_arn=FULL["role_arn"])
    assert create_test_runtime(session, receipt) == (FULL["runtime_arn"], "rt-1")
    session.assert_all_used()
    assert sleeps[:2] == [5, 10]
    assert len(tokens) == 3 and len(set(tokens)) == 1 and tokens[0]
    assert "pending" not in json.loads(receipt.path.read_text())


def test_runtime_create_gives_up_after_four_attempts(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(rt.time, "sleep", sleeps.append)
    session = FakeSession("bedrock-agentcore-control")
    tokens = capture_client_tokens(session)
    for _ in range(4):
        role_not_assumable(session.stub("bedrock-agentcore-control"))
    receipt = make_receipt(tmp_path, role_arn=FULL["role_arn"])
    with pytest.raises(ClientError, match="Role validation failed"):
        create_test_runtime(session, receipt)
    session.assert_all_used()
    assert sleeps == [5, 10, 20]
    assert len(tokens) == 4 and len(set(tokens)) == 1
    saved = json.loads(receipt.path.read_text())
    assert "pending" not in saved and "runtime_id" not in saved  # a 400 proves nothing was created


def test_other_runtime_create_errors_are_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.time, "sleep", lambda _: pytest.fail("must not retry"))
    session = FakeSession("bedrock-agentcore-control")
    session.stub("bedrock-agentcore-control").add_client_error(
        "create_agent_runtime", service_error_code="ValidationException", service_message="Invalid entry point"
    )
    with pytest.raises(ClientError):
        create_test_runtime(session, make_receipt(tmp_path, role_arn=FULL["role_arn"]))
    session.assert_all_used()


def test_existing_runtime_blocks_deploy():
    session = FakeSession("bedrock-agentcore-control", "ssm")
    session.stub("ssm").add_response(
        "get_parameter",
        {"Parameter": {"Name": "/p", "Value": "old-id"}},
        {"Name": "/p"},
    )
    session.stub("bedrock-agentcore-control").add_response(
        "get_agent_runtime", runtime_response(agentRuntimeId="old-id"), {"agentRuntimeId": "old-id"}
    )
    with pytest.raises(SystemExit):
        rt.refuse_existing_runtime(
            session.client("bedrock-agentcore-control"),
            session.client("ssm"),
            runtime_name="lakehouse_test",
            runtime_id_parameter="/p",
        )
    session.assert_all_used()


def test_same_name_runtime_blocks_deploy():
    session = FakeSession("bedrock-agentcore-control", "ssm")
    session.stub("ssm").add_client_error("get_parameter", service_error_code="ParameterNotFound")
    session.stub("bedrock-agentcore-control").add_response(
        "list_agent_runtimes",
        {
            "agentRuntimes": [
                {
                    "agentRuntimeArn": FULL["runtime_arn"],
                    "agentRuntimeId": "other",
                    "agentRuntimeVersion": "1",
                    "agentRuntimeName": "lakehouse_test",
                    "description": "d",
                    "lastUpdatedAt": NOW,
                    "status": "READY",
                }
            ]
        },
    )
    with pytest.raises(SystemExit):
        rt.refuse_existing_runtime(
            session.client("bedrock-agentcore-control"),
            session.client("ssm"),
            runtime_name="lakehouse_test",
            runtime_id_parameter="/p",
        )


# ── Cleanup ──────────────────────────────────────────────────────────────────


def never_called():
    raise AssertionError("AWS session must not be created")


def test_cleanup_without_receipt_deletes_nothing(tmp_path):
    with pytest.raises(SystemExit):
        rt.cleanup_deployment(never_called, rt.Receipt(tmp_path), **NAMES)


def test_cleanup_refuses_unconfirmed_create(tmp_path):
    receipt = make_receipt(tmp_path, pending="IAM role")
    with pytest.raises(SystemExit):
        rt.cleanup_deployment(never_called, receipt, **NAMES)
    assert receipt.path.exists()


def test_cleanup_of_an_empty_receipt_only_removes_it(tmp_path):
    receipt = make_receipt(tmp_path)
    rt.cleanup_deployment(never_called, receipt, **NAMES)
    assert not receipt.path.exists()


def test_cleanup_refuses_another_account(tmp_path):
    receipt = make_receipt(tmp_path, **FULL)
    session = FakeSession("sts")
    session.stub("sts").add_response(
        "get_caller_identity", {"UserId": "u", "Account": "999999999999", "Arn": "arn:aws:iam::999999999999:user/u"}
    )
    with pytest.raises(SystemExit):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    assert receipt.path.exists()


def identity(session):
    session.stub("sts").add_response(
        "get_caller_identity", {"UserId": "u", "Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/u"}
    )


def test_cleanup_deletes_only_recorded_and_verified_resources(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.time, "sleep", lambda _: None)
    receipt = make_receipt(tmp_path, **FULL)
    session = FakeSession("sts", "bedrock-agentcore-control", "s3", "ssm", "iam")
    identity(session)
    control, s3, ssm, iam = (session.stub(n) for n in ("bedrock-agentcore-control", "s3", "ssm", "iam"))
    control.add_response("get_agent_runtime", runtime_response(), {"agentRuntimeId": "rt-1"})
    control.add_response(
        "delete_agent_runtime", {"status": "DELETING", "agentRuntimeId": "rt-1"}, {"agentRuntimeId": "rt-1"}
    )
    control.add_client_error("get_agent_runtime", service_error_code="ResourceNotFoundException", http_status_code=404)

    owner = {"Bucket": "lakehouse-test-code-bucket", "ExpectedBucketOwner": ACCOUNT}
    s3.add_response("get_bucket_tagging", {"TagSet": [{"Key": rt.BUCKET_TAG_KEY, "Value": "abc123"}]}, owner)
    s3.add_response("delete_object", {}, {**owner, "Key": "lakehouse_test/code.zip"})
    s3.add_response("delete_bucket", {}, owner)

    ssm.add_response("get_parameter", {"Parameter": {"Name": "n", "Value": "v1"}}, {"Name": "/app/lakehouse-agent/p1"})
    ssm.add_response("delete_parameter", {}, {"Name": "/app/lakehouse-agent/p1"})

    iam.add_response(
        "get_role",
        {"Role": {"Path": "/", "RoleName": "role-x", "RoleId": ROLE_ID, "Arn": FULL["role_arn"], "CreateDate": NOW}},
        {"RoleName": "role-x"},
    )
    iam.add_response("list_role_policies", {"PolicyNames": ["AgentCoreRuntimePermissions"]}, {"RoleName": "role-x"})
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, {"RoleName": "role-x"})
    iam.add_response("delete_role_policy", {}, {"RoleName": "role-x", "PolicyName": "AgentCoreRuntimePermissions"})
    iam.add_response("delete_role", {}, {"RoleName": "role-x"})

    calls = record_calls(session)
    rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()
    assert not receipt.path.exists()
    # The Runtime is confirmed gone before anything it depends on is deleted.
    confirmed = calls.index(("bedrock-agentcore-control", "GetAgentRuntime"), 1)
    deletes = [i for i, c in enumerate(calls) if c[1].startswith("Delete") and c[0] != "bedrock-agentcore-control"]
    assert {calls[i][0] for i in deletes} == {"s3", "ssm", "iam"}
    assert min(deletes) > confirmed


def record_calls(session):
    """Record (service, operation) for every API call the session's clients make."""
    calls = []
    for name, c in session.clients.items():
        # provide-client-params fires before the Stubber can reject an unexpected call.
        c.meta.events.register(
            "provide-client-params",
            lambda model, _name=name, **_: calls.append((_name, model.name)),
            unique_id=f"rec-{name}",
        )
    return calls


def assert_runtime_and_dependents_kept(receipt, calls):
    # Stubber errors are BotoCoreErrors that cleanup would catch, so check the calls themselves.
    assert [c for c in calls if c[0] in ("s3", "ssm", "iam")] == []
    saved = json.loads(receipt.path.read_text())
    for key in ("runtime_id", "bucket_created", "etag", "ssm", "role_id"):
        assert saved[key] == FULL[key]


def test_cleanup_keeps_dependents_when_runtime_delete_is_denied(tmp_path):
    receipt = make_receipt(tmp_path, **FULL)
    session = FakeSession("sts", "bedrock-agentcore-control", "s3", "ssm", "iam")
    identity(session)
    control = session.stub("bedrock-agentcore-control")
    control.add_response("get_agent_runtime", runtime_response(), {"agentRuntimeId": "rt-1"})
    control.add_client_error(
        "delete_agent_runtime",
        service_error_code="AccessDeniedException",
        http_status_code=403,
        expected_params={"agentRuntimeId": "rt-1"},
    )
    calls = record_calls(session)
    with pytest.raises(SystemExit, match="AgentCore Runtime, S3 code bucket, SSM parameters, IAM role"):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()
    assert_runtime_and_dependents_kept(receipt, calls)


def test_cleanup_keeps_dependents_when_runtime_deletion_times_out(tmp_path, monkeypatch):
    clock = iter(range(0, 10_000, 400))  # each time.time() call advances 400s; the deadline is 600s
    fake_time = type("FakeTime", (), {"time": staticmethod(lambda: next(clock)), "sleep": staticmethod(lambda _: None)})
    monkeypatch.setattr(rt, "time", fake_time)
    receipt = make_receipt(tmp_path, **FULL)
    session = FakeSession("sts", "bedrock-agentcore-control", "s3", "ssm", "iam")
    identity(session)
    control = session.stub("bedrock-agentcore-control")
    control.add_response("get_agent_runtime", runtime_response(), {"agentRuntimeId": "rt-1"})
    control.add_response(
        "delete_agent_runtime", {"status": "DELETING", "agentRuntimeId": "rt-1"}, {"agentRuntimeId": "rt-1"}
    )
    control.add_response("get_agent_runtime", runtime_response(status="DELETING"), {"agentRuntimeId": "rt-1"})
    calls = record_calls(session)
    with pytest.raises(SystemExit, match="AgentCore Runtime, S3 code bucket, SSM parameters, IAM role"):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()
    assert_runtime_and_dependents_kept(receipt, calls)


def test_cleanup_refuses_a_runtime_it_did_not_create_and_keeps_its_role(tmp_path):
    state = {k: v for k, v in FULL.items() if k not in ("bucket_created", "etag", "ssm")}
    receipt = make_receipt(tmp_path, **state)
    session = FakeSession("sts", "bedrock-agentcore-control", "iam")
    identity(session)
    session.stub("bedrock-agentcore-control").add_response(
        "get_agent_runtime", runtime_response(roleArn="arn:aws:iam::1:role/someone-else"), {"agentRuntimeId": "rt-1"}
    )
    with pytest.raises(SystemExit, match="AgentCore Runtime, IAM role"):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()  # no IAM call: the role is kept while the runtime is recorded
    saved = json.loads(receipt.path.read_text())
    assert saved["runtime_id"] == "rt-1" and saved["role_id"] == ROLE_ID


def test_cleanup_refuses_a_bucket_tagged_by_another_deployment(tmp_path):
    state = {k: FULL[k] for k in ("bucket_created", "etag")}
    receipt = make_receipt(tmp_path, **state)
    session = FakeSession("sts", "s3")
    identity(session)
    session.stub("s3").add_response(
        "get_bucket_tagging",
        {"TagSet": [{"Key": rt.BUCKET_TAG_KEY, "Value": "someone-elses-deployment"}]},
        {"Bucket": "lakehouse-test-code-bucket", "ExpectedBucketOwner": ACCOUNT},
    )
    with pytest.raises(SystemExit):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()  # delete_object / delete_bucket were not called
    assert json.loads(receipt.path.read_text())["bucket_created"] is True


def bucket_and_role_receipt(tmp_path):
    keep = ("role_name", "role_arn", "role_id", "bucket_created")
    return make_receipt(tmp_path, **{k: FULL[k] for k in keep})


def stub_role_deletion(iam):
    iam.add_response(
        "get_role",
        {"Role": {"Path": "/", "RoleName": "role-x", "RoleId": ROLE_ID, "Arn": FULL["role_arn"], "CreateDate": NOW}},
        {"RoleName": "role-x"},
    )
    iam.add_response("list_role_policies", {"PolicyNames": []}, {"RoleName": "role-x"})
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, {"RoleName": "role-x"})
    iam.add_response("delete_role", {}, {"RoleName": "role-x"})


def test_cleanup_deletes_a_bucket_created_but_never_tagged(tmp_path):
    receipt = bucket_and_role_receipt(tmp_path)
    session = FakeSession("sts", "s3", "iam")
    identity(session)
    owner = {"Bucket": "lakehouse-test-code-bucket", "ExpectedBucketOwner": ACCOUNT}
    session.stub("s3").add_client_error(
        "get_bucket_tagging", service_error_code="NoSuchTagSet", http_status_code=404, expected_params=owner
    )
    session.stub("s3").add_response("delete_bucket", {}, owner)
    stub_role_deletion(session.stub("iam"))
    rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()
    assert not receipt.path.exists()


def test_a_refused_bucket_does_not_stop_role_cleanup(tmp_path):
    receipt = bucket_and_role_receipt(tmp_path)
    session = FakeSession("sts", "s3", "iam")
    identity(session)
    session.stub("s3").add_response(
        "get_bucket_tagging",
        {"TagSet": [{"Key": rt.BUCKET_TAG_KEY, "Value": "someone-elses-deployment"}]},
        {"Bucket": "lakehouse-test-code-bucket", "ExpectedBucketOwner": ACCOUNT},
    )
    stub_role_deletion(session.stub("iam"))
    with pytest.raises(SystemExit, match="S3 code bucket"):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()  # delete_bucket was not called, delete_role was
    saved = json.loads(receipt.path.read_text())
    assert saved["bucket_created"] is True and "role_id" not in saved


@pytest.mark.parametrize(
    "extra",
    [
        {"role_name": "someone-elses-role", "role_arn": FULL["role_arn"], "role_id": ROLE_ID},
        {"ssm": {"/app/lakehouse-agent/s3-bucket-name": "data-bucket"}},
    ],
)
def test_cleanup_refuses_names_this_step_does_not_create(tmp_path, extra):
    receipt = make_receipt(tmp_path, **extra)
    with pytest.raises(SystemExit, match="does not create"):
        rt.cleanup_deployment(never_called, receipt, **NAMES)
    assert receipt.path.exists()


def test_cleanup_refuses_a_recreated_role(tmp_path):
    receipt = make_receipt(tmp_path, role_name="role-x", role_arn=FULL["role_arn"], role_id=ROLE_ID)
    session = FakeSession("sts", "ssm", "iam")
    identity(session)
    session.stub("iam").add_response(
        "get_role",
        {
            "Role": {
                "Path": "/",
                "RoleName": "role-x",
                "RoleId": "AROAOTHER0123456789",
                "Arn": FULL["role_arn"],
                "CreateDate": NOW,
            }
        },
        {"RoleName": "role-x"},
    )
    with pytest.raises(SystemExit, match="IAM role"):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    assert json.loads(receipt.path.read_text())["role_id"] == ROLE_ID


def test_cleanup_refuses_a_role_with_foreign_policies(tmp_path):
    receipt = make_receipt(tmp_path, role_name="role-x", role_arn=FULL["role_arn"], role_id=ROLE_ID)
    session = FakeSession("sts", "ssm", "iam")
    identity(session)
    iam = session.stub("iam")
    iam.add_response(
        "get_role",
        {"Role": {"Path": "/", "RoleName": "role-x", "RoleId": ROLE_ID, "Arn": FULL["role_arn"], "CreateDate": NOW}},
        {"RoleName": "role-x"},
    )
    iam.add_response(
        "list_role_policies",
        {"PolicyNames": ["AgentCoreRuntimePermissions", "added-by-someone"]},
        {"RoleName": "role-x"},
    )
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, {"RoleName": "role-x"})
    with pytest.raises(SystemExit):
        rt.cleanup_deployment(lambda: session, receipt, **NAMES)


def test_changed_ssm_parameter_is_left_in_place(tmp_path):
    receipt = make_receipt(tmp_path, ssm={"/app/lakehouse-agent/p1": "v1"})
    session = FakeSession("sts", "ssm")
    identity(session)
    session.stub("ssm").add_response(
        "get_parameter", {"Parameter": {"Name": "n", "Value": "changed"}}, {"Name": "/app/lakehouse-agent/p1"}
    )
    rt.cleanup_deployment(lambda: session, receipt, **NAMES)
    session.assert_all_used()  # delete_parameter is not stubbed, so it was not called


# ── IAM policies built by the deploy scripts ─────────────────────────────────

# Actions that may use Resource "*": they were granted that way before this change, or the
# service has no resource-level permissions for them.
WILDCARD_ALLOWED = {
    "athena:",
    "glue:",
    "lakeformation:GetDataAccess",
    "bedrock:Invoke",
    "aws-marketplace:",
    "xray:",
}


class Config:
    region = REGION
    account_id = ACCOUNT
    partition = "aws"
    s3_bucket_name = "data-bucket"
    gateway_arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/gw-1"


STATE = {"bucket": "code-bucket", "key": "name/code.zip"}


@pytest.mark.parametrize("module", [deploy_mcp, deploy_agent])
def test_role_policies_are_scoped(module):
    trust, policy = module.runtime_role_policies(Config, STATE)
    statement = trust["Statement"][0]
    assert statement["Principal"] == {"Service": "bedrock-agentcore.amazonaws.com"}
    assert statement["Condition"]["StringEquals"] == {"aws:SourceAccount": ACCOUNT}
    assert statement["Condition"]["ArnLike"] == {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:*"}

    for item in policy["Statement"]:
        actions = item["Action"] if isinstance(item["Action"], list) else [item["Action"]]
        assert not any(a.endswith(":*") for a in actions), actions
        assert not any(a.startswith("ecr:") for a in actions)
        if item["Resource"] == "*":
            assert all(any(a.startswith(prefix) for prefix in WILDCARD_ALLOWED) for a in actions), actions
    zip_read = [s for s in policy["Statement"] if s.get("Sid") == "ReadDeploymentZip"]
    assert zip_read[0]["Resource"] == "arn:aws:s3:::code-bucket/name/code.zip"
    assert zip_read[0]["Action"] == ["s3:GetObject"]


@pytest.mark.parametrize("module", [deploy_mcp, deploy_agent])
def test_policy_arns_use_the_caller_partition(module):
    class GovConfig(Config):
        partition = "aws-us-gov"
        gateway_arn = None

    documents = json.dumps(module.runtime_role_policies(GovConfig, STATE))
    assert "arn:aws:" not in documents and "arn:aws-us-gov:bedrock-agentcore:" in documents


def test_agent_gateway_access_is_limited_to_the_configured_gateway():
    _, policy = deploy_agent.runtime_role_policies(Config, STATE)
    gateway = next(s for s in policy["Statement"] if "bedrock-agentcore:InvokeGateway" in s["Action"])
    assert gateway["Resource"] == Config.gateway_arn


def test_agent_without_a_gateway_gets_no_gateway_access():
    class NoGateway(Config):
        gateway_arn = None

    _, policy = deploy_agent.runtime_role_policies(NoGateway, STATE)
    assert "gateway" not in json.dumps(policy).lower()


AGENT_PARAMETERS = ("gateway-arn", "cognito-user-pool-id", "cognito-app-client-id")


def agent_ssm_config(responses):
    """Build the agent's SSMConfig; responses maps parameter suffix -> value, or an error code."""
    session = FakeSession("ssm", "sts")
    identity(session)
    ssm = session.stub("ssm")
    for suffix in AGENT_PARAMETERS:
        name = f"{deploy_agent.SSM_PREFIX}/{suffix}"
        value = responses[suffix]
        if value in ("ParameterNotFound", "AccessDeniedException", "ThrottlingException"):
            ssm.add_client_error("get_parameter", service_error_code=value, expected_params={"Name": name})
            if value != "ParameterNotFound":
                break  # the read error stops the lookup
        else:
            ssm_value(ssm, name, value)
    return session, lambda: deploy_agent.SSMConfig(session)


@pytest.mark.parametrize("failing", AGENT_PARAMETERS)
@pytest.mark.parametrize("code", ["AccessDeniedException", "ThrottlingException"])
def test_agent_config_fails_on_a_denied_or_failed_read(failing, code):
    present = {"gateway-arn": Config.gateway_arn, "cognito-user-pool-id": "pool", "cognito-app-client-id": "client"}
    session, load = agent_ssm_config({**present, failing: code})
    with pytest.raises(ClientError, match=code):
        load()
    session.assert_all_used()


def test_agent_config_treats_only_missing_parameters_as_not_configured():
    session, load = agent_ssm_config(dict.fromkeys(AGENT_PARAMETERS, "ParameterNotFound"))
    config = load()
    session.assert_all_used()
    assert config.gateway_arn is None and config.cognito_user_pool_id is None and config.cognito_app_client_id is None


def test_agent_config_refuses_half_a_cognito_configuration():
    _session, load = agent_ssm_config(
        {
            "gateway-arn": Config.gateway_arn,
            "cognito-user-pool-id": "pool",
            "cognito-app-client-id": "ParameterNotFound",
        }
    )
    with pytest.raises(SystemExit, match="Only one of"):
        load()


# ── Whole deploy -> cleanup flows with stubbed clients ───────────────────────


def ssm_value(stub, name, value):
    stub.add_response("get_parameter", {"Parameter": {"Name": name, "Value": value}}, {"Name": name})


def run_flow(module, tmp_path, monkeypatch, *, config_parameters, session_services):
    """Run module.main() against stubbed clients; return (session, receipt path)."""
    monkeypatch.setattr(rt.time, "sleep", lambda _: None)
    monkeypatch.setattr(module, "HERE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["deploy", "--yes"])

    @contextlib.contextmanager
    def fake_package(**_):
        zip_path = tmp_path / "code.zip"
        zip_path.write_bytes(b"zip")
        yield zip_path

    monkeypatch.setattr(module.runtime_utils, "build_package", fake_package)
    session = FakeSession(*session_services)
    monkeypatch.setattr(module.boto3, "Session", lambda: session)
    ssm, sts, iam, s3, control = (session.stub(n) for n in ("ssm", "sts", "iam", "s3", "bedrock-agentcore-control"))

    sts.add_response(
        "get_caller_identity", {"UserId": "u", "Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/u"}
    )
    for name, value in config_parameters.items():
        if value is None:
            ssm.add_client_error(
                "get_parameter", service_error_code="ParameterNotFound", expected_params={"Name": name}
            )
        else:
            ssm_value(ssm, name, value)
    return session, ssm, iam, s3, control


def stub_deploy_calls(module, session, ssm, iam, s3, control, *, runtime_id_parameter, runtime_name, stored, protocol):
    ssm.add_client_error(
        "get_parameter", service_error_code="ParameterNotFound", expected_params={"Name": runtime_id_parameter}
    )
    control.add_response("list_agent_runtimes", {"agentRuntimes": []})
    role_arn = f"arn:aws:iam::{ACCOUNT}:role/{module.ROLE_NAME}"
    iam.add_client_error("get_role", service_error_code="NoSuchEntity", http_status_code=404)
    iam.add_response(
        "create_role",
        {"Role": {"Path": "/", "RoleName": module.ROLE_NAME, "RoleId": ROLE_ID, "Arn": role_arn, "CreateDate": NOW}},
        {"RoleName": module.ROLE_NAME, "AssumeRolePolicyDocument": ANY, "Description": ANY},
    )
    iam.add_response(
        "put_role_policy", {}, {"RoleName": module.ROLE_NAME, "PolicyName": module.POLICY_NAME, "PolicyDocument": ANY}
    )
    s3.add_response("create_bucket", {}, {"Bucket": ANY, "CreateBucketConfiguration": ANY})
    s3.add_response(
        "put_public_access_block",
        {},
        {"Bucket": ANY, "ExpectedBucketOwner": ACCOUNT, "PublicAccessBlockConfiguration": ANY},
    )
    s3.add_response("put_bucket_tagging", {}, {"Bucket": ANY, "ExpectedBucketOwner": ACCOUNT, "Tagging": ANY})
    s3.add_response(
        "put_object",
        {"ETag": '"etag"'},
        {"Bucket": ANY, "Key": f"{runtime_name}/code.zip", "Body": ANY, "ExpectedBucketOwner": ACCOUNT},
    )
    runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/{runtime_name}-AbCdEfGhIj"
    create_params = {
        "agentRuntimeName": runtime_name,
        "agentRuntimeArtifact": ANY,
        "roleArn": role_arn,
        "networkConfiguration": {"networkMode": "PUBLIC"},
        "description": ANY,
        "environmentVariables": ANY,
        "authorizerConfiguration": ANY,
        "clientToken": ANY,
    }
    if protocol:
        create_params["protocolConfiguration"] = {"serverProtocol": protocol}
    if module is deploy_agent:
        create_params["requestHeaderConfiguration"] = {"requestHeaderAllowlist": ["Authorization"]}
    runtime_id = f"{runtime_name}-AbCdEfGhIj"
    control.add_response(
        "create_agent_runtime",
        {
            "agentRuntimeArn": runtime_arn,
            "agentRuntimeId": runtime_id,
            "agentRuntimeVersion": "1",
            "createdAt": NOW,
            "status": "CREATING",
            "workloadIdentityDetails": {"workloadIdentityArn": "arn:aws:bedrock-agentcore:us-west-2:111122223333:x"},
        },
        create_params,
    )
    control.add_response(
        "get_agent_runtime",
        runtime_response(
            agentRuntimeArn=runtime_arn, agentRuntimeId=runtime_id, agentRuntimeName=runtime_name, roleArn=role_arn
        ),
        {"agentRuntimeId": runtime_id},
    )
    control.add_response(
        "list_agent_runtime_endpoints",
        {
            "runtimeEndpoints": [
                {
                    "name": "DEFAULT",
                    "id": "e1",
                    "agentRuntimeEndpointArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:e",
                    "agentRuntimeArn": runtime_arn,
                    "status": "READY",
                    "createdAt": NOW,
                    "lastUpdatedAt": NOW,
                }
            ]
        },
        {"agentRuntimeId": runtime_id},
    )
    for name, value in stored(runtime_arn, runtime_id).items():
        ssm.add_response(
            "put_parameter", {}, {"Name": name, "Value": value, "Description": ANY, "Type": "String", "Overwrite": True}
        )
    return runtime_arn, runtime_id, role_arn


def stub_cleanup_calls(
    module, session, ssm, iam, s3, control, *, runtime_name, runtime_arn, runtime_id, role_arn, deployment_id
):
    session.stub("sts").add_response(
        "get_caller_identity", {"UserId": "u", "Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/u"}
    )
    control.add_response(
        "get_agent_runtime",
        runtime_response(
            agentRuntimeArn=runtime_arn, agentRuntimeId=runtime_id, agentRuntimeName=runtime_name, roleArn=role_arn
        ),
        {"agentRuntimeId": runtime_id},
    )
    control.add_response(
        "delete_agent_runtime", {"status": "DELETING", "agentRuntimeId": runtime_id}, {"agentRuntimeId": runtime_id}
    )
    control.add_client_error("get_agent_runtime", service_error_code="ResourceNotFoundException", http_status_code=404)
    s3.add_response(
        "get_bucket_tagging",
        {"TagSet": [{"Key": rt.BUCKET_TAG_KEY, "Value": deployment_id}]},
        {"Bucket": ANY, "ExpectedBucketOwner": ACCOUNT},
    )


@pytest.mark.parametrize("which", ["mcp", "agent"])
def test_deploy_then_cleanup_flow(which, tmp_path, monkeypatch):
    module = deploy_mcp if which == "mcp" else deploy_agent
    prefix = "/app/lakehouse-agent"
    if which == "mcp":
        config = {
            f"{prefix}/s3-bucket-name": "data-bucket",
            f"{prefix}/database-name": "db",
            f"{prefix}/catalog-name": None,
            f"{prefix}/cognito-user-pool-arn": f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/{REGION}_Pool",
            f"{prefix}/cognito-m2m-client-id": "m2mclient",
        }
        runtime_id_parameter, protocol = f"{prefix}/mcp-server-runtime-id", "MCP"
        names = ("mcp-server-runtime-arn", "mcp-server-runtime-id")
    else:
        config = {
            f"{prefix}/gateway-arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/gw-1",
            f"{prefix}/cognito-user-pool-id": f"{REGION}_Pool",
            f"{prefix}/cognito-app-client-id": "appclient",
        }
        runtime_id_parameter, protocol = f"{prefix}/agent-runtime-id", None
        names = ("agent-runtime-arn", "agent-runtime-id", "agent-name")

    def stored(arn, runtime_id):
        values = {"arn": arn, "id": runtime_id, "name": module.RUNTIME_NAME}
        kinds = ["arn", "id", "name"] if which == "agent" else ["arn", "id"]
        return {f"{prefix}/{n}": values[k] for n, k in zip(names, kinds, strict=True)}

    session, ssm, iam, s3, control = run_flow(
        module,
        tmp_path,
        monkeypatch,
        config_parameters=config,
        session_services=("ssm", "sts", "iam", "s3", "bedrock-agentcore-control"),
    )
    arn, runtime_id, role_arn = stub_deploy_calls(
        module,
        session,
        ssm,
        iam,
        s3,
        control,
        runtime_id_parameter=runtime_id_parameter,
        runtime_name=module.RUNTIME_NAME,
        stored=stored,
        protocol=protocol,
    )
    module.main()
    session.assert_all_used()

    receipt_path = tmp_path / "deployment_receipt.json"
    saved = json.loads(receipt_path.read_text())
    assert not (tmp_path / "deployment_receipt.lock").exists()
    assert "pending" not in saved
    assert saved["role_id"] == ROLE_ID and saved["runtime_id"] == runtime_id
    assert saved["ssm"] == stored(arn, runtime_id)

    # The receipt written by deploy is enough for cleanup to delete exactly those resources.
    stub_cleanup_calls(
        module,
        session,
        ssm,
        iam,
        s3,
        control,
        runtime_name=module.RUNTIME_NAME,
        runtime_arn=arn,
        runtime_id=runtime_id,
        role_arn=role_arn,
        deployment_id=saved["deployment_id"],
    )
    s3.add_response(
        "delete_object", {}, {"Bucket": ANY, "Key": f"{module.RUNTIME_NAME}/code.zip", "ExpectedBucketOwner": ACCOUNT}
    )
    s3.add_response("delete_bucket", {}, {"Bucket": ANY, "ExpectedBucketOwner": ACCOUNT})
    for name, value in stored(arn, runtime_id).items():
        ssm_value(ssm, name, value)
        ssm.add_response("delete_parameter", {}, {"Name": name})
    iam.add_response(
        "get_role",
        {"Role": {"Path": "/", "RoleName": module.ROLE_NAME, "RoleId": ROLE_ID, "Arn": role_arn, "CreateDate": NOW}},
        {"RoleName": module.ROLE_NAME},
    )
    iam.add_response("list_role_policies", {"PolicyNames": [module.POLICY_NAME]}, {"RoleName": module.ROLE_NAME})
    iam.add_response("list_attached_role_policies", {"AttachedPolicies": []}, {"RoleName": module.ROLE_NAME})
    iam.add_response("delete_role_policy", {}, {"RoleName": module.ROLE_NAME, "PolicyName": module.POLICY_NAME})
    iam.add_response("delete_role", {}, {"RoleName": module.ROLE_NAME})
    cleanup = cleanup_mcp if which == "mcp" else cleanup_agent
    assert cleanup.ROLE_NAME == module.ROLE_NAME and set(saved["ssm"]) == cleanup.SSM_NAMES
    rt.cleanup_deployment(
        lambda: session, rt.Receipt(tmp_path), role_name=cleanup.ROLE_NAME, ssm_names=cleanup.SSM_NAMES
    )
    session.assert_all_used()
    assert not receipt_path.exists()
