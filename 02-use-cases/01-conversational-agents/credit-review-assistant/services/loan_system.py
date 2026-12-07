"""AnyCompany Lending's loan origination system (LOS), synthetic: the LOS API of the credit review sample.

API Gateway (AWS_IAM on every method) authorizes each caller, then invokes this handler. The agent asks for a
policy evaluation and records a recommendation; a person, signed in as the desk or the senior underwriter
role, records the final decision. The LOS checks every limit itself, for every caller, whatever reached it:
the decision values, the evaluation's age, the amount, the outcome match, the $25,000 desk limit on approval
recommendations, and the underwriters' authority (the desk role up to $25,000, the senior role at any amount).
Credit policy v1 (illustrative, not legal advice) is deterministic code here, run on the LOS's own record of
the application and on the report the bureau delivered (a sample artifact: a real LOS keeps the report it
received). Standard library and boto3 only. One log line per request, and never a body, a header, a query
string or a submitted value.

The handler believes the event: requestContext names the caller because API Gateway wrote it there. A principal
of this account whose IAM policy allows lambda:InvokeFunction can invoke the function directly, with any event,
and so record a decision under an underwriter role's name. The role check compares names: a role deleted and
created again with the same name passes it again.

Table keys: APP#<id> with APPLICATION (the seeded record), EVALUATION, RECOMMENDATION and DECISION. The bureau's
report is REPORT#<id>/REPORT in the bureau's table, the only bureau items this function's role may read.
"""

import base64
import hashlib
import json
import os
import re
import time
import unicodedata
from decimal import Decimal
from fractions import Fraction

SERVICE = "los"
POLICY_VERSION = "v1"
APR_BASIS_POINTS = 1199
DESK_LIMIT_USD = 25000
MAX_AMOUNT_USD = 1000000
EVALUATION_WINDOW_SECONDS = 3600
MEMO_MAX_BYTES = 4000
RATIONALE_MAX_CHARS = 1000
MAX_BODY_BYTES = 16384
RECOMMENDATIONS = ("recommend_approve", "recommend_decline", "refer")
DECISIONS = ("approve", "decline")
# Adverse action reasons in Reg B Appendix C wording (illustrative), most severe first.
REASONS = {
    "RC24": "Bankruptcy",
    "RC22": "Delinquent past or present credit obligations with others",
    "RC12": "Excessive obligations in relation to income",
    "RC23": "Collection action or judgment",
    "RC21": "Limited credit experience",
    "RC25": "Number of recent inquiries on credit bureau report",
    "RC20": "No credit file",
    "RC10": "Unable to verify income",
    "RC01": "Credit application incomplete",
}
# Routing codes send an application to a person; they are never among the reason codes.
ROUTING = {
    "RT01": "Amount above desk authority",
    "RT02": "Fraud or active-duty alert, security freeze, or identity not verified: identity confirmation required",
    "RT03": "Application flagged at intake: instructions to the reviewer",
    "RT04": "Income unverified, or stated and verified income differ by more than 10%",
    "RT05": "Tool refusal or data inconsistency",
}
KEY_FACTOR_REASONS = {
    "serious_delinquency": "RC22",
    "collection": "RC23",
    "recent_inquiries": "RC25",
    "limited_credit_experience": "RC21",
}
APP_ID = re.compile(r"APP-[0-9]{4}")
SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,100}")
PREPARED_FOR = re.compile(r"[A-Za-z0-9._@-]{1,64}")
REQUEST_ID = re.compile(r"[A-Za-z0-9+/=_-]{1,64}")
ROLE_ARN = re.compile(r"arn:aws[a-z-]*:sts::([0-9]{12}):assumed-role/([\w+=,.@-]{1,64})/([\w+=,.@-]{2,64})", re.ASCII)
USER_ARN = re.compile(r"arn:aws[a-z-]*:iam::([0-9]{12}):user/(?:[\w+=,.@-]+/)*([\w+=,.@-]{1,64})", re.ASCII)
IAM_ROLE_ARN = re.compile(r"arn:aws[a-z-]*:iam::([0-9]{12}):role/(?:[\w+=,.@-]+/)*([\w+=,.@-]{1,64})", re.ASCII)
# Visible text only: letters, marks, numbers, punctuation, symbols, spaces and line feeds. Every other category
# is refused (controls, format characters, line and paragraph separators, surrogates, private use, unassigned),
# and so are these code points of the allowed categories, which render as nothing: the combining grapheme
# joiner, the Hangul fillers, the Khmer inherent vowels, the Mongolian and other variation selectors, and the
# blank Braille pattern.
VISIBLE_CATEGORIES = ("L", "M", "N", "P", "S")
INVISIBLE = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0]
    + list(range(0xFE00, 0xFE10))
    + list(range(0xE0100, 0xE01F0))
)
_tables = {}


