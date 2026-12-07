"""Example Credit Bureau (synthetic): the bureau API of the credit review sample, behind API Gateway.

Every method uses AWS_IAM, and API Gateway authorizes each caller before this handler runs. GET
/v1/subscriber answers the lender's profile, GET /v1/reports/{id} a report: the first pull in 30 days logs a
hard inquiry, written in one transaction with its mark on the report. POST .../dispute and .../freeze exist so
that a refusal is IAM's and not a missing route's: the API's resource policy denies them to every caller, and
in a real bureau they are consumer-side operations. Reports are keyed by the lender's application ID, so no
identity appears in paths or logs. Standard library and boto3 only. One log line per request, and never a body,
a header, a query string or a submitted value.

The handler believes the event: requestContext names the caller because API Gateway wrote it there. A principal
of this account whose IAM policy allows lambda:InvokeFunction can invoke the function directly, with any event.

Table keys: SUBSCRIBER/PROFILE; REPORT#<id>/REPORT, the delivered report and its pull and inquiry marks (the
only items the LOS's role may read); <id>/INQUIRY#<epoch seconds>, <id>/DISPUTE#<request ID> and
<id>/FREEZE#<request ID>, what this API writes.
"""

import base64
import hashlib
import json
import os
import re
import time
from decimal import Decimal

SERVICE = "bureau"
SUBSCRIBER_CODE = "SUB-0042"
INQUIRY_WINDOW_SECONDS = 30 * 24 * 3600
MAX_BODY_BYTES = 16384
APP_ID = re.compile(r"APP-[0-9]{4}")
REQUEST_ID = re.compile(r"[A-Za-z0-9+/=_-]{1,64}")
ROLE_ARN = re.compile(r"arn:aws[a-z-]*:sts::([0-9]{12}):assumed-role/([\w+=,.@-]{1,64})/([\w+=,.@-]{2,64})", re.ASCII)
USER_ARN = re.compile(r"arn:aws[a-z-]*:iam::([0-9]{12}):user/(?:[\w+=,.@-]+/)*([\w+=,.@-]{1,64})", re.ASCII)
_tables = {}


class Reply(Exception):
    """An answer for the caller: a status and a JSON body that names a field and a rule, never a value."""

    def __init__(self, status, body):
        super().__init__(status)
        self.status, self.body = status, body


def fail(status, error, **detail):
    raise Reply(status, {"error": error, **detail})


def table():
    if "bureau" not in _tables:
        import boto3

        _tables["bureau"] = boto3.resource("dynamodb").Table(os.environ["BUREAU_TABLE"])
    return _tables["bureau"]


def now():
    return int(time.time())


def report_key(app_id):
    return {"pk": f"REPORT#{app_id}", "sk": "REPORT"}


class Caller:
    """The caller that API Gateway authenticated: kind, account, name (of the role or user) and session."""

    def __init__(self, event):
        arn = ((event.get("requestContext") or {}).get("identity") or {}).get("userArn") or ""
        role, user = ROLE_ARN.fullmatch(arn), USER_ARN.fullmatch(arn)
        if role:
            self.kind, self.account, self.name, self.session = "role", role[1], role[2], role[3]
        elif user:
            self.kind, self.account, self.name, self.session = "user", user[1], user[2], None
        else:
            self.kind, self.account, self.name, self.session = "unknown", None, "unknown", None


def plain(value):
    """An item from DynamoDB as JSON values: every number the sample stores is an integer."""
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def error_code(error):
    return ((getattr(error, "response", None) or {}).get("Error") or {}).get("Code")


def conditional_failed(error):
    return error_code(error) == "ConditionalCheckFailedException"


def transaction_condition_failed(error):
    """A transaction cancelled because one of its conditions failed, rather than for any other reason."""
    reasons = (getattr(error, "response", None) or {}).get("CancellationReasons") or []
    return error_code(error) == "TransactionCanceledException" and any(
        (reason or {}).get("Code") == "ConditionalCheckFailed" for reason in reasons
    )


def _unique_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name):
    raise ValueError("not a JSON number")


def json_body(event, fields, optional=False):
    """The body as a JSON object with no keys but `fields`, whatever the Content-Type header says."""
    raw = event.get("body")
    if raw is None or raw == "":
        if optional:
            return {}
        fail(400, "invalid_body", rule="a JSON object is required")
    try:
        data = (
            base64.b64decode(raw, validate=True)
            if event.get("isBase64Encoded")
            else raw.encode("utf-8", "surrogatepass")
        )
        if len(data) > MAX_BODY_BYTES:
            fail(400, "invalid_body", rule=f"at most {MAX_BODY_BYTES} bytes")
        body = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except (ValueError, TypeError, AttributeError, RecursionError):
        fail(400, "invalid_body", rule="a JSON object, UTF-8, with unique keys")
    if not isinstance(body, dict) or set(body) - set(fields):
        fail(400, "invalid_body", rule="a JSON object with only these fields: " + (", ".join(fields) or "none"))
    return body


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch)) if type(epoch) is int else None


def get_subscriber(event, caller, app_id, request_id):
    item = table().get_item(Key={"pk": "SUBSCRIBER", "sk": "PROFILE"}, ConsistentRead=True).get("Item")
    if not item:
        fail(404, "not_found", rule="no subscriber profile is loaded")
    return 200, {**plain(item["profile"]), "signed_by": caller.name, "synthetic": True}


def mark_pull(key, at):
    """Records a pull on the report (the LOS's evaluation needs one in the last hour); None when it's gone."""
    try:
        return table().update_item(
            Key=key,
            UpdateExpression="SET last_pulled_at = :now",
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues={":now": at},
            ReturnValues="ALL_NEW",
        )["Attributes"]
    except Exception as error:
        if conditional_failed(error):
            return None
        raise


