#!/usr/bin/env python3
"""
Unit test for the deploy safety checks: runtime stack ownership and the runtime and
gateway IAM role policies. Runs fully offline (no AWS calls) using small in-memory
fakes for the CloudFormation, AgentCore control, IAM and SSM clients, so it can be
executed in CI or on a laptop without credentials:
    python test/test_deploy_safety.py
Covers:
  - runtime stacks (deployment/agentcore_cli_deploy.py): a same-name stack or runtime
    this sample did not create is refused; only "stack does not exist" counts as no
    stack; destroy leaves an unowned stack in place; a fresh deploy records its StackId
  - runtime roles (deployment/2-lakehouse-tenant-roles-setup/setup_runtime_roles.py):
    the trust policy accepts only AgentCore in this account and Region; no ECR grants;
    logs only on the runtime log groups; the agent's X-Ray grant is the 4 actions it uses
  - gateway roles (5a-gateway-setup/create_gateway.py, 5b-obo-gateway-setup/04_create_obo_gateway.py):
    the same trust condition
  - the agent role may call only the gateway named in /app/lakehouse-agent/gateway-arn,
    and setup stops when that parameter is missing
Exit code 0 when every check passes, 1 otherwise.
"""

import contextlib
import importlib.util
import io
import json
import sys
import traceback
import types
from pathlib import Path

# Make the project root importable so `utils` resolves when run from anywhere.
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import boto3
import botocore.client
from botocore.exceptions import ClientError


class NoAWSError(Exception):
    """Raised if anything in this test tries to reach AWS."""


def _no_aws(*args, **kwargs):
    raise NoAWSError("this test must not call AWS")


# No-AWS guard: any real boto3 or botocore call raises instead of reaching AWS.
boto3.client = _no_aws
boto3.Session = _no_aws
botocore.client.BaseClient._make_api_call = _no_aws

REGION = "us-east-1"
ACCOUNT = "111122223333"
SSM_PREFIX = "/app/lakehouse-agent/"
SOURCE_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:*"
GATEWAY_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/lakehouse-gateway-abc123"
RUNTIME_LOG_GROUPS = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/bedrock-agentcore/runtimes/"
AGENT_XRAY = {"xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"}
ROLE_INPUTS = {
    "s3-bucket-name": "lakehouse-111122223333-test",
    "opensearch-collection-arn": f"arn:aws:aoss:{REGION}:{ACCOUNT}:collection/test",
    "gateway-arn": GATEWAY_ARN,
}


