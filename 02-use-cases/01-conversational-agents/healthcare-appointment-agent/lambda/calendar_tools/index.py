"""AgentCore Gateway Lambda target `CalendarTools`: Dr. Maya Patel's appointment calendar.

Tools: getAvailableSlots, getPatientAppointments, holdSlot, bookAppointment,
rescheduleAppointment, cancelAppointment.

Conflicts are detected deterministically by DynamoDB, not by the model:
  * holdSlot is a conditional put (slot free, or an expired hold) -> HELD or CONFLICT
  * bookAppointment converts the caller's own unexpired hold into a booking
  * rescheduleAppointment is one TransactWriteItems: claim the new slot + release the old one
  * cancelAppointment is a conditional delete on the owner
Clinic times are local wall-clock strings "YYYY-MM-DDTHH:MM" (Mon-Fri 09:00-17:00, 30 min slots).
Results are flat JSON objects so Dogwood `output.<field>` predicates (status, hold_id) can match.
"""

import json
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

TABLE_NAME = os.environ.get("CALENDAR_TABLE", "healthcare-calendar")
CLINIC_TZ = os.environ.get("CLINIC_TZ", "America/Chicago")
PROVIDER_ID = "practitioner-001"
PROVIDER_NAME = "Dr. Maya Patel, MD (Pediatrics)"
OPEN_HOUR, CLOSE_HOUR, SLOT_MINUTES = 9, 17, 30
HOLD_SECONDS = 300
SEARCH_DAYS = 21
GSI = "patient_id-index"

_table = None


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def now_utc() -> datetime:
    return datetime.now(UTC)


def clinic_now() -> datetime:
    """Current clinic wall-clock time (naive)."""
    try:
        from zoneinfo import ZoneInfo

        return now_utc().astimezone(ZoneInfo(CLINIC_TZ)).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - no tz database: fall back to UTC wall clock
        return now_utc().replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Slot helpers
# ---------------------------------------------------------------------------


def key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


def parse_time(value: str) -> datetime | None:
    try:
        # Clinic wall-clock time; any offset the model adds is dropped.
        return datetime.fromisoformat((value or "").strip().replace(" ", "T")).replace(tzinfo=None, microsecond=0)
    except ValueError:
        return None


def is_clinic_slot(dt: datetime) -> bool:
    start_min = dt.hour * 60 + dt.minute
    return (
        dt.weekday() < 5
        and dt.minute % SLOT_MINUTES == 0
        and dt.second == 0
        and OPEN_HOUR * 60 <= start_min
        and start_min + SLOT_MINUTES <= CLOSE_HOUR * 60
    )


def next_slot(dt: datetime) -> datetime:
    """First clinic slot strictly after dt."""
    cur = dt.replace(second=0, microsecond=0)
    cur += timedelta(minutes=SLOT_MINUTES - cur.minute % SLOT_MINUTES)
    for _ in range(SEARCH_DAYS * 48):
        if is_clinic_slot(cur):
            return cur
        cur += timedelta(minutes=SLOT_MINUTES)
    raise RuntimeError("no clinic slot found")


def is_active(item: dict, now_epoch: int) -> bool:
    return item.get("status") == "BOOKED" or (
        item.get("status") == "HELD" and int(item.get("expires_at", 0)) > now_epoch
    )


def provider_items(start: datetime, end: datetime) -> dict[str, dict]:
    condition = Key("provider_id").eq(PROVIDER_ID) & Key("start_time").between(key(start), key(end))
    items, kwargs = {}, {"KeyConditionExpression": condition}
    while True:
        page = table().query(**kwargs)
        items.update({i["start_time"]: i for i in page.get("Items", [])})
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def patient_items(patient_id: str) -> list[dict]:
    """The patient's active (booked or unexpired held) items from now on."""
    now_epoch = int(now_utc().timestamp())
    kwargs = {"IndexName": GSI, "KeyConditionExpression": Key("patient_id").eq(patient_id)}
    items = []
    while True:
        page = table().query(**kwargs)
        items.extend(i for i in page.get("Items", []) if is_active(i, now_epoch))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    cutoff = key(clinic_now())
    return [i for i in items if i["start_time"] >= cutoff]


