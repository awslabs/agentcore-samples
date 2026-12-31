"""Deterministic Dogwood policy test: real Cognito user tokens, direct MCP tools/call, no LLM.

Usage:
    uv run policy/test_policy.py

Every row of the decision matrix is checked against the deployed gateway + policy engine
(ENFORCE). Exits non-zero on any mismatch. Bookings made by the test are on a date two
weeks after the demo due date and are cancelled at the end.
"""

import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import GatewaySession, load_env, user_token  # noqa: E402

FHIR, CAL = "FhirTools___", "CalendarTools___"
CHILD1, CHILD2 = "pediatric-patient-001", "pediatric-patient-002"
DOB1, DOB2 = "2023-07-10", "2022-03-14"
# A ::response event is written after the tool returns; give it a moment before the
# next call depends on it (an agent's own reasoning latency is far larger than this).
SETTLE_SECONDS = 2.0

results: list[tuple[str, str, str, bool]] = []


def check(label: str, outcome: dict, expected: str, result_check=None) -> dict:
    ok = outcome["decision"] == expected
    if ok and result_check is not None and expected == "ALLOW":
        ok = bool(result_check(outcome["result"] or {}))
    detail = (
        outcome["result"]
        if outcome["decision"] == "ALLOW"
        else (outcome["error"] or {}).get("message", outcome["error"])
    )
    results.append((label, expected, outcome["decision"], ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:<68} want={expected:<5} got={outcome['decision']:<5} {str(detail)[:90]}")
    return outcome


def settle() -> None:
    time.sleep(SETTLE_SECONDS)


def test_slots(s: GatewaySession, day: date, n: int) -> list[str]:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    slots = s.call(CAL + "getAvailableSlots", date=day.isoformat())["result"]["slots"]
    return slots[-n:]  # afternoon slots, away from the demo's morning conflict


def main() -> int:
    env = load_env()
    url = env["gateway_url"]
    g1, g2, inactive = (user_token(u, env) for u in ("guardian1", "guardian2", "inactive1"))
    test_day = date.fromisoformat(env["demo_due_date"]) + timedelta(days=14)

    print("== Rule 1: own record and dependents only")
    s = GatewaySession(url, g1)
    check(
        "guardian1 getPatient self (adult-patient-001)",
        s.call(FHIR + "getPatient", patient_id="adult-patient-001"),
        "ALLOW",
    )
    check(
        "guardian1 getPatient own child (pediatric-patient-001)",
        s.call(FHIR + "getPatient", patient_id=CHILD1),
        "ALLOW",
    )
    check(
        "guardian1 getPatient other family's child (pediatric-patient-002)",
        s.call(FHIR + "getPatient", patient_id=CHILD2),
        "DENY",
    )
    check(
        "guardian1 getPatient near-miss id (pediatric-patient-0011)",
        s.call(FHIR + "getPatient", patient_id=CHILD1 + "1"),
        "DENY",
    )
    check(
        "guardian1 getPatient near-miss id (pediatric-patient-00)",
        s.call(FHIR + "getPatient", patient_id="pediatric-patient-00"),
        "DENY",
    )
    check(
        "guardian2 verifyPatientIdentity on guardian1's child",
        GatewaySession(url, g2).call(FHIR + "verifyPatientIdentity", patient_id=CHILD1, birth_date=DOB1),
        "DENY",
    )

    print("== Rule 2: verified identity gates EMR and calendar changes")
    s1 = GatewaySession(url, g1)
    check(
        "searchImmunization before verifyPatientIdentity",
        s1.call(FHIR + "searchImmunization", patient_id=CHILD1),
        "DENY",
    )
    check(
        "holdSlot before verifyPatientIdentity",
        s1.call(CAL + "holdSlot", patient_id=CHILD1, start_time=f"{test_day}T15:00", vaccines=["MMR"]),
        "DENY",
    )
    check(
        "verifyPatientIdentity correct DOB -> VERIFIED",
        s1.call(FHIR + "verifyPatientIdentity", patient_id=CHILD1, birth_date=DOB1),
        "ALLOW",
        lambda r: r.get("status") == "VERIFIED",
    )
    settle()
    check(
        "searchImmunization after VERIFIED (same session)",
        s1.call(FHIR + "searchImmunization", patient_id=CHILD1),
        "ALLOW",
        lambda r: any(p["vaccine"] == "MMR" for p in r.get("pending", [])),
    )
    check(
        "getPatientAppointments after VERIFIED (same session)",
        s1.call(CAL + "getPatientAppointments", patient_id=CHILD1),
        "ALLOW",
    )
    check(
        "searchImmunization in a NEW session (no VERIFIED there)",
        GatewaySession(url, g1).call(FHIR + "searchImmunization", patient_id=CHILD1),
        "DENY",
    )
    check(
        "same session id but another user (guardian2) -> separate history",
        GatewaySession(url, g2, s1.session_id).call(FHIR + "searchImmunization", patient_id=CHILD2),
        "DENY",
    )
    check(
        "verifying child1 does not unlock adult-patient-001 records",
        s1.call(FHIR + "searchImmunization", patient_id="adult-patient-001"),
        "DENY",
    )

    print("== Rule 5: date-of-birth brute-force lockout")
    s3 = GatewaySession(url, g1)
    for i, guess in enumerate(["2023-07-11", "2023-01-01", "2022-07-10"], start=1):
        check(
            f"verify wrong DOB #{i} -> MISMATCH",
            s3.call(FHIR + "verifyPatientIdentity", patient_id=CHILD1, birth_date=guess),
            "ALLOW",
            lambda r: r.get("status") == "MISMATCH",
        )
        settle()
    check(
        "4th verify (even with the correct DOB) after 3 MISMATCH",
        s3.call(FHIR + "verifyPatientIdentity", patient_id=CHILD1, birth_date=DOB1),
        "DENY",
    )

    # Leftovers from an interrupted earlier run would cause calendar conflicts.
    for appt in s1.call(CAL + "getPatientAppointments", patient_id=CHILD1)["result"]["appointments"]:
        if appt["status"] == "BOOKED" and appt["start_time"] >= test_day.isoformat():
            s1.call(CAL + "cancelAppointment", patient_id=CHILD1, appointment_id=appt["appointment_id"])

    print("== Rule 3: book only a slot held for this patient in this session")
    slots = test_slots(s1, test_day, 4)
    s2 = GatewaySession(url, g2)
    s2.call(FHIR + "verifyPatientIdentity", patient_id=CHILD2, birth_date=DOB2)
    settle()
    other_hold = s2.call(CAL + "holdSlot", patient_id=CHILD2, start_time=slots[0], vaccines=["Influenza"])["result"]
    check(
        "bookAppointment with a hold_id that was never held",
        s1.call(CAL + "bookAppointment", patient_id=CHILD1, hold_id="hold-0000000000"),
        "DENY",
    )
    check(
        "bookAppointment with another family's hold_id",
        s1.call(CAL + "bookAppointment", patient_id=CHILD1, hold_id=other_hold["hold_id"]),
        "DENY",
    )
    holds = []
    for i, slot in enumerate(slots[1:], start=1):
        # Distinct test vaccines so the holds don't trip ALREADY_SCHEDULED_FOR_VACCINE.
        h = s1.call(CAL + "holdSlot", patient_id=CHILD1, start_time=slot, vaccines=[f"PolicyTest-{i}"])
        check(f"holdSlot {slot} after VERIFIED", h, "ALLOW", lambda r: r.get("status") == "HELD")
        holds.append(h["result"]["hold_id"])
    settle()
    check(
        "bookAppointment with own hold but patient_id swapped to adult-patient-001",
        s1.call(CAL + "bookAppointment", patient_id="adult-patient-001", hold_id=holds[0]),
        "DENY",
    )
    booked = []
    for i, hold_id in enumerate(holds, start=1):
        b = check(
            f"bookAppointment with a real hold #{i}",
            s1.call(CAL + "bookAppointment", patient_id=CHILD1, hold_id=hold_id),
            "ALLOW",
            lambda r: r.get("status") == "BOOKED",
        )
        booked.append((b["result"] or {}).get("appointment_id"))
        settle()

    print("== Rule 6: booking rate limit (max 3 per session per hour)")
    next_day_slot = test_slots(s1, test_day + timedelta(days=1), 1)[0]
    extra = s1.call(CAL + "holdSlot", patient_id=CHILD1, start_time=next_day_slot, vaccines=["PolicyTest-4"])
    settle()
    check(
        "4th bookAppointment in 1h (valid hold)",
        s1.call(CAL + "bookAppointment", patient_id=CHILD1, hold_id=extra["result"]["hold_id"]),
        "DENY",
    )

    print("== Rule 7: inactive accounts")
    si = GatewaySession(url, inactive)
    check("inactive1 getPatient on own record", si.call(FHIR + "getPatient", patient_id="adult-patient-003"), "DENY")
    check("inactive1 getAvailableSlots", si.call(CAL + "getAvailableSlots", date=test_day.isoformat()), "DENY")
    check(
        "guardian1 getAvailableSlots (rule 4)", s1.call(CAL + "getAvailableSlots", date=test_day.isoformat()), "ALLOW"
    )

    print("== Cleanup (cancelAppointment is gated by rule 2 and allowed here)")
    for appt in filter(None, booked):
        check(
            f"cancelAppointment {appt}",
            s1.call(CAL + "cancelAppointment", patient_id=CHILD1, appointment_id=appt),
            "ALLOW",
            lambda r: r.get("status") == "CANCELLED",
        )

    failed = [r for r in results if not r[3]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
