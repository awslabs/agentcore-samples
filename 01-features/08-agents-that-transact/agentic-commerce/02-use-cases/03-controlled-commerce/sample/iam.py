"""Trust and permission documents for the sample's three IAM roles, plus the payment manager role that
only the optional Stripe helper (scripts/stripe_resources.py) creates.

Each function returns (trust, permissions, sources). `sources` maps every statement Sid to a short note:
the AWS documentation page it follows, or how the sample scopes it. Resource scopes end with the
separator that follows the project name (`ccsample-…`, `ccsample_…`), so one project's role never
matches another project's resources. `IamContext.fallback_scopes` switches to account-and-region
scopes if a resource ID does not start with the project name.
"""

from dataclasses import dataclass

from sample.names import Names

VERSION = "2012-10-17"
AGENTCORE = "bedrock-agentcore"
AGENTCORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"
LAMBDA_PRINCIPAL = "lambda.amazonaws.com"
# Statements allowed to use "Resource": "*" (X-Ray writes have no resource scope; PutMetricData has a namespace condition).
STAR_RESOURCE_SIDS = ("Traces", "Metrics")


@dataclass(frozen=True)
class IamContext:
    partition: str
    region: str
    account: str
    fallback_scopes: bool = False


def arn(ctx: IamContext, service: str, resource: str, *, regional: bool = True, account: bool = True) -> str:
    return ":".join(
        ["arn", ctx.partition, service, ctx.region if regional else "", ctx.account if account else "", resource]
    )


def _ac(ctx: IamContext, resource: str) -> str:
    return arn(ctx, AGENTCORE, resource)