def first_patient_item(patient_id: str, condition) -> dict | None:
    """First of the patient's items matching a filter. Pages through the GSI: a filtered
    query page can come back empty while a later page still holds the match."""
    kwargs = {
        "IndexName": GSI,
        "KeyConditionExpression": Key("patient_id").eq(patient_id),
        "FilterExpression": condition,
    }
    while True:
        page = table().query(**kwargs)
        if page.get("Items"):
            return page["Items"][0]
        if "LastEvaluatedKey" not in page:
            return None
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def free_slots(after: datetime, count: int, patient_id: str = "", include: bool = False) -> list[str]:
    """The next `count` free clinic slots at/after `after` (excluding the patient's own slots)."""
    start = after if include and is_clinic_slot(after) else next_slot(after)
    start = max(start, next_slot(clinic_now()))
    taken = provider_items(start, start + timedelta(days=SEARCH_DAYS))
    now_epoch = int(now_utc().timestamp())
    mine = {i["start_time"] for i in patient_items(patient_id)} if patient_id else set()
    found, cur = [], start
    while len(found) < count and cur < start + timedelta(days=SEARCH_DAYS):
        k = key(cur)
        if is_clinic_slot(cur) and k not in mine and not (k in taken and is_active(taken[k], now_epoch)):
            found.append(k)
        cur = next_slot(cur)
    return found


def normalize_vaccines(value) -> list[str]:
    if isinstance(value, str):
        value = value.replace(" and ", ",").split(",")
    return sorted({str(v).strip() for v in value or [] if str(v).strip()})


def plain(value):
    """DynamoDB Decimals -> int for JSON."""
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, set):
        return sorted(plain(v) for v in value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def appointment_view(item: dict) -> dict:
    return {
        "appointment_id": item.get("appointment_id", ""),
        "start_time": item["start_time"],
        "status": item["status"],
        "vaccines": plain(item.get("vaccines", [])),
        "provider_name": PROVIDER_NAME,
    }


def conflict(reason: str, requested: datetime, patient_id: str, **extra) -> dict:
    return {
        "status": "CONFLICT",
        "reason": reason,
        "start_time": key(requested),
        "alternatives": free_slots(requested, 3, patient_id),
        **extra,
    }


def validate_slot(value: str) -> tuple[datetime | None, dict | None]:
    dt = parse_time(value)
    if dt is None:
        return None, {"status": "INVALID", "reason": "INVALID_TIME_FORMAT", "expected_format": "YYYY-MM-DDTHH:MM"}
    if not is_clinic_slot(dt):
        return None, {
            "status": "INVALID",
            "reason": "OUTSIDE_CLINIC_HOURS",
            "start_time": key(dt),
            "alternatives": free_slots(dt, 3),
        }
    if dt <= clinic_now():
        return None, {"status": "INVALID", "reason": "IN_THE_PAST", "alternatives": free_slots(clinic_now(), 3)}
    return dt, None


_SLOT_FREE = "attribute_not_exists(start_time) OR (#s = :held AND expires_at < :now)"


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def get_available_slots(args: dict) -> dict:
    day = parse_time((args.get("date") or "")[:10] + "T00:00")
    if day is None:
        return {"status": "INVALID", "reason": "INVALID_DATE_FORMAT", "expected_format": "YYYY-MM-DD"}
    first = day.replace(hour=OPEN_HOUR)
    slots = [s for s in free_slots(first, 16, include=True) if s.startswith(key(day)[:10])]
    result = {"provider_name": PROVIDER_NAME, "date": key(day)[:10], "slots": slots}
    if not slots:
        result["next_available"] = free_slots(first, 3, include=True)
    return result


def get_patient_appointments(args: dict) -> dict:
    patient_id = args["patient_id"]
    items = sorted(patient_items(patient_id), key=lambda i: i["start_time"])
    return {"patient_id": patient_id, "appointments": [appointment_view(i) for i in items]}


def hold_slot(args: dict) -> dict:
    patient_id = args["patient_id"]
    vaccines = normalize_vaccines(args.get("vaccines"))
    dt, error = validate_slot(args.get("start_time", ""))
    if error:
        return error
    slot = key(dt)
    for item in patient_items(patient_id):
        if item["start_time"] == slot and item["status"] == "HELD":
            # Idempotent retry of the caller's own hold.
            return {
                "status": "HELD",
                "hold_id": item["hold_id"],
                "start_time": slot,
                "expires_at": int(item["expires_at"]),
                "provider_name": PROVIDER_NAME,
            }
        if item["start_time"] == slot:
            return conflict(
                "PATIENT_DOUBLE_BOOKED",
                dt,
                patient_id,
                conflicting_appointment_id=item.get("appointment_id", ""),
                conflicting_start_time=slot,
            )
        booked = {v.lower() for v in item.get("vaccines", [])}
        overlap = {v for v in vaccines if v.lower() in booked}
        if item["status"] == "BOOKED" and overlap:
            return conflict(
                "ALREADY_SCHEDULED_FOR_VACCINE",
                dt,
                patient_id,
                conflicting_appointment_id=item.get("appointment_id", ""),
                conflicting_start_time=item["start_time"],
                conflicting_vaccines=sorted(overlap),
            )
    now_epoch = int(now_utc().timestamp())
    hold_id = "hold-" + uuid.uuid4().hex[:10]
    try:
        table().put_item(
            Item={
                "provider_id": PROVIDER_ID,
                "start_time": slot,
                "patient_id": patient_id,
                "hold_id": hold_id,
                "vaccines": vaccines,
                "status": "HELD",
                "expires_at": now_epoch + HOLD_SECONDS,
                "ttl": now_epoch + HOLD_SECONDS + 3600,
            },
            ConditionExpression=_SLOT_FREE,
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":held": "HELD", ":now": now_epoch},
        )
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return conflict("SLOT_TAKEN", dt, patient_id)
    return {
        "status": "HELD",
        "hold_id": hold_id,
        "start_time": slot,
        "expires_at": now_epoch + HOLD_SECONDS,
        "provider_name": PROVIDER_NAME,
    }