def load(rel, name):
    """Import a sample script by path (some file names start with a digit)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(module)
    return module


def as_list(value):
    return value if isinstance(value, list) else [value]


def no_stack_error(stack_name):
    message = f"Stack with id {stack_name} does not exist"
    return ClientError({"Error": {"Code": "ValidationError", "Message": message}}, "DescribeStacks")


class _Exceptions:
    """Mimics the exception classes boto3 clients expose as client.exceptions.*."""

    ClientError = ClientError

    class EntityAlreadyExistsException(Exception):
        pass

    class NoSuchEntityException(Exception):
        pass

    class ParameterNotFound(Exception):
        pass


class FakeSSM:
    """Minimal in-memory stand-in for a boto3 SSM client (no AWS)."""

    def __init__(self, params=None):
        self.exceptions = _Exceptions
        self.params = dict(params or {})
        self.puts = []

    def get_parameter(self, Name, **kwargs):
        if Name not in self.params:
            raise _Exceptions.ParameterNotFound(Name)
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def put_parameter(self, Name, Value, Type, Overwrite=False):
        self.puts.append((Name, Value))
        self.params[Name] = Value

    def delete_parameter(self, Name):
        self.params.pop(Name, None)


class FakeCloudFormation:
    """describe_stacks answers with one stack, or "does not exist" (or a given error)."""

    def __init__(self, stack_id=None, error=None):
        self.exceptions = _Exceptions
        self.stack_id = stack_id
        self.error = error
        self.calls = []

    def describe_stacks(self, StackName):
        self.calls.append(("describe_stacks", StackName))
        if self.error is not None:
            raise self.error
        if self.stack_id is None:
            raise no_stack_error(StackName)
        return {"Stacks": [{"StackName": StackName, "StackId": self.stack_id, "StackStatus": "CREATE_COMPLETE"}]}

    def delete_stack(self, StackName):
        self.calls.append(("delete_stack", StackName))


class FakeAgentCoreControl:
    """list_agent_runtimes answers with the given runtime names (one page)."""

    def __init__(self, runtime_names=()):
        self.runtime_names = list(runtime_names)

    def list_agent_runtimes(self, **kwargs):
        return {"agentRuntimes": [{"agentRuntimeName": n} for n in self.runtime_names]}


class FakeIAM:
    """Records the trust and inline policies a setup script would write (no AWS)."""

    def __init__(self):
        self.exceptions = _Exceptions
        self.trust = {}
        self.inline = {}
        self.writes = []

    def create_role(self, RoleName, AssumeRolePolicyDocument, **kwargs):
        self.writes.append(("create_role", RoleName))
        self.trust[RoleName] = json.loads(AssumeRolePolicyDocument)
        role = {
            "RoleName": RoleName,
            "RoleId": f"AROA{len(self.trust):04d}",
            "Arn": f"arn:aws:iam::{ACCOUNT}:role/{RoleName}",
        }
        return {"Role": role}

    def put_role_policy(self, RoleName, PolicyName, PolicyDocument):
        self.writes.append(("put_role_policy", RoleName))
        self.inline[RoleName] = json.loads(PolicyDocument)

    def statements(self, role_name):
        return as_list(self.inline.get(role_name, {}).get("Statement", []))


class FakeAws:
    """Stands in for agentcore_cli_deploy.AwsContext."""

    def __init__(self, cfn, ssm, control=None):
        self.region, self.account_id, self.ssm = REGION, ACCOUNT, ssm
        self._clients = {"cloudformation": cfn, "bedrock-agentcore-control": control or FakeAgentCoreControl()}

    def client(self, name):
        return self._clients[name]


class FakeSession:
    """Stands in for boto3.Session() in agentcore_cli_deploy.destroy."""

    region_name = REGION

    def __init__(self, cfn, ssm):
        self._clients = {"cloudformation": cfn, "ssm": ssm}

    def client(self, name, region_name=None):
        return self._clients[name]


_failures = []
_checks = 0


def check(name, condition):
    global _checks
    _checks += 1
    print(f"{'PASS' if condition else 'FAIL'}  {name}")
    if not condition:
        _failures.append(name)


def quiet(fn, *args, **kwargs):
    """Call fn with its printed output captured. Returns (result, exit code or None, output)."""
    buffer = io.StringIO()
    result, code = None, None
    with contextlib.redirect_stdout(buffer):
        try:
            result = fn(*args, **kwargs)
        except SystemExit as stop:
            code = stop.code
    return result, code, buffer.getvalue()


def deploy_module():
    return load("deployment/agentcore_cli_deploy.py", "agentcore_cli_deploy")


def stack_record(stack_name):
    return f"{SSM_PREFIX}stack-ids/{stack_name}"


def trust_ok(document):
    """Every statement allows only AgentCore acting for this account and Region."""
    statements = as_list(document.get("Statement", []))
    return bool(statements) and all(
        s.get("Condition", {}).get("StringEquals", {}).get("aws:SourceAccount") == ACCOUNT
        and s.get("Condition", {}).get("ArnLike", {}).get("aws:SourceArn") == SOURCE_ARN
        for s in statements
    )


def create_runtime_roles(params=None):
    """Run setup_runtime_roles.py's create for all three roles against fakes."""
    module = load("deployment/2-lakehouse-tenant-roles-setup/setup_runtime_roles.py", "setup_runtime_roles")
    module.boto3 = types.SimpleNamespace(Session=lambda: types.SimpleNamespace(region_name=REGION), client=_no_aws)
    if params is None:
        params = {f"{SSM_PREFIX}{key}": value for key, value in ROLE_INPUTS.items()}
    iam, ssm = FakeIAM(), FakeSSM(params)
    roles = module.RuntimeRoles(account_id=ACCOUNT, iam_client=iam, ssm_client=ssm)
    _, code, output = quiet(roles.create, list(module.ROLES))
    names = [spec["name"] for spec in module.ROLES.values()]
    return iam, code, output, names


def test_no_aws_guard():
    try:
        boto3.client("cloudformation")
        reached = True
    except NoAWSError:
        reached = False
    check("guard: a real boto3 client cannot be created", not reached)