def _stmt(sid: str, actions: list[str], resources, condition: dict | None = None) -> dict:
    s = {"Sid": sid, "Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        s["Condition"] = condition
    return s


def _doc(*statements) -> dict:
    return {"Version": VERSION, "Statement": list(statements)}


def _service_trust(sid: str, ctx: IamContext, principal: str, source_arn: str | None) -> dict:
    condition = {"StringEquals": {"aws:SourceAccount": ctx.account}}
    if source_arn:
        condition["ArnLike"] = {"aws:SourceArn": source_arn}
    return {
        "Sid": sid,
        "Effect": "Allow",
        "Principal": {"Service": principal},
        "Action": "sts:AssumeRole",
        "Condition": condition,
    }


def gateway_scope(names: Names, ctx: IamContext) -> str:
    return "gateway/*" if ctx.fallback_scopes else f"gateway/{names.gateway}-*"


def engine_scope(names: Names, ctx: IamContext) -> str:
    return "policy-engine/*" if ctx.fallback_scopes else f"policy-engine/{names.policy_engine}*"


def _wid(ctx: IamContext) -> str:
    return _ac(ctx, "workload-identity-directory/default")


def gateway_role(names: Names, ctx: IamContext):
    """`<project>-gateway`: invokes the tool Lambda and asks the policy engine."""
    trust = _doc(_service_trust("TrustAgentCoreGateway", ctx, AGENTCORE_PRINCIPAL, _ac(ctx, gateway_scope(names, ctx))))
    permissions = _doc(
        _stmt("InvokeTool", ["lambda:InvokeFunction"], [arn(ctx, "lambda", f"function:{names.lambda_function}")]),
        _stmt(
            "PolicyEvaluation",
            [
                f"{AGENTCORE}:GetPolicyEngine",
                f"{AGENTCORE}:CheckAuthorizePermissions",
                f"{AGENTCORE}:AuthorizeAction",
                f"{AGENTCORE}:PartiallyAuthorizeActions",
            ],
            [_ac(ctx, engine_scope(names, ctx)), _ac(ctx, gateway_scope(names, ctx))],
        ),
    )
    sources = {
        "TrustAgentCoreGateway": "AWS docs policy-permissions.html, gateway execution role trust; scoped to "
        "this project's gateways",
        "InvokeTool": "Scoped to this sample's tool Lambda",
        "PolicyEvaluation": "AWS docs policy-permissions.html; scoped to this project's policy engine and gateways",
    }
    return trust, permissions, sources


def tool_role(names: Names, ctx: IamContext, manager_arn: str):
    """`<project>-tool`: the Lambda creates payment intents on the configured manager, writes its own logs, the
    server-held carts and the spend counter. `manager_arn` is `payments.payment_manager_arn`."""
    trust = _doc(_service_trust("TrustLambda", ctx, LAMBDA_PRINCIPAL, None))
    log_group = arn(ctx, "logs", f"log-group:{names.lambda_log_group}")
    permissions = _doc(
        _stmt("CreateIntentOnly", [f"{AGENTCORE}:CreatePaymentIntent"], [manager_arn, f"{manager_arn}/*"]),
        _stmt("OwnLogs", ["logs:CreateLogStream", "logs:PutLogEvents"], [log_group, f"{log_group}:*"]),
        # Always present: turning the per-buyer limit on later needs no IAM change.
        _stmt("BuyerSpend", ["dynamodb:UpdateItem"], [arn(ctx, "dynamodb", f"table/{names.spend_table}")]),
        _stmt(
            "CartStore",
            ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"],
            [arn(ctx, "dynamodb", f"table/{names.cart_table}")],
        ),
    )
    sources = {
        "TrustLambda": "AWS Lambda docs, execution role trust, plus an aws:SourceAccount condition",
        "CreateIntentOnly": "Only CreatePaymentIntent, scoped to the configured manager ARN and its sub-resources",
        "OwnLogs": "AWS Lambda docs, execution role CloudWatch Logs permissions (setup pre-creates the log group)",
        "BuyerSpend": "Amazon DynamoDB docs, conditional UpdateItem; attached with the limit on or off",
        "CartStore": "Amazon DynamoDB docs, API actions for item reads and conditional writes (GetItem, PutItem, "
        "UpdateItem) on the one cart table",
    }
    return trust, permissions, sources


def payments_role(names, ctx: IamContext, provider_arn: str, secret_arn: str):
    """`<project>-payments`: the payment manager's service role (AWS docs payments-iam-roles.html).

    Used only by the optional Stripe helper, which creates its own manager. `names` has `payment_manager`;
    `secret_arn` is the helper's own Secrets Manager secret (source EXTERNAL)."""
    scope = "payment-manager/*" if ctx.fallback_scopes else f"payment-manager/{names.payment_manager}-*"
    trust = _doc(_service_trust("TrustPaymentManager", ctx, AGENTCORE_PRINCIPAL, _ac(ctx, scope)))
    wid = _wid(ctx)
    identities = f"{wid}/workload-identity/{names.payment_manager}-*"
    permissions = _doc(
        _stmt(
            "WorkloadIdentityManagement",
            [f"{AGENTCORE}:CreateWorkloadIdentity", f"{AGENTCORE}:DeleteWorkloadIdentity"],
            [wid, identities],
        ),
        _stmt("WorkloadIdentityAccess", [f"{AGENTCORE}:GetWorkloadAccessToken"], [wid, identities]),
        _stmt(
            "PaymentTokenBaseAccess",
            [f"{AGENTCORE}:GetResourcePaymentToken"],
            [_ac(ctx, "token-vault/default"), wid, identities],
        ),
        _stmt("PaymentTokenAccess", [f"{AGENTCORE}:GetResourcePaymentToken"], [provider_arn]),
        _stmt(
            "SecretsManagerAccess",
            ["secretsmanager:GetSecretValue"],
            [secret_arn],
            {"StringEquals": {"aws:ResourceAccount": ctx.account}},
        ),
        _stmt("WorkloadIdentityTagging", [f"{AGENTCORE}:TagResource"], [identities]),
    )
    sources = {
        "TrustPaymentManager": "AWS docs payments-iam-roles.html",
        "WorkloadIdentityManagement": "AWS docs payments-iam-roles.html, narrowed to the manager's identities "
        "<manager name>-*",
        "WorkloadIdentityAccess": "AWS docs payments-iam-roles.html",
        "PaymentTokenBaseAccess": "AWS docs payments-iam-roles.html",
        "PaymentTokenAccess": "AWS docs payments-iam-roles.html",
        "SecretsManagerAccess": "AWS docs payments-iam-roles.html; scoped to the one secret the manager reads",
        "WorkloadIdentityTagging": "Lets the helper tag the manager's workload identities; scoped to <manager name>-*",
    }
    return trust, permissions, sources


def model_resources(ctx: IamContext, model_id: str, routed_model_arns: list[str] | None = None) -> list[str]:
    """Inference profile plus the foundation models it routes to (from GetInferenceProfile), or one model.
    `routed_model_arns` is None for a foundation model ID. A list, even an empty one, means GetInferenceProfile
    found a profile, so the profile ARN is always included."""
    if routed_model_arns is not None:
        return [arn(ctx, "bedrock", f"inference-profile/{model_id}"), *routed_model_arns]
    return [arn(ctx, "bedrock", f"foundation-model/{model_id}", account=False)]


def agent_role(names: Names, ctx: IamContext, model_resources_: list[str]):
    """`<project>-agent`: the Runtime role, the only principal the Cedar permits name."""
    runtime_scope = "*" if ctx.fallback_scopes else f"runtime/{names.runtime}*"
    trust = _doc(_service_trust("TrustAgentCoreRuntime", ctx, AGENTCORE_PRINCIPAL, _ac(ctx, runtime_scope)))
    runtime_logs = arn(ctx, "logs", f"log-group:/aws/bedrock-agentcore/runtimes/{names.runtime}*")
    wid = _wid(ctx)
    permissions = _doc(
        _stmt("InvokeModel", ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], list(model_resources_)),
        _stmt("InvokeGateway", [f"{AGENTCORE}:InvokeGateway"], [_ac(ctx, gateway_scope(names, ctx))]),
        _stmt("RuntimeLogGroup", ["logs:DescribeLogStreams", "logs:CreateLogGroup"], [runtime_logs]),
        _stmt("RuntimeLogGroupList", ["logs:DescribeLogGroups"], [arn(ctx, "logs", "log-group:*")]),
        _stmt("RuntimeLogStreams", ["logs:CreateLogStream", "logs:PutLogEvents"], [f"{runtime_logs}:log-stream:*"]),
        _stmt(
            "Traces",
            ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"],
            "*",
        ),
        _stmt(
            "Metrics",
            ["cloudwatch:PutMetricData"],
            "*",
            {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
        ),
        _stmt(
            "WorkloadToken",
            [
                f"{AGENTCORE}:GetWorkloadAccessToken",
                f"{AGENTCORE}:GetWorkloadAccessTokenForJWT",
                f"{AGENTCORE}:GetWorkloadAccessTokenForUserId",
            ],
            [wid, f"{wid}/workload-identity/{names.runtime}-*"],
        ),
    )
    sources = {
        "TrustAgentCoreRuntime": "AWS docs runtime-permissions.html, narrowed to the Runtime name prefix",
        "InvokeModel": "AWS docs runtime-permissions.html, narrowed to the configured inference profile and the "
        "foundation models it routes to (Amazon Bedrock docs, inference profile prerequisites)",
        "InvokeGateway": "Scoped to this project's gateways",
        "RuntimeLogGroup": "AWS docs runtime-permissions.html, narrowed from runtimes/* to this Runtime's log groups",
        "RuntimeLogGroupList": "AWS docs runtime-permissions.html (DescribeLogGroups is an account-wide list call)",
        "RuntimeLogStreams": "AWS docs runtime-permissions.html, narrowed from runtimes/* to this Runtime's log groups",
        "Traces": "AWS docs runtime-permissions.html (X-Ray writes have no resource scope)",
        "Metrics": "AWS docs runtime-permissions.html (namespace condition)",
        "WorkloadToken": "AWS docs runtime-permissions.html (workload-identity/<agent name>-*)",
    }
    return trust, permissions, sources


def all_roles(names: Names, ctx: IamContext, *, manager_arn: str, model_resources_: list[str]) -> dict:
    """{role name: (trust, permissions, sources)} for the main path, in creation order."""
    return {
        names.gateway_role: gateway_role(names, ctx),
        names.agent_role: agent_role(names, ctx, model_resources_),
        names.tool_role: tool_role(names, ctx, manager_arn),
    }
