"""Unit tests for the CalendarTools Lambda (moto DynamoDB, frozen clinic clock)."""

import importlib.util
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["CALENDAR_TABLE"] = "healthcare-calendar-test"

_spec = importlib.util.spec_from_file_location(
    "calendar_tools", Path(__file__).parents[1] / "lambda" / "calendar_tools" / "index.py"
)
cal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal)

# Monday 2027-01-11 08:00 clinic time (frozen); epoch clock follows it.
CLINIC_NOW = datetime(2027, 1, 11, 8, 0)
UTC_NOW = datetime(2027, 1, 11, 14, 0, tzinfo=UTC)
CHILD, OTHER = "pediatric-patient-001", "pediatric-patient-002"


def call(tool, **args):
    custom = {"bedrockAgentCoreToolName": f"CalendarTools___{tool}"}
    ctx = SimpleNamespace(client_context=SimpleNamespace(custom=custom))
    return cal.handler(args, ctx)


@pytest.fixture
def clock(monkeypatch):
    state = {"utc": UTC_NOW}
    monkeypatch.setattr(cal, "now_utc", lambda: state["utc"])
    monkeypatch.setattr(cal, "clinic_now", lambda: CLINIC_NOW + (state["utc"] - UTC_NOW))
    return state


@pytest.fixture
def ddb(clock):
    with mock_aws():
        client = boto3.client("dynamodb")
        client.create_table(
            TableName=cal.TABLE_NAME,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": n, "AttributeType": "S"} for n in ("provider_id", "start_time", "patient_id")
            ],
            KeySchema=[
                {"AttributeName": "provider_id", "KeyType": "HASH"},
                {"AttributeName": "start_time", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": cal.GSI,
                    "KeySchema": [
                        {"AttributeName": "patient_id", "KeyType": "HASH"},
                        {"AttributeName": "start_time", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        cal._table = None
        yield boto3.resource("dynamodb").Table(cal.TABLE_NAME)
        cal._table = None


def owner(start):
    table = boto3.resource("dynamodb").Table(cal.TABLE_NAME)
    item = table.get_item(Key={"provider_id": cal.PROVIDER_ID, "start_time": start})
    return item.get("Item", {}).get("patient_id")


def book(patient, start, vaccines=("MMR",)):
    hold = call("holdSlot", patient_id=patient, start_time=start, vaccines=list(vaccines))
    assert hold["status"] == "HELD", hold
    booked = call("bookAppointment", patient_id=patient, hold_id=hold["hold_id"])
    assert booked["status"] == "BOOKED", booked
    return booked


def test_hold_then_book(ddb):
    hold = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR", "Varicella"])
    assert hold["status"] == "HELD" and hold["hold_id"].startswith("hold-")
    booked = call("bookAppointment", patient_id=CHILD, hold_id=hold["hold_id"])
    assert booked["status"] == "BOOKED" and booked["start_time"] == "2027-01-12T10:00"
    item = ddb.get_item(Key={"provider_id": cal.PROVIDER_ID, "start_time": "2027-01-12T10:00"})["Item"]
    assert item["status"] == "BOOKED" and item["patient_id"] == CHILD and "ttl" not in item
    appts = call("getPatientAppointments", patient_id=CHILD)["appointments"]
    assert [a["appointment_id"] for a in appts] == [booked["appointment_id"]]


def test_slot_taken_offers_next_three_free_slots(ddb):
    book(OTHER, "2027-01-12T10:00")
    book(OTHER, "2027-01-12T10:30", vaccines=["Influenza"])
    res = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    assert res["status"] == "CONFLICT" and res["reason"] == "SLOT_TAKEN"
    assert res["alternatives"] == ["2027-01-12T11:00", "2027-01-12T11:30", "2027-01-12T12:00"]


def test_alternatives_roll_over_to_next_clinic_day(ddb):
    for t in ("16:00", "16:30"):
        book(OTHER if t == "16:00" else "other-patient-9", f"2027-01-15T{t}", vaccines=[t])
    res = call("holdSlot", patient_id=CHILD, start_time="2027-01-15T16:30", vaccines=["MMR"])
    # Friday 16:30 taken -> next slots are Monday morning.
    assert res["alternatives"] == ["2027-01-18T09:00", "2027-01-18T09:30", "2027-01-18T10:00"]


def test_patient_double_booked(ddb):
    booked = book(CHILD, "2027-01-12T10:00", vaccines=["Influenza"])
    res = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    assert res["reason"] == "PATIENT_DOUBLE_BOOKED"
    assert res["conflicting_appointment_id"] == booked["appointment_id"]


def test_already_scheduled_for_vaccine(ddb):
    booked = book(CHILD, "2027-01-13T09:00", vaccines=["MMR", "Varicella"])
    res = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["mmr"])
    assert res["status"] == "CONFLICT" and res["reason"] == "ALREADY_SCHEDULED_FOR_VACCINE"
    assert res["conflicting_appointment_id"] == booked["appointment_id"]
    assert res["conflicting_start_time"] == "2027-01-13T09:00"


def test_outside_clinic_hours_and_past(ddb):
    assert call("holdSlot", patient_id=CHILD, start_time="2027-01-16T10:00")["reason"] == "OUTSIDE_CLINIC_HOURS"
    assert call("holdSlot", patient_id=CHILD, start_time="2027-01-12T17:00")["reason"] == "OUTSIDE_CLINIC_HOURS"
    assert call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:15")["reason"] == "OUTSIDE_CLINIC_HOURS"
    assert call("holdSlot", patient_id=CHILD, start_time="2027-01-08T10:00")["reason"] == "IN_THE_PAST"
    assert call("holdSlot", patient_id=CHILD, start_time="tomorrow")["reason"] == "INVALID_TIME_FORMAT"


def test_hold_is_idempotent_and_blocks_others(ddb):
    first = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    again = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    assert again["hold_id"] == first["hold_id"]
    assert call("holdSlot", patient_id=OTHER, start_time="2027-01-12T10:00")["reason"] == "SLOT_TAKEN"


def test_hold_expiry(ddb, clock):
    hold = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    clock["utc"] += timedelta(seconds=cal.HOLD_SECONDS + 1)
    assert call("bookAppointment", patient_id=CHILD, hold_id=hold["hold_id"])["reason"] == "HOLD_EXPIRED"
    # The expired hold no longer blocks the slot.
    taken = call("holdSlot", patient_id=OTHER, start_time="2027-01-12T10:00", vaccines=["Influenza"])
    assert taken["status"] == "HELD"


def test_book_requires_own_hold(ddb):
    hold = call("holdSlot", patient_id=CHILD, start_time="2027-01-12T10:00", vaccines=["MMR"])
    assert call("bookAppointment", patient_id=OTHER, hold_id=hold["hold_id"])["reason"] == "HOLD_NOT_FOUND"
    assert call("bookAppointment", patient_id=CHILD, hold_id="hold-made-up")["reason"] == "HOLD_NOT_FOUND"


def test_reschedule_is_transactional(ddb):
    appt = book(CHILD, "2027-01-12T10:00")["appointment_id"]
    book(OTHER, "2027-01-12T11:00", vaccines=["Influenza"])
    clash = call("rescheduleAppointment", patient_id=CHILD, appointment_id=appt, new_start_time="2027-01-12T11:00")
    assert clash["status"] == "CONFLICT" and clash["reason"] == "SLOT_TAKEN"
    # Nothing moved: old booking intact, other patient's booking intact.
    assert owner("2027-01-12T10:00") == CHILD and owner("2027-01-12T11:00") == OTHER
    moved = call("rescheduleAppointment", patient_id=CHILD, appointment_id=appt, new_start_time="2027-01-12T14:00")
    assert moved["status"] == "RESCHEDULED" and moved["previous_start_time"] == "2027-01-12T10:00"
    assert "Item" not in ddb.get_item(Key={"provider_id": cal.PROVIDER_ID, "start_time": "2027-01-12T10:00"})
    new = ddb.get_item(Key={"provider_id": cal.PROVIDER_ID, "start_time": "2027-01-12T14:00"})["Item"]
    assert new["appointment_id"] == appt and new["status"] == "BOOKED"


def test_owner_checks(ddb):
    booked = book(CHILD, "2027-01-12T10:00")
    appt = booked["appointment_id"]
    assert call("cancelAppointment", patient_id=OTHER, appointment_id=appt)["reason"] == "APPOINTMENT_NOT_FOUND"
    resched = call("rescheduleAppointment", patient_id=OTHER, appointment_id=appt, new_start_time="2027-01-12T14:00")
    assert resched["reason"] == "APPOINTMENT_NOT_FOUND"
    assert call("cancelAppointment", patient_id=CHILD, appointment_id=appt)["status"] == "CANCELLED"
    assert call("getPatientAppointments", patient_id=CHILD)["appointments"] == []


def test_available_slots(ddb):
    book(OTHER, "2027-01-12T09:00")
    slots = call("getAvailableSlots", date="2027-01-12")["slots"]
    assert slots[0] == "2027-01-12T09:30" and len(slots) == 15
    weekend = call("getAvailableSlots", date="2027-01-16")
    assert weekend["slots"] == [] and weekend["next_available"][0] == "2027-01-18T09:00"


def test_patient_id_required(ddb):
    assert call("holdSlot", start_time="2027-01-12T10:00")["reason"] == "PATIENT_ID_REQUIRED"


def test_lookups_page_through_filtered_gsi_results(ddb, monkeypatch):
    first = book(CHILD, "2027-01-12T09:00")
    second = book(CHILD, "2027-01-12T15:00", vaccines=["Influenza"])
    real_query = cal.table().query
    calls = []

    def one_item_per_page(**kwargs):
        # Simulate DynamoDB returning a filtered page with no matches plus a LastEvaluatedKey.
        calls.append(kwargs)
        return real_query(Limit=1, **kwargs)

    monkeypatch.setattr(cal.table(), "query", one_item_per_page)
    moved = call(
        "rescheduleAppointment",
        patient_id=CHILD,
        appointment_id=second["appointment_id"],
        new_start_time="2027-01-13T09:00",
    )
    assert moved["status"] == "RESCHEDULED", moved
    assert any("ExclusiveStartKey" in c for c in calls)
    cancelled = call("cancelAppointment", patient_id=CHILD, appointment_id=first["appointment_id"])
    assert cancelled["status"] == "CANCELLED"


def test_empty_ids_are_not_found(ddb):
    assert call("bookAppointment", patient_id=CHILD, hold_id="")["reason"] == "HOLD_NOT_FOUND"
    assert call("cancelAppointment", patient_id=CHILD, appointment_id="")["reason"] == "APPOINTMENT_NOT_FOUND"
