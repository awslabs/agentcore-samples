"""Provision and remove the sample's Cognito machine-to-machine token issuer."""

import base64
import io
import json
import ssl
import time
import zipfile
from collections.abc import Callable
from http.client import HTTPSConnection
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlencode
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.httpsession import get_cert_path
from cognito_claims import CLAIMS

RESOURCE_SERVER = "ebd-registry"
SCOPE = f"{RESOURCE_SERVER}/discover"
LOG_POLICY = "SampleLambdaLogs"
SDK_CONFIG = Config(retries={"mode": "adaptive"})
T = TypeVar("T")


def wait_for(check: Callable[[], T | None], description: str, timeout: float) -> T:
    """Poll until a step that depends on AWS propagation returns a result."""
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out waiting for {description}")
        time.sleep(3)


def create_cognito(
    session: boto3.Session,
    state: dict[str, Any],
    save: Callable[[], None],
    timeout: float,
) -> tuple[str, list[str]]:
    """Create the issuer and record each resource for cleanup as it is created."""
    cognito = session.client("cognito-idp", config=SDK_CONFIG)
    iam = session.client("iam", config=SDK_CONFIG)
    logs = session.client("logs", config=SDK_CONFIG)
    functions = session.client("lambda", config=SDK_CONFIG)
    name = f"agent-registry-ebd-{uuid4().hex[:12]}"
    pool_settings = {
        "UserPoolTier": "ESSENTIALS",
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
        "DeletionProtection": "INACTIVE",
    }
    pool = cognito.create_user_pool(PoolName=name, **pool_settings)["UserPool"]
    pool_id = pool["Id"]
    state["poolId"] = pool_id
    save()
    _, partition, _, region, account, _ = pool["Arn"].split(":", 5)

    cognito.create_resource_server(
        UserPoolId=pool_id,
        Identifier=RESOURCE_SERVER,
        Name="Agent Registry discovery",
        Scopes=[{"ScopeName": "discover", "ScopeDescription": "Discover sample records"}],
    )
    client_ids = {}
    for caller in CLAIMS:
        client = cognito.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName=f"ebd-{caller}",
            GenerateSecret=True,
            AllowedOAuthFlows=["client_credentials"],
            AllowedOAuthFlowsUserPoolClient=True,
            AllowedOAuthScopes=[SCOPE],
            ExplicitAuthFlows=[],
            SupportedIdentityProviders=["COGNITO"],
            AccessTokenValidity=5,
            TokenValidityUnits={"AccessToken": "minutes"},
        )["UserPoolClient"]
        client_ids[caller] = client["ClientId"]
    state["clientIds"] = client_ids
    save()

    role = iam.create_role(
        RoleName=name,
        AssumeRolePolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "lambda.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            }
        ),
    )["Role"]
    state["role"] = name
    save()

    log_group = f"/aws/lambda/{name}"
    logs.create_log_group(logGroupName=log_group)
    state["logGroup"] = log_group
    save()
    logs.put_retention_policy(logGroupName=log_group, retentionInDays=7)
    iam.put_role_policy(
        RoleName=name,
        PolicyName=LOG_POLICY,
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                        "Resource": f"arn:{partition}:logs:{region}:{account}:log-group:{log_group}:log-stream:*",
                    }
                ],
            }
        ),
    )

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.write(Path(__file__).with_name("cognito_claims.py"), "cognito_claims.py")

    def create_trigger() -> str | None:
        try:
            return functions.create_function(
                FunctionName=name,
                Runtime="python3.13",
                Role=role["Arn"],
                Handler="cognito_claims.lambda_handler",
                Code={"ZipFile": package.getvalue()},
                Environment={
                    "Variables": {
                        "EBD_CLIENT_CALLERS": json.dumps(
                            {client_id: caller for caller, client_id in client_ids.items()}
                        )
                    }
                },
                Timeout=8,
            )["FunctionArn"]
        except ClientError as error:
            details = error.response["Error"]
            if (
                details["Code"] != "InvalidParameterValueException"
                or "cannot be assumed" not in details["Message"].lower()
            ):
                raise
            return None

    function_arn = wait_for(create_trigger, "Lambda to assume its execution role", timeout)
    state["function"] = name
    save()
    functions.get_waiter("function_active_v2").wait(
        FunctionName=name, WaiterConfig={"Delay": 3, "MaxAttempts": max(1, int(timeout / 3))}
    )
    functions.add_permission(
        FunctionName=name,
        StatementId="Cognito",
        Action="lambda:InvokeFunction",
        Principal="cognito-idp.amazonaws.com",
        SourceArn=pool["Arn"],
        SourceAccount=account,
    )
    cognito.update_user_pool(
        UserPoolId=pool_id,
        LambdaConfig={"PreTokenGenerationConfig": {"LambdaVersion": "V3_0", "LambdaArn": function_arn}},
        **pool_settings,
    )
    cognito.create_user_pool_domain(UserPoolId=pool_id, Domain=name)
    state["domain"] = name
    save()
    wait_for(
        lambda: cognito.describe_user_pool_domain(Domain=name)["DomainDescription"].get("Status") == "ACTIVE",
        "the Cognito domain",
        timeout,
    )
    suffix = "amazonaws.com.cn" if partition == "aws-cn" else "amazonaws.com"
    issuer = f"https://cognito-idp.{region}.{suffix}/{pool_id}"
    return f"{issuer}/.well-known/openid-configuration", list(client_ids.values())