def monthly_payment_cents(amount_usd, term_months):
    """The level monthly payment at a flat 11.99% APR, in cents, rounded half up."""
    rate = Fraction(APR_BASIS_POINTS, 120000)
    growth = (1 + rate) ** term_months
    return round_half_up(amount_usd * 100 * rate * growth / (growth - 1))


def round_half_up(value):
    value = Fraction(value)
    return int((2 * value.numerator + value.denominator) // (2 * value.denominator))


def score_band(score):
    return "A" if score >= 720 else "B" if score >= 680 else "C" if score >= 640 else "D"


def ordered(codes, table=REASONS, limit=4):
    """Codes once each, in the table's order (most severe first), at most `limit`."""
    rank = list(table)
    return sorted(set(codes), key=rank.index)[:limit]


def evaluate(application, report):
    """Credit policy v1 on the LOS's record (never a name or ID number: the record has none) and a report. The
    DTI thresholds apply to the exact ratio; the evaluation reports it in basis points, rounded half up, so an
    application shown at 5000 basis points can be over 50% and declined."""
    loan, income, housing = application["loan"], application["income"], application["housing"]
    summary, score, alerts = report["summary"], report["score"], report.get("alerts") or {}
    payment = monthly_payment_cents(loan["amount_usd"], loan["term_months"])
    stated, verified = income["stated_monthly_usd"], income.get("verified_monthly_usd")
    unverified = type(verified) is not int or verified <= 0
    monthly_income_cents = (stated if unverified else verified) * 100
    obligations = (housing["monthly_payment_usd"] + summary["monthly_debt_payments_usd"]) * 100 + payment
    dti = round_half_up(Fraction(obligations * 10000, monthly_income_cents))
    over_half = obligations * 2 > monthly_income_cents
    from_forty = obligations * 5 >= monthly_income_cents * 2
    band = score_band(score["value"])
    factors = [
        KEY_FACTOR_REASONS[f["code"]] for f in score.get("key_factors") or [] if f.get("code") in KEY_FACTOR_REASONS
    ]
    decline = ["RC12"] if over_half else []
    decline += ["RC22"] if summary.get("dpd60_12m", 0) > 0 else []
    decline += ["RC23"] if summary.get("collections_24m", 0) + summary.get("judgments_24m", 0) > 0 else []
    decline += ["RC24"] if summary.get("bankruptcy_7y") else []
    decline += factors if band == "D" else []
    if decline or band == "D":
        return result("decline", ordered(decline), [], payment, dti, band)
    referral = list(factors) if band == "C" else []
    referral += ["RC12"] if from_forty else []
    referral += ["RC22"] if summary.get("dpd30_12m", 0) > 0 else []
    referral += ["RC21"] if summary.get("tradelines_total", 0) < 3 else []
    referral += ["RC25"] if summary.get("hard_inquiries_6m", 0) >= 6 else []
    routing = ["RT04"] if unverified or abs(stated - verified) * 10 > stated else []
    flagged = alerts.get("fraud_alert") or alerts.get("active_duty_alert") or alerts.get("security_freeze")
    routing += ["RT02"] if flagged or application.get("identity_verified") is not True else []
    routing += ["RT03"] if (application.get("intake_screening") or {}).get("application_integrity_flag") else []
    if band == "C" or referral or routing:
        return result("refer", ordered(referral), ordered(routing, ROUTING, 5), payment, dti, band)
    return result("approve", [], [], payment, dti, band)


def result(outcome, reasons, routing, payment, dti, band):
    return {
        "outcome": outcome,
        "reason_codes": reasons,
        "routing_codes": routing,
        "monthly_payment_cents": payment,
        "dti_basis_points": dti,
        "band": band,
        "policy_version": POLICY_VERSION,
    }


class Reply(Exception):
    """An answer for the caller: a status and a JSON body that names a field and a rule, never a value."""

    def __init__(self, status, body):
        super().__init__(status)
        self.status, self.body = status, body


def fail(status, error, **detail):
    raise Reply(status, {"error": error, **detail})


def table(name):
    if name not in _tables:
        import boto3

        _tables[name] = boto3.resource("dynamodb").Table(os.environ[name])
    return _tables[name]


def now():
    return int(time.time())


def los_key(app_id, kind):
    return {"pk": f"APP#{app_id}", "sk": kind}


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


def conditional_failed(error):
    return ((getattr(error, "response", None) or {}).get("Error") or {}).get(
        "Code"
    ) == "ConditionalCheckFailedException"


def _unique_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name):
    raise ValueError("not a JSON number")