def book_appointment(args: dict) -> dict:
    patient_id, hold_id = args["patient_id"], args.get("hold_id", "")
    now_epoch = int(now_utc().timestamp())
    item = first_patient_item(patient_id, Attr("hold_id").eq(hold_id)) if hold_id else None
    if item is None:
        return {"status": "FAILED", "reason": "HOLD_NOT_FOUND", "hold_id": hold_id}
    if item["status"] == "BOOKED":
        return {"status": "BOOKED", "hold_id": hold_id, **appointment_view(item)}
    appointment_id = "appt-" + uuid.uuid4().hex[:10]
    try:
        table().update_item(
            Key={"provider_id": PROVIDER_ID, "start_time": item["start_time"]},
            UpdateExpression="SET #s = :booked, appointment_id = :a, booked_at = :now, expires_at = :zero REMOVE #ttl",
            ConditionExpression="hold_id = :h AND patient_id = :p AND #s = :held AND expires_at > :now",
            ExpressionAttributeNames={"#s": "status", "#ttl": "ttl"},
            ExpressionAttributeValues={
                ":booked": "BOOKED",
                ":held": "HELD",
                ":a": appointment_id,
                ":h": hold_id,
                ":p": patient_id,
                ":now": now_epoch,
                ":zero": 0,
            },
        )
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return {"status": "FAILED", "reason": "HOLD_EXPIRED", "hold_id": hold_id}
    return {
        "status": "BOOKED",
        "hold_id": hold_id,
        "appointment_id": appointment_id,
        "start_time": item["start_time"],
        "vaccines": plain(item.get("vaccines", [])),
        "provider_name": PROVIDER_NAME,
    }