def test_stack_refusals():
    m = deploy_module()
    project = m.Project("lakehouse-agent")
    name = project.stack_name()
    aws = FakeAws(FakeCloudFormation(stack_id="arn:stack/someone-else"), FakeSSM())
    _, code, output = quiet(m.check_stack_ownership, project, aws)
    check(
        "stack: a same-name stack with no ownership record is refused", code == 1 and "no matching ownership" in output
    )
    check("stack: the refusal writes no record", aws.ssm.puts == [])
    control = FakeAgentCoreControl([project.deployed_runtime_name()])
    aws = FakeAws(FakeCloudFormation(stack_id=None), FakeSSM(), control)
    _, code, output = quiet(m.check_stack_ownership, project, aws)
    check("stack: a same-name runtime outside any stack is refused", code == 1 and "already exists" in output)
    own = "arn:stack/ours"
    aws = FakeAws(FakeCloudFormation(stack_id=own), FakeSSM({stack_record(name): own}))
    result, code, _ = quiet(m.check_stack_ownership, project, aws)
    check("stack: this sample's own stack is accepted", code is None and result == own)


def test_only_does_not_exist_means_no_stack():
    m = deploy_module()
    name = m.Project("lakehouse-agent").stack_name()
    check(
        "no stack: ValidationError 'does not exist' means no stack",
        m.current_stack_id(FakeCloudFormation(), name) is None,
    )
    errors = {
        "AccessDenied": ClientError({"Error": {"Code": "AccessDenied", "Message": "not allowed"}}, "DescribeStacks"),
        "another ValidationError": ClientError(
            {"Error": {"Code": "ValidationError", "Message": "bad name"}}, "DescribeStacks"
        ),
    }
    for label, error in errors.items():
        try:
            m.current_stack_id(FakeCloudFormation(error=error), name)
            raised = False
        except ClientError:
            raised = True
        check(f"no stack: {label} is raised, not read as no stack", raised)


def test_destroy_leaves_unowned_stack():
    m = deploy_module()
    project = m.Project("lakehouse-agent")
    cfn = FakeCloudFormation(stack_id="arn:stack/someone-else")
    code, stop, output = quiet(m.destroy, project, True, session=FakeSession(cfn, FakeSSM()))
    check("destroy: an unowned stack returns 3 (left in place)", stop is None and code == 3)
    check("destroy: the unowned stack is not deleted", ("delete_stack", project.stack_name()) not in cfn.calls)
    check("destroy: the message gives the manual delete command", "aws cloudformation delete-stack" in output)


def test_fresh_deploy_records_stack():
    m = deploy_module()
    project = m.Project("lakehouse-agent")
    cfn, ssm = FakeCloudFormation(stack_id=None), FakeSSM()
    aws = FakeAws(cfn, ssm)
    before, code, _ = quiet(m.check_stack_ownership, project, aws)
    check("fresh deploy: no stack and no runtime is accepted", code is None and before is None)
    cfn.stack_id = "arn:stack/new"  # the CLI deploy created the stack
    quiet(m.record_new_stack, project, aws, before)
    check(
        "fresh deploy: exactly one StackId record is written",
        ssm.puts == [(stack_record(project.stack_name()), "arn:stack/new")],
    )
    ssm.puts.clear()
    quiet(m.record_new_stack, project, aws, "arn:stack/new")
    check("re-deploy: an existing stack writes no new record", ssm.puts == [])


