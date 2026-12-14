"""Turn the purchase audit trail's CloudWatch data on or off.

`on` creates, each recorded in state/observability.json before the next:
- a log group for AgentCore Payments vended logs, and log and trace deliveries from the payment manager;
- a trace delivery from the controlled commerce gateway, for the Policy decision spans;
- a CloudWatch dashboard on the AgentCore Payments metrics.
`off` deletes what `on` recorded, in reverse. Both can be rerun. Account-level CloudWatch Transaction Search
must be on (controlled commerce's setup turns it on when `observability.transaction_search` is true).

    python -m audit.observability on | off | status
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

from audit import settings as settings_mod
from audit.settings import SAMPLE_ROOT, Settings, SettingsError

STATE_PATH = SAMPLE_ROOT / "state" / "observability.json"
RETENTION_DAYS = 14
METRICS_NAMESPACE = "AWS/Bedrock-AgentCore"
NOT_FOUND = ("ResourceNotFoundException", "ResourceNotFound")


@dataclass(frozen=True)
class Delivery:
    """One vended delivery: source on a resource, a destination, and the delivery between them."""

    key: str
    source: str
    destination: str
    log_type: str
    resource: str  # "payment_manager" or "gateway"
    xray: bool


def deliveries(s: Settings) -> list[Delivery]:
    p = s.project
    return [
        Delivery("payments_logs", f"{p}-pay-logs", f"{p}-pay-logs-cwl", "APPLICATION_LOGS", "payment_manager", False),
        Delivery("payments_traces", f"{p}-pay-traces", f"{p}-pay-traces-xray", "TRACES", "payment_manager", True),
        Delivery("gateway_traces", f"{p}-gw-traces", f"{p}-gw-traces-xray", "TRACES", "gateway", True),
    ]


class Record:
    """state/observability.json, written after every step so `off` always knows what exists."""

    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def set(self, key: str, value) -> None:
        self.data[key] = value
        self._save()

    def drop(self, key: str) -> None:
        self.data.pop(key, None)
        self._save()

    def _save(self) -> None:
        if not self.data:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.path)


def _clients(s: Settings):
    sess = boto3.Session(region_name=s.region)
    retry = BotoConfig(retries={"mode": "standard", "max_attempts": 5})
    return sess.client("logs", config=retry), sess.client("cloudwatch", config=retry)


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _put(call, **kwargs) -> dict:
    """A Put that creates or updates. CloudWatch Logs accepts tags only on create, so an existing source or
    destination (from an earlier run) is updated without them."""
    try:
        return call(**kwargs)
    except ClientError as e:
        if _code(e) != "ConflictException" or "tags" not in kwargs:
            raise
        return call(**{k: v for k, v in kwargs.items() if k != "tags"})


def _say(op: str, r: dict, what: str) -> None:
    print(f"  {op} {what}: request {r['ResponseMetadata']['RequestId']}")


def dashboard_body(s: Settings) -> str:
    """Widgets on the AgentCore Payments metrics for this payment manager. SEARCH names every dimension of each
    metric, because CloudWatch returns data only for a query that names them all."""
    mgr = s.payment_manager_id

    def search(metric: str, dims: str, metric_id: str) -> dict:
        expr = (
            f"SEARCH('{{{METRICS_NAMESPACE},{dims}}} MetricName=\"{metric}\" PaymentManagerId=\"{mgr}\"', 'Sum', 300)"
        )
        return {"expression": expr, "id": metric_id}

    intent_dims = (
        "AgentName,CaptureStrategy,ConnectorType,Operation,PaymentConnectorId,PaymentIntentStatus,PaymentManagerId"
    )
    approval_dims = "AgentName,BuyerApprovalStatus,CaptureStrategy,Operation,PaymentConnectorId,PaymentManagerId"
    failure_dims = "AgentName,Operation,PaymentManagerId"

    def widget(title: str, metrics: list[dict], x: int, y: int) -> dict:
        return {
            "type": "metric",
            "x": x,
            "y": y,
            "width": 12,
            "height": 6,
            "properties": {
                "title": title,
                "region": s.region,
                "view": "timeSeries",
                "stat": "Sum",
                "period": 300,
                "metrics": [[m] for m in metrics],
            },
        }

    policy = {
        "type": "log",
        "x": 0,
        "y": 12,
        "width": 24,
        "height": 6,
        "properties": {
            "title": "Policy decisions at the gateway (AuthorizeAction spans)",
            "region": s.region,
            "view": "table",
            "query": "SOURCE 'aws/spans' | filter name like /AuthorizeAction/ "
            "and ispresent(attributes.aws.agentcore.policy.authorization_decision) "
            "| stats count(*) as calls by attributes.aws.agentcore.policy.authorization_decision as decision",
        },
    }
    return json.dumps(
        {
            "widgets": [
                widget("Payment intents by status", [search("PaymentIntentCount", intent_dims, "e1")], 0, 0),
                widget("Buyer approvals by status", [search("BuyerApprovalCount", approval_dims, "e2")], 12, 0),
                widget("Failed Payments calls by operation", [search("OperationFailure", failure_dims, "e3")], 0, 6),
                widget(
                    "Payments that moved money",
                    [
                        search(
                            "TransactionCount",
                            "AgentName,CaptureStrategy,ConnectorType,Operation,PaymentConnectorId,PaymentManagerId",
                            "e4",
                        )
                    ],
                    12,
                    6,
                ),
                policy,
            ]
        }
    )


def turn_on(s: Settings, logs, cloudwatch, record: Record) -> None:
    tags = dict(s.tags)
    if "log_group" not in record.data:
        try:
            r = logs.create_log_group(logGroupName=s.payments_log_group, tags=tags)
            _say("CreateLogGroup", r, "Payments vended logs")
        except ClientError as e:
            if _code(e) != "ResourceAlreadyExistsException":
                raise
            print("  Payments log group already exists: reusing it")
        logs.put_retention_policy(logGroupName=s.payments_log_group, retentionInDays=RETENTION_DAYS)
        record.set("log_group", s.payments_log_group)
    group_arn = _log_group_arn(logs, s.payments_log_group)
    for d in deliveries(s):
        rec = dict(record.data.get(d.key) or {})
        if rec.get("delivery"):
            print(f"  {d.source}: already on")
            continue
        resource_arn = s.payment_manager_arn if d.resource == "payment_manager" else s.gateway_arn
        r = _put(logs.put_delivery_source, name=d.source, resourceArn=resource_arn, logType=d.log_type, tags=tags)
        _say("PutDeliverySource", r, d.source)
        rec["source"] = d.source
        record.set(d.key, dict(rec))  # recorded at once, so `off` removes it even if a later step fails
        if d.xray:
            dest = _put(logs.put_delivery_destination, name=d.destination, deliveryDestinationType="XRAY", tags=tags)
        else:
            dest = _put(
                logs.put_delivery_destination,
                name=d.destination,
                deliveryDestinationConfiguration={"destinationResourceArn": group_arn},
                tags=tags,
            )
        _say("PutDeliveryDestination", dest, d.destination)
        rec["destination"] = d.destination
        record.set(d.key, dict(rec))
        existing = [x for x in _all_deliveries(logs) if x.get("deliverySourceName") == d.source]
        if existing:
            rec["delivery"] = existing[0]["id"]
            print(f"  {d.source}: delivery already exists, reusing it")
        else:
            r = logs.create_delivery(
                deliverySourceName=d.source, deliveryDestinationArn=dest["deliveryDestination"]["arn"], tags=tags
            )
            _say("CreateDelivery", r, d.source)
            rec["delivery"] = r["delivery"]["id"]
        record.set(d.key, dict(rec))
    r = cloudwatch.put_dashboard(DashboardName=s.dashboard_name, DashboardBody=dashboard_body(s))
    _say("PutDashboard", r, s.dashboard_name)
    record.set("dashboard", s.dashboard_name)


def turn_off(s: Settings, logs, cloudwatch, record: Record) -> list[str]:
    """Delete what `on` recorded. Returns what could not be deleted; those stay recorded for a rerun."""
    left = []
    if record.data.get("dashboard"):
        try:
            r = cloudwatch.delete_dashboards(DashboardNames=[record.data["dashboard"]])
            _say("DeleteDashboards", r, record.data["dashboard"])
            record.drop("dashboard")
        except ClientError as e:
            if _code(e) in NOT_FOUND:
                record.drop("dashboard")
            else:
                left.append(f"dashboard: {_code(e) or 'error'}")
    for d in reversed(deliveries(s)):
        rec = record.data.get(d.key)
        if not rec:
            continue
        ok = True
        steps = []
        if rec.get("delivery"):
            steps.append(("delete_delivery", {"id": rec["delivery"]}))
        if rec.get("source"):
            steps.append(("delete_delivery_source", {"name": rec["source"]}))
        if rec.get("destination"):
            steps.append(("delete_delivery_destination", {"name": rec["destination"]}))
        for op, kwargs in steps:
            try:
                r = getattr(logs, op)(**kwargs)
                _say(op, r, d.source)
            except ClientError as e:
                if _code(e) not in NOT_FOUND:
                    left.append(f"{d.source} {op}: {_code(e) or 'error'}")
                    ok = False
                    break
        if ok:
            record.drop(d.key)
    if record.data.get("log_group") and not any(d.key in record.data for d in deliveries(s)):
        try:
            r = logs.delete_log_group(logGroupName=record.data["log_group"])
            _say("DeleteLogGroup", r, "Payments vended logs")
            record.drop("log_group")
        except ClientError as e:
            if _code(e) in NOT_FOUND:
                record.drop("log_group")
            else:
                left.append(f"log group: {_code(e) or 'error'}")
    return left


def _all_deliveries(logs) -> list[dict]:
    out, token = [], None
    while True:
        r = logs.describe_deliveries(**({"nextToken": token} if token else {}))
        out += r.get("deliveries") or []
        token = r.get("nextToken")
        if not token:
            return out


def _log_group_arn(logs, name: str) -> str:
    for group in logs.describe_log_groups(logGroupNamePrefix=name).get("logGroups") or []:
        if group.get("logGroupName") == name:
            return group["arn"].removesuffix(":*")
    raise SettingsError(f"log group {name} was not found after it was created; rerun")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    action = argv[0] if argv else ""
    if action not in ("on", "off", "status"):
        print(__doc__)
        return 2
    try:
        s = settings_mod.load()
        record = Record()
        if action == "status":
            print(json.dumps({k: bool(v) for k, v in record.data.items()}, indent=2) if record.data else "off")
            return 0
        logs, cloudwatch = _clients(s)
        if action == "on":
            print("Turning the purchase audit trail on:")
            turn_on(s, logs, cloudwatch, record)
            print(f"On. Dashboard: {s.dashboard_name}. Spans and vended logs can take up to 10 minutes to appear.")
            return 0
        print("Turning the purchase audit trail off:")
        left = turn_off(s, logs, cloudwatch, record)
        if left:
            print("Not deleted (state/observability.json keeps them; rerun off):")
            for item in left:
                print(f"  - {item}")
            return 1
        print("Off. Everything `on` created was deleted.")
        return 0
    except SettingsError as e:
        print(str(e), file=sys.stderr)
        return 2
    except ClientError as e:
        meta = e.response.get("ResponseMetadata", {})
        print(
            f"{e.operation_name} failed: {_code(e) or 'error'} (request {meta.get('RequestId')}); rerunning is safe",
            file=sys.stderr,
        )
        return 1
    except BotoCoreError as e:
        print(f"an AWS call failed before AWS answered ({type(e).__name__}); rerunning is safe", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