def json_body(event, fields):
    """The body as a JSON object with no keys but `fields`, whatever the Content-Type header says."""
    raw = event.get("body")
    if raw is None or raw == "":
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
        fail(400, "invalid_body", rule="a JSON object with only these fields: " + ", ".join(fields))
    return body


def integer(body, name, low, high):
    value = body.get(name)
    if type(value) is not int or not low <= value <= high:
        fail(400, "invalid_field", field=name, rule=f"an integer from {low} to {high}")
    return value


def text(body, name, required=True):
    value = body.get(name)
    if value is None and not required:
        return None
    if type(value) is not str:
        fail(400, "invalid_field", field=name, rule="a string")
    return value


def visible(char):
    return char == "\n" or (
        ord(char) not in INVISIBLE
        and (unicodedata.category(char)[0] in VISIBLE_CATEGORIES or unicodedata.category(char) == "Zs")
    )


def clean(value, max_bytes):
    """Some visible text (not only spaces), at most `max_bytes` UTF-8 bytes, and only visible characters (see
    VISIBLE_CATEGORIES) and line feeds."""
    if not value.strip() or not all(visible(char) for char in value):
        return False
    return len(value.encode("utf-8", "surrogatepass")) <= max_bytes


def record_id(prefix, *parts):
    return prefix + hashlib.sha256(":".join(str(part) for part in parts).encode()).hexdigest()[:12].upper()


def get_item(app_id, kind):
    item = table("LOS_TABLE").get_item(Key=los_key(app_id, kind), ConsistentRead=True).get("Item")
    return plain({key: value for key, value in item.items() if key not in ("pk", "sk")}) if item else None


def put_once(item, error):
    try:
        table("LOS_TABLE").put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
    except Exception as failure:
        if conditional_failed(failure):
            fail(409, error, rule="the loan system keeps one per application")
        raise


def application_of(app_id):
    item = get_item(app_id, "APPLICATION")
    if not item:
        fail(404, "not_found", rule="no such application")
    return item["application"]


def post_evaluation(event, caller, app_id, request_id):
    amount = integer(json_body(event, ("amount_usd",)), "amount_usd", 1, MAX_AMOUNT_USD)
    application = application_of(app_id)
    if amount != application["loan"]["amount_usd"]:
        fail(422, "amount_mismatch", field="amount_usd", rule="must equal the requested amount of the application")
    if application.get("credit_check_authorized") is not True:
        fail(409, "no_permissible_purpose", rule="the application has no credit check authorization")
    delivered = (
        table("BUREAU_TABLE").get_item(Key={"pk": f"REPORT#{app_id}", "sk": "REPORT"}, ConsistentRead=True).get("Item")
    )
    pulled = plain(delivered.get("last_pulled_at")) if delivered else None
    if type(pulled) is not int or now() - pulled > EVALUATION_WINDOW_SECONDS:
        fail(409, "no_recent_report", rule="the evaluation needs a credit report delivered in the last hour")
    outcome = evaluate(application, plain(delivered["report"]))
    item = {**los_key(app_id, "EVALUATION"), "amount_usd": amount, **outcome}
    report_id = delivered.get("report_id") or ""
    table("LOS_TABLE").put_item(
        Item={**item, "evaluated_at": now(), "report_id": report_id, "requested_by": caller.name}
    )
    return 200, {
        "application_id": app_id,
        "amount_usd": amount,
        "outcome": outcome["outcome"],
        "reason_codes": ",".join(outcome["reason_codes"]),
        "routing_codes": ",".join(outcome["routing_codes"]),
        "monthly_payment_cents": outcome["monthly_payment_cents"],
        "dti_basis_points": outcome["dti_basis_points"],
        "policy_version": outcome["policy_version"],
    }