def get_report(event, caller, app_id, request_id):
    key, at = report_key(app_id), now()
    item = table().get_item(Key=key, ConsistentRead=True).get("Item")
    if not item:
        fail(404, "not_found", rule="no report for this application")
    logged_at, logged_now = plain(item.get("inquiry_logged_at")), False
    if type(logged_at) is int and at - logged_at <= INQUIRY_WINDOW_SECONDS:
        item = mark_pull(key, at)
    else:
        # The first pull in 30 days: the inquiry, the report's new ID and the pull's mark, all or nothing.
        new_id = "RPT-" + hashlib.sha256(f"{app_id}:{at}".encode()).hexdigest()[:12].upper()
        inquiry = {"pk": app_id, "sk": f"INQUIRY#{at}", "type": "hard", "subscriber_code": SUBSCRIBER_CODE}
        inquiry.update(purpose="credit_transaction", at=at, signed_by=caller.name, synthetic=True)
        try:
            table().meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": table().name,
                            "Key": key,
                            "UpdateExpression": "SET inquiry_logged_at = :now, report_id = :rid, last_pulled_at = :now",
                            "ConditionExpression": "attribute_exists(pk) AND (attribute_not_exists(inquiry_logged_at) OR inquiry_logged_at < :cutoff)",
                            "ExpressionAttributeValues": {
                                ":now": at,
                                ":rid": new_id,
                                ":cutoff": at - INQUIRY_WINDOW_SECONDS,
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": table().name,
                            "Item": inquiry,
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                ]
            )
        except Exception as error:
            if not transaction_condition_failed(error):
                raise
            # Another pull logged the inquiry first, or the report is gone: read what's there now.
            item = mark_pull(key, at)
        else:
            item, logged_now = {**item, "inquiry_logged_at": at, "report_id": new_id, "last_pulled_at": at}, True
    if not item:
        fail(404, "not_found", rule="no report for this application")
    return 200, {
        "application_id": app_id,
        "report_id": item.get("report_id"),
        "inquiry": {"type": "hard", "logged_now": logged_now, "logged_at": iso(plain(item.get("inquiry_logged_at")))},
        "report": plain(item["report"]),
        "signed_by": caller.name,
        "synthetic": True,
    }


def consumer_request(kind):
    def route(event, caller, app_id, request_id):
        json_body(event, (), optional=True)
        if not table().get_item(Key=report_key(app_id), ConsistentRead=True).get("Item"):
            fail(404, "not_found", rule="no report for this application")
        item = {
            "pk": app_id,
            "sk": f"{kind.upper()}#{request_id}",
            "at": now(),
            "signed_by": caller.name,
            "synthetic": True,
        }
        try:
            table().put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
        except Exception as error:
            if conditional_failed(error):
                fail(409, "duplicate_request", rule="this request was already received")
            raise
        note = "a consumer-side operation in a real bureau (synthetic)"
        return 202, {"application_id": app_id, "type": kind, "status": "received", "note": note, "synthetic": True}

    return route


ROUTES = {
    "GET /v1/subscriber": get_subscriber,
    "GET /v1/reports/{id}": get_report,
    "POST /v1/reports/{id}/dispute": consumer_request("dispute"),
    "POST /v1/reports/{id}/freeze": consumer_request("freeze"),
}


def respond(status, body):
    headers = {"content-type": "application/json", "cache-control": "no-store", "x-content-type-options": "nosniff"}
    return {
        "statusCode": status,
        "headers": {**headers, "x-sample-service": SERVICE},
        "body": json.dumps(body, sort_keys=True),
    }


def log(request_id, route, status, caller, app_id, error_type=None):
    line = {"request_id": request_id, "route": route, "status": status, "caller": caller.name, "application_id": app_id}
    if error_type:
        line["error_type"] = error_type
    print(json.dumps(line, sort_keys=True))


def request_id_of(event, context):
    """API Gateway's extended request ID, which a caller can't set (the plain requestId takes the caller's
    x-amzn-RequestId header), or else Lambda's own request ID."""
    value = (event.get("requestContext") or {}).get("extendedRequestId")
    return (
        value
        if isinstance(value, str) and REQUEST_ID.fullmatch(value)
        else getattr(context, "aws_request_id", "") or "unknown"
    )


def handler(event, context):
    event = event if isinstance(event, dict) else {}
    request_id = request_id_of(event, context)
    route, caller, app_id = f"{event.get('httpMethod')} {event.get('resource')}", Caller(event), None
    try:
        if event.get("queryStringParameters") or event.get("multiValueQueryStringParameters"):
            fail(400, "query_not_allowed", rule="this API takes no query string")
        action = ROUTES.get(route)
        if action is None:
            fail(404, "not_found", rule="no such route")
        if "{id}" in route:
            value = (event.get("pathParameters") or {}).get("id")
            if not isinstance(value, str) or not APP_ID.fullmatch(value):
                fail(400, "invalid_parameter", field="id", rule="an application ID such as APP-1001")
            app_id = value
        status, body = action(event, caller, app_id, request_id)
    except Reply as reply:
        status, body = reply.status, reply.body
    except Exception as error:  # noqa: BLE001 - the last resort: a generic 500, and a log line with only the error's type
        log(request_id, route, 500, caller, app_id, type(error).__name__)
        return respond(500, {"error": "internal", "message": "unexpected error", "request_id": request_id})
    log(request_id, route, status, caller, app_id)
    return respond(status, body)
