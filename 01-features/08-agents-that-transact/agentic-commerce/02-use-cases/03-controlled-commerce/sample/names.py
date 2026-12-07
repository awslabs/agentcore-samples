"""Every resource name the sample creates, derived from `project`, and the pattern each must match.

Name patterns for Policy, Gateway and Runtime come from the AgentCore service models
(`bedrock-agentcore-control` 2023-06-05). The others are the documented IAM, Lambda,
DynamoDB and CloudWatch Logs name rules. `validate()` checks them all, so a bad `project`
fails before any AWS call. The main path creates no payment resource: the payment manager and
connector come from config. The payment-resource patterns stay here for the optional Stripe
helper (scripts/stripe_resources.py), whose names object has the same `kinds()` method.
"""

import re
from dataclasses import dataclass, fields

from sample.errors import Fatal

# Logical names inside the AgentCore CLI project. The CLI derives physical names from them:
# gateway <project>-<target>-<gateway>, runtime and engine <project>_<target>_<name>.
CLI_TARGET = "default"
CLI_RUNTIME = "agent"
CLI_GATEWAY = "shop"
CLI_ENGINE = "engine"
GATEWAY_TARGET = "Commerce"

# Policy file stems after the numeric prefix (policies/<NN>_<stem>.cedar).
POLICY_STEMS = (
    "permit_search_catalog",
    "permit_add_to_cart",
    "permit_checkout",
    "forbid_item_not_allowed",
    "forbid_quantity_over_cap",
    "forbid_checkout_over_limit",
)

PATTERNS = {
    "payment_manager": r"^[a-zA-Z][a-zA-Z0-9]{0,47}$",
    "payment_connector": r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$",
    "credential_provider": r"^[a-zA-Z0-9\-_]{1,128}$",
    "policy_engine": r"^[A-Za-z][A-Za-z0-9_]{0,47}$",
    "policy": r"^[A-Za-z][A-Za-z0-9_]{0,47}$",
    "gateway": r"^([0-9a-zA-Z][-]?){1,48}$",
    "runtime": r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$",
    "iam_role": r"^[\w+=,.@-]{1,64}$",
    "lambda_function": r"^[a-zA-Z0-9_-]{1,64}$",
    "log_group": r"^[.\-_/#A-Za-z0-9]{1,512}$",
    "dynamodb_table": r"^[a-zA-Z0-9_.-]{3,255}$",
    "secret": r"^[A-Za-z0-9/_+=.@-]{1,512}$",
}

# Model shape for each pattern above that comes from the control-plane model.
MODEL_SHAPES = {
    "payment_manager": ("CreatePaymentManager", "name"),
    "payment_connector": ("CreatePaymentConnector", "name"),
    "credential_provider": ("CreatePaymentCredentialProvider", "name"),
    "policy_engine": ("CreatePolicyEngine", "name"),
    "policy": ("CreatePolicy", "name"),
    "gateway": ("CreateGateway", "name"),
    "runtime": ("CreateAgentRuntime", "agentRuntimeName"),
}

PROJECT_PATTERN = r"^[a-z][a-z0-9]{2,15}$"

# The service gives a connector the ID <name>-<10 lowercase chars>. CreatePaymentIntent checks that ID
# against the data-plane pattern (`bedrock-agentcore` 2024-02-28 PaymentConnectorId): lowercase letters,
# digits, "_" and single hyphens. The control-plane name pattern also allows uppercase, so the connector
# name must fit the data-plane pattern too.
DATA_PLANE_CONNECTOR_ID = r"^([0-9a-z_][-]?){1,100}-[0-9a-z]{10}$"
CONNECTOR_ID_SUFFIX = "-" + "0" * 10


@dataclass(frozen=True)
class Names:
    """Physical names of every resource for one project."""

    project: str
    gateway_role: str
    agent_role: str
    tool_role: str
    lambda_function: str
    lambda_log_group: str
    spend_table: str
    cart_table: str
    gateway: str
    runtime: str
    policy_engine: str
    policies: tuple

    @classmethod
    def from_project(cls, project: str) -> "Names":
        p = project
        return cls(
            project=p,
            gateway_role=f"{p}-gateway",
            agent_role=f"{p}-agent",
            tool_role=f"{p}-tool",
            lambda_function=f"{p}-tool",
            lambda_log_group=f"/aws/lambda/{p}-tool",
            spend_table=f"{p}-buyer-spend",
            cart_table=f"{p}-carts",
            gateway=f"{p}-{CLI_TARGET}-{CLI_GATEWAY}",
            runtime=f"{p}_{CLI_TARGET}_{CLI_RUNTIME}",
            policy_engine=f"{p}_{CLI_TARGET}_{CLI_ENGINE}",
            policies=tuple(f"{p}_{stem}" for stem in POLICY_STEMS),
        )

    def kinds(self) -> list[tuple[str, str]]:
        """(pattern kind, name) for every name, in table order."""
        kind_of = {
            "gateway_role": "iam_role",
            "agent_role": "iam_role",
            "tool_role": "iam_role",
            "lambda_function": "lambda_function",
            "lambda_log_group": "log_group",
            "spend_table": "dynamodb_table",
            "cart_table": "dynamodb_table",
            "gateway": "gateway",
            "runtime": "runtime",
            "policy_engine": "policy_engine",
        }
        out = [
            (kind_of[f.name], getattr(self, f.name))
            for f in fields(self)
            if f.name in kind_of and getattr(self, f.name)
        ]
        out.extend(("policy", name) for name in self.policies)
        return out

    def table(self) -> list[tuple[str, str]]:
        """(resource, name) rows for the setup summary."""
        rows = [
            (f.name.replace("_", " "), getattr(self, f.name))
            for f in fields(self)
            if f.name not in ("project", "policies") and getattr(self, f.name)
        ]
        rows.extend(("policy", name) for name in self.policies)
        return rows


def check_project(project: object) -> str:
    if not isinstance(project, str) or not re.fullmatch(PROJECT_PATTERN, project):
        raise Fatal(2, "project: must be 3-16 characters, lowercase letters and digits, starting with a letter")
    return project


def validate(names):
    """Raise Fatal(2) naming the first name that does not match its pattern. `names` is any object with
    `kinds()` returning (pattern kind, name) pairs."""
    for kind, name in names.kinds():
        if not re.fullmatch(PATTERNS[kind], name):
            raise Fatal(2, f"name {name!r} does not match the {kind} pattern {PATTERNS[kind]}")
        if kind in ("payment_manager", "payment_connector", "policy_engine", "policy") and len(name) > 48:
            raise Fatal(2, f"name {name!r} is longer than 48 characters")
        if kind == "payment_connector" and not re.fullmatch(DATA_PLANE_CONNECTOR_ID, name + CONNECTOR_ID_SUFFIX):
            raise Fatal(
                2,
                f"name {name!r} would give a connector ID that CreatePaymentIntent rejects ({DATA_PLANE_CONNECTOR_ID})",
            )
    return names


def for_project(project: str) -> Names:
    return validate(Names.from_project(check_project(project)))