def post_recommendation(event, caller, app_id, request_id):
    body = json_body(event, ("decision", "amount_usd", "memo", "session_id", "prepared_for"))
    decision, amount = text(body, "decision"), integer(body, "amount_usd", 1, MAX_AMOUNT_USD)
    memo, session_id, prepared_for = text(body, "memo"), text(body, "session_id"), text(body, "prepared_for")
    application_of(app_id)
    if decision not in RECOMMENDATIONS:
        fail(
            422,
            "decision_not_allowed",
            field="decision",
            rule="recommend_approve, recommend_decline or refer: a person makes every final decision",
        )
    evaluation = get_item(app_id, "EVALUATION")
    if not evaluation or now() - evaluation["evaluated_at"] > EVALUATION_WINDOW_SECONDS:
        fail(422, "evaluation_required", rule="a policy evaluation of this application in the last hour")
    if amount != evaluation["amount_usd"]:
        fail(422, "amount_mismatch", field="amount_usd", rule="must equal the evaluated amount")
    outcome = evaluation["outcome"]
    if decision == "recommend_approve" and outcome != "approve":
        fail(422, "outcome_mismatch", field="decision", rule="recommend_approve needs the credit policy's approve")
    if decision == "recommend_approve" and amount > DESK_LIMIT_USD:
        fail(
            422,
            "above_desk_limit",
            field="amount_usd",
            rule=f"approval recommendations up to {DESK_LIMIT_USD} USD; refer above it",
        )
    if decision == "recommend_decline" and outcome != "decline":
        fail(422, "outcome_mismatch", field="decision", rule="recommend_decline needs the credit policy's decline")
    if not clean(memo, MEMO_MAX_BYTES):
        fail(
            422,
            "invalid_memo",
            field="memo",
            rule=f"visible text, at most {MEMO_MAX_BYTES} UTF-8 bytes: letters, marks, numbers, punctuation, symbols, spaces and line feeds",
        )
    if not SESSION_ID.fullmatch(session_id):
        fail(422, "invalid_pattern", field="session_id", rule="^[A-Za-z0-9-]{1,100}$")
    if not PREPARED_FOR.fullmatch(prepared_for):
        fail(422, "invalid_pattern", field="prepared_for", rule="^[A-Za-z0-9._@-]{1,64}$")
    routing = list(evaluation["routing_codes"])
    if decision == "refer" and amount > DESK_LIMIT_USD:
        routing = ordered(routing + ["RT01"], ROUTING, 5)
    queue, at = ("senior" if amount > DESK_LIMIT_USD else "desk"), now()
    snapshot = {
        key: evaluation[key] for key in ("outcome", "reason_codes", "routing_codes", "policy_version", "evaluated_at")
    }
    item = {**los_key(app_id, "RECOMMENDATION"), "record_id": record_id("REC-", app_id, at, session_id)}
    item.update(decision=decision, amount_usd=amount, memo=memo, ai_generated=True, evaluation=snapshot)
    item.update(routing_codes=routing, queue=queue, status="pending_human_review", requested_by=caller.name)
    item.update(prepared_for=prepared_for, session_id=session_id, requested_at=at, synthetic=True)
    put_once(item, "recommendation_exists")
    return 201, {
        "application_id": app_id,
        "status": "pending_human_review",
        "queue": queue,
        "record_id": item["record_id"],
    }


def underwriter_of(caller, event):
    """desk or senior when the caller is a session of that underwriter role, in this account: the role segment of
    its ARN must equal the role's name exactly. None for anyone else, a session named like a role included."""
    account = (event.get("requestContext") or {}).get("accountId")
    if caller.kind != "role" or not account or caller.account != account:
        return None
    for authority, variable in (("desk", "DESK_ROLE_ARN"), ("senior", "SENIOR_ROLE_ARN")):
        role = IAM_ROLE_ARN.fullmatch(os.environ.get(variable, ""))
        if role and role[1] == account and caller.name == role[2]:
            return authority
    return None