def test_runtime_role_policies():
    iam, code, _, names = create_runtime_roles()
    check("runtime roles: create completes for all three roles", code is None and all(n in iam.inline for n in names))
    for role in names:
        check(
            f"runtime roles: {role} trust allows only AgentCore in this account and Region",
            trust_ok(iam.trust.get(role, {})),
        )
    actions = [a for role in names for s in iam.statements(role) for a in as_list(s.get("Action", []))]
    check("runtime roles: no ECR actions", bool(actions) and not any(a.lower().startswith("ecr:") for a in actions))
    logs_ok = True
    for role in names:
        for s in iam.statements(role):
            log_actions = [a for a in as_list(s.get("Action", [])) if a.startswith("logs:")]
            if not log_actions:
                continue
            resources = as_list(s.get("Resource", []))
            if log_actions == ["logs:DescribeLogGroups"]:  # a list call; it cannot be scoped to one group
                logs_ok &= resources == [f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:*"]
            else:
                logs_ok &= all(r.startswith(RUNTIME_LOG_GROUPS) for r in resources)
    check("runtime roles: logs only on the runtime log groups", logs_ok)
    agent = next((n for n in names if n.endswith("lakehouse-agent")), None)
    xray = {a for s in iam.statements(agent) for a in as_list(s.get("Action", [])) if a.startswith("xray:")}
    check("agent role: X-Ray is exactly the 4 actions it uses", xray == AGENT_XRAY)


def test_agent_gateway_grant():
    iam, code, _, names = create_runtime_roles()
    agent = next(n for n in names if n.endswith("lakehouse-agent"))
    grants = [s for s in iam.statements(agent) if "bedrock-agentcore:InvokeGateway" in as_list(s.get("Action", []))]
    check(
        "agent role: the gateway grant is exactly the gateway-arn value",
        len(grants) == 1 and as_list(grants[0].get("Resource")) == [GATEWAY_ARN],
    )
    resources = [r for s in iam.statements(agent) for r in as_list(s.get("Resource", []))]
    check(
        "agent role: no wildcard gateway resource",
        not any("gateway/*" in r or r.endswith(":gateway/") for r in resources),
    )
    params = {f"{SSM_PREFIX}{k}": v for k, v in ROLE_INPUTS.items() if k != "gateway-arn"}
    iam, code, output, _ = create_runtime_roles(params)
    check("agent role: a missing gateway-arn stops setup", code == 1 and "gateway-arn" in output)
    check("agent role: a missing gateway-arn makes no IAM write", iam.writes == [])


def test_gateway_role_trust():
    config = types.SimpleNamespace(region=REGION, account_id=ACCOUNT, ssm=FakeSSM())
    m5a = load("deployment/5a-gateway-setup/create_gateway.py", "create_gateway")
    iam = FakeIAM()
    m5a.boto3 = types.SimpleNamespace(client=lambda name, **kwargs: iam if name == "iam" else _no_aws())
    setup = m5a.GatewaySetup.__new__(m5a.GatewaySetup)
    setup.config = config
    quiet(setup.create_gateway_role, "lakehouse-gateway")
    check(
        "claims gateway role: trust allows only AgentCore in this account and Region",
        trust_ok(next(iter(iam.trust.values()), {})),
    )
    m5b = load("deployment/5b-obo-gateway-setup/04_create_obo_gateway.py", "create_obo_gateway")
    iam = FakeIAM()
    m5b.boto3 = types.SimpleNamespace(client=lambda name, **kwargs: iam if name == "iam" else _no_aws())
    config.ssm = FakeSSM()
    quiet(m5b.create_obo_gateway_role, config)
    check(
        "notes gateway role: trust allows only AgentCore in this account and Region",
        trust_ok(next(iter(iam.trust.values()), {})),
    )


def test_dockerfile_guards():
    """A leftover Dockerfile stops the deploy before anything runs; a CLI switch to Container stops it before deploy."""
    import tempfile

    m = deploy_module()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "agentcore").mkdir()
        spec = {"runtimes": [{"name": "lakehouse_mcp_server", "build": "CodeZip", "codeLocation": "./"}]}
        project = m.Project("lakehouse-mcp")
        project.root, project.config_path = root, root / "agentcore" / "agentcore.json"
        project.config_path.write_text(json.dumps(spec))
        _, clean_code, _ = quiet(m.check_no_leftover_dockerfile, project)
        (root / "Dockerfile").write_text("FROM scratch\n")
        _, code, output = quiet(m.check_no_leftover_dockerfile, project)
        check(
            "dockerfile: a leftover Dockerfile in the code folder is refused (and no Dockerfile passes)",
            clean_code is None and code == 1 and "left over" in output and "Dockerfile" in output,
        )
        _, zip_code, _ = quiet(m.check_still_codezip, project)
        spec["runtimes"][0]["build"] = "Container"
        project.config_path.write_text(json.dumps(spec))
        _, code, output = quiet(m.check_still_codezip, project)
        check(
            'dockerfile: a build switched to "Container" stops before deploy (and "CodeZip" passes)',
            zip_code is None and code == 1 and '"Container"' in output,
        )


def run(test):
    """Run one group of checks; a crash fails the group instead of stopping the run."""
    try:
        test()
    except Exception as err:
        check(f"{test.__name__}: ran without an error ({type(err).__name__}: {err})", False)
        traceback.print_exc(limit=1)


def main():
    for test in (
        test_no_aws_guard,
        test_stack_refusals,
        test_only_does_not_exist_means_no_stack,
        test_destroy_leaves_unowned_stack,
        test_fresh_deploy_records_stack,
        test_runtime_role_policies,
        test_agent_gateway_grant,
        test_gateway_role_trust,
        test_dockerfile_guards,
    ):
        run(test)
    print(f"\n{_checks} checks, {len(_failures)} failed")
    for name in _failures:
        print(f"   ❌ {name}")
    return 1 if _failures else 0


if __name__ == "__main__":
    sys.exit(main())