def find_booking(patient_id: str, appointment_id: str) -> dict | None:
    if not appointment_id:
        return None
    return first_patient_item(patient_id, Attr("appointment_id").eq(appointment_id) & Attr("status").eq("BOOKED"))


def reschedule_appointment(args: dict) -> dict:
    patient_id, appointment_id = args["patient_id"], args.get("appointment_id", "")
    old = find_booking(patient_id, appointment_id)
    if old is None:
        return {"status": "FAILED", "reason": "APPOINTMENT_NOT_FOUND", "appointment_id": appointment_id}
    dt, error = validate_slot(args.get("new_start_time", ""))
    if error:
        return error
    if key(dt) == old["start_time"]:
        return {"status": "RESCHEDULED", **appointment_view(old)}
    now_epoch = int(now_utc().timestamp())
    new_item = {**old, "start_time": key(dt), "rescheduled_from": old["start_time"], "booked_at": now_epoch}
    try:
        # The resource's client serializes plain Python values itself.
        table().meta.client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": TABLE_NAME,
                        "Item": new_item,
                        "ConditionExpression": _SLOT_FREE,
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":held": "HELD", ":now": now_epoch},
                    }
                },
                {
                    "Delete": {
                        "TableName": TABLE_NAME,
                        "Key": {"provider_id": PROVIDER_ID, "start_time": old["start_time"]},
                        "ConditionExpression": "patient_id = :p AND appointment_id = :a AND #s = :booked",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {
                            ":p": patient_id,
                            ":a": appointment_id,
                            ":booked": "BOOKED",
                        },
                    }
                },
            ]
        )
    except ClientError as err:
        if err.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        reasons = [r.get("Code") for r in err.response.get("CancellationReasons", [])]
        if reasons and reasons[0] == "ConditionalCheckFailed":
            return conflict("SLOT_TAKEN", dt, patient_id, appointment_id=appointment_id)
        return {"status": "FAILED", "reason": "APPOINTMENT_CHANGED", "appointment_id": appointment_id}
    return {
        "status": "RESCHEDULED",
        "appointment_id": appointment_id,
        "previous_start_time": old["start_time"],
        "start_time": key(dt),
        "vaccines": plain(old.get("vaccines", [])),
        "provider_name": PROVIDER_NAME,
    }


def cancel_appointment(args: dict) -> dict:
    patient_id, appointment_id = args["patient_id"], args.get("appointment_id", "")
    old = find_booking(patient_id, appointment_id)
    if old is None:
        return {"status": "FAILED", "reason": "APPOINTMENT_NOT_FOUND", "appointment_id": appointment_id}
    try:
        table().delete_item(
            Key={"provider_id": PROVIDER_ID, "start_time": old["start_time"]},
            ConditionExpression="patient_id = :p AND appointment_id = :a",
            ExpressionAttributeValues={":p": patient_id, ":a": appointment_id},
        )
    except ClientError as err:
        if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return {"status": "FAILED", "reason": "APPOINTMENT_CHANGED", "appointment_id": appointment_id}
    return {"status": "CANCELLED", "appointment_id": appointment_id, "start_time": old["start_time"]}


TOOLS = {
    "getAvailableSlots": get_available_slots,
    "getPatientAppointments": get_patient_appointments,
    "holdSlot": hold_slot,
    "bookAppointment": book_appointment,
    "rescheduleAppointment": reschedule_appointment,
    "cancelAppointment": cancel_appointment,
}


def handler(event, context):
    full_name = context.client_context.custom["bedrockAgentCoreToolName"]
    tool = full_name.split("___", 1)[-1]
    logger.info(json.dumps({"tool": tool, "patient_id": event.get("patient_id")}))
    if tool not in TOOLS:
        return {"error": f"Unknown tool {tool}"}
    if tool != "getAvailableSlots" and not event.get("patient_id"):
        return {"status": "INVALID", "reason": "PATIENT_ID_REQUIRED"}
    result = TOOLS[tool](event)
    logger.info(json.dumps({"tool": tool, "status": result.get("status"), "reason": result.get("reason")}))
    return result
