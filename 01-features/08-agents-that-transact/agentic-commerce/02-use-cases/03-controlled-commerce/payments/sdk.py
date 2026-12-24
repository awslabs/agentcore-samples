"""Boto3 sessions for the AgentCore Payments APIs.

`session()` returns a standard Boto3 session. Boto3 1.44.15 and later include the AgentCore Payments APIs.
If the installed Boto3 doesn't, `session()` exits 2 with MISSING. The check reads the service models bundled
with the installed Boto3 and makes no network call.
"""

import boto3
import botocore.session
from botocore.config import Config as BotoConfig
from botocore.exceptions import DataNotFoundError, UnknownServiceError
from sample import awslog
from sample.errors import Fatal

DATA_PLANE = "bedrock-agentcore"
CONTROL_PLANE = "bedrock-agentcore-control"
MIN_BOTO3 = "1.44.15"
MISSING = f"The installed Boto3 doesn't include the AgentCore Payments APIs. Upgrade Boto3 to {MIN_BOTO3} or later."


def has_payments(core) -> bool:
    """True when this botocore session's models have `CreatePaymentIntent` (data plane) and
    `GetPaymentConnector` (control plane). Reads the installed Boto3's service models only."""
    try:
        dp = core.get_service_model(DATA_PLANE)
        cp = core.get_service_model(CONTROL_PLANE)
    except (DataNotFoundError, UnknownServiceError):
        return False
    return "CreatePaymentIntent" in dp.operation_names and "GetPaymentConnector" in cp.operation_names


def session(region: str) -> boto3.Session:
    """A Boto3 session in `region`. Exit 2 with MISSING if the installed Boto3 lacks the AgentCore Payments
    APIs."""
    core = botocore.session.get_session()
    if not has_payments(core):
        raise Fatal(2, MISSING)
    return boto3.Session(botocore_session=core, region_name=region)


def client(sess: boto3.Session, name: str, config: BotoConfig | None = None):
    """A client from `sess` with the per-call AWS log hook installed."""
    kwargs = {} if config is None else {"config": config}
    return awslog.install(sess.client(name, **kwargs))