def get_access_token(session: boto3.Session, state: dict[str, Any], caller: str, timeout: float) -> str:
    """Fetch a short-lived access token without writing the client secret or token to disk."""
    cognito = session.client("cognito-idp", config=SDK_CONFIG)
    client_id = state["clientIds"][caller]
    client = cognito.describe_user_pool_client(UserPoolId=state["poolId"], ClientId=client_id)["UserPoolClient"]
    credentials = base64.b64encode(f"{client_id}:{client['ClientSecret']}".encode()).decode()
    region = session.region_name
    suffix = "amazoncognito.com.cn" if region.startswith("cn-") else "amazoncognito.com"
    host = f"{state['domain']}.auth.{region}.{suffix}"
    context = ssl.create_default_context(cafile=get_cert_path(True))
    form = urlencode({"grant_type": "client_credentials", "scope": SCOPE})
    headers = {"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"}

    def request_token() -> str | None:
        connection = HTTPSConnection(host, context=context, timeout=12)
        try:
            connection.request("POST", "/oauth2/token", body=form, headers=headers)
            response = connection.getresponse()
            if response.status == 200:
                return json.load(response)["access_token"]
            if response.status not in {400, 401, 429, 500, 502, 503, 504}:
                raise RuntimeError(f"Cognito token request returned HTTP {response.status}")
            return None
        except ssl.SSLError:
            raise
        except OSError:
            return None
        finally:
            connection.close()

    return wait_for(request_token, f"a Cognito access token for {caller}", timeout)


def delete_cognito(session: boto3.Session, state: dict[str, Any], timeout: float) -> None:
    """Delete the resources recorded during Cognito setup, including after partial setup."""
    cognito = session.client("cognito-idp", config=SDK_CONFIG)

    def delete(operation: Callable[..., Any], **kwargs: str) -> None:
        try:
            operation(**kwargs)
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"ResourceNotFoundException", "NoSuchEntity"}:
                raise

    if domain := state.get("domain"):
        delete(cognito.delete_user_pool_domain, UserPoolId=state["poolId"], Domain=domain)
        wait_for(
            lambda: (
                cognito.describe_user_pool_domain(Domain=domain).get("DomainDescription", {}).get("UserPoolId")
                != state["poolId"]
            ),
            "the Cognito domain to be removed",
            timeout,
        )
    if pool_id := state.get("poolId"):
        delete(cognito.delete_user_pool, UserPoolId=pool_id)
    if function := state.get("function"):
        delete(session.client("lambda", config=SDK_CONFIG).delete_function, FunctionName=function)
    if role := state.get("role"):
        iam = session.client("iam", config=SDK_CONFIG)
        delete(iam.delete_role_policy, RoleName=role, PolicyName=LOG_POLICY)
        delete(iam.delete_role, RoleName=role)
    if log_group := state.get("logGroup"):
        delete(session.client("logs", config=SDK_CONFIG).delete_log_group, logGroupName=log_group)