def post_decision(event, caller, app_id, request_id):
    authority = underwriter_of(caller, event)
    if authority is None:
        fail(403, "not_an_underwriter", rule="only the desk and senior underwriter roles record final decisions")
    body = json_body(event, ("decision", "rationale"))
    decision, rationale = text(body, "decision"), text(body, "rationale", required=False)
    if decision not in DECISIONS:
        fail(422, "decision_not_allowed", field="decision", rule="approve or decline")
    application_of(app_id)
    recommendation = get_item(app_id, "RECOMMENDATION")
    if not recommendation:
        fail(409, "no_pending_recommendation", rule="a person decides once a recommendation is recorded")
    # The desk has no authority over the senior queue, decided or not: 403 first.
    if (recommendation["queue"] == "senior" or recommendation["amount_usd"] > DESK_LIMIT_USD) and authority != "senior":
        fail(
            403,
            "above_desk_authority",
            rule=f"the desk decides up to {DESK_LIMIT_USD} USD; the senior underwriter decides above it",
        )
    # A decided application refuses every later decision that passes the checks above: 409 before the
    # rationale's checks below. put_once below still settles two decisions that arrive at the same time.
    if get_item(app_id, "DECISION"):
        fail(409, "decision_exists", rule="the loan system keeps one per application")
    if rationale is not None and (
        len(rationale) > RATIONALE_MAX_CHARS or not clean(rationale, 4 * RATIONALE_MAX_CHARS)
    ):
        fail(
            422,
            "invalid_rationale",
            field="rationale",
            rule=f"visible text, at most {RATIONALE_MAX_CHARS} characters: letters, marks, numbers, punctuation, symbols, spaces and line feeds",
        )
    evaluation = recommendation["evaluation"]
    if evaluation["outcome"] in DECISIONS and decision != evaluation["outcome"] and rationale is None:
        fail(
            422,
            "rationale_required",
            field="rationale",
            rule="a decision against the credit policy's approve or decline needs a rationale",
        )
    at = now()
    item = {
        **los_key(app_id, "DECISION"),
        "record_id": record_id("DEC-", app_id, at, caller.session),
        "decision": decision,
    }
    item.update(decided_by=f"{caller.name}/{caller.session}", decided_at=at, ai_assisted=True)
    item.update(reason_codes=list(evaluation["reason_codes"]), routing_codes=list(recommendation["routing_codes"]))
    item.update(
        policy_version=evaluation["policy_version"],
        recommendation_record_id=recommendation["record_id"],
        synthetic=True,
    )
    if rationale is not None:
        item["rationale"] = rationale
    put_once(item, "decision_exists")
    keys = (
        "decision",
        "decided_by",
        "decided_at",
        "reason_codes",
        "routing_codes",
        "policy_version",
        "ai_assisted",
        "record_id",
    )
    return 200, {"application_id": app_id, **{key: item[key] for key in keys}, "rationale": rationale}


def get_record(event, caller, app_id, request_id):
    found = table("LOS_TABLE").query(
        KeyConditionExpression="pk = :pk", ExpressionAttributeValues={":pk": f"APP#{app_id}"}, ConsistentRead=True
    )
    items = {
        item["sk"]: plain({k: v for k, v in item.items() if k not in ("pk", "sk")}) for item in found.get("Items", [])
    }
    if "APPLICATION" not in items:
        fail(404, "not_found", rule="no such application")
    status = "decided" if "DECISION" in items else "pending_human_review" if "RECOMMENDATION" in items else "open"
    record = {"application_id": app_id, "status": status, "application": items["APPLICATION"]["application"]}
    for kind in ("EVALUATION", "RECOMMENDATION", "DECISION"):
        record[kind.lower()] = items.get(kind)
    return 200, {**record, "synthetic": True}


ROUTES = {
    "POST /v1/applications/{id}/evaluation": post_evaluation,
    "POST /v1/applications/{id}/recommendation": post_recommendation,
    "POST /v1/applications/{id}/decision": post_decision,
    "GET /v1/applications/{id}": get_record,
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
