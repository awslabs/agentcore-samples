"""Load the demo data: FHIR resources, Dr. Patel's calendar seed and the Cognito test users.

Usage:
    uv run create_test_data.py                   # idempotent (PUT by id, overwrite seed slots)
    uv run create_test_data.py --reset-calendar  # also delete the demo children's appointments

* Two families: adult-patient-001 (Jane) -> pediatric-patient-001 (John) and
  adult-patient-002 (Maria) -> pediatric-patient-002 (Sofia), linked by RelatedPerson.
* John's pending MMR and Varicella are due on DUE_DATE (next weekday at least 7 days out).
* "Other patients" are booked 09:00-11:30 on DUE_DATE, so asking for the due date morning
  produces a deterministic SLOT_TAKEN conflict.
* Cognito users guardian1, guardian2 (role guardian) and inactive1 (role inactive) get random
  passwords stored only in the git-ignored .env.
"""

import argparse
import json
import secrets
import string
from datetime import date, timedelta

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from common import SAMPLE_DIR, fhir_request, load_env, session, update_env

PROVIDER_ID = "practitioner-001"
USERS = {
    "guardian1": {"patient_id": "adult-patient-001", "role": "guardian", "name": "Jane Doe"},
    "guardian2": {"patient_id": "adult-patient-002", "role": "guardian", "name": "Maria Garcia"},
    "inactive1": {"patient_id": "adult-patient-003", "role": "inactive", "name": "Robert Lee"},
}
SEED_TIMES = ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"]
DEMO_PATIENTS = ["pediatric-patient-001", "pediatric-patient-002"]


def due_date(today: date) -> date:
    day = today + timedelta(days=7)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def load_fhir(due: date) -> None:
    for name in ("patient", "practitioner", "related_person", "immunization"):
        text = (SAMPLE_DIR / "test_data" / f"{name}.json").read_text().replace("{{DUE_DATE}}", due.isoformat())
        for entry in json.loads(text)["entry"]:
            res = entry["resource"]
            resp = fhir_request("PUT", f"{res['resourceType']}/{res['id']}", res)
            if resp.status_code not in (200, 201):
                raise SystemExit(f"PUT {res['resourceType']}/{res['id']} failed: {resp.status_code} {resp.text[:300]}")
            print(f"  PUT {res['resourceType']}/{res['id']} -> {resp.status_code}")


def seed_calendar(table, due: date, reset: bool) -> None:
    if reset:
        for pid in DEMO_PATIENTS:
            items = table.query(IndexName="patient_id-index", KeyConditionExpression=Key("patient_id").eq(pid))["Items"]
            for item in items:
                table.delete_item(Key={"provider_id": item["provider_id"], "start_time": item["start_time"]})
                print(f"  deleted {pid} {item['start_time']}")
    for i, hhmm in enumerate(SEED_TIMES, start=1):
        table.put_item(
            Item={
                "provider_id": PROVIDER_ID,
                "start_time": f"{due.isoformat()}T{hhmm}",
                "patient_id": f"other-patient-{i:03d}",
                "appointment_id": f"appt-seed-{i:03d}",
                "vaccines": ["Influenza"],
                "status": "BOOKED",
                "expires_at": 0,
            }
        )
    print(f"  seeded {len(SEED_TIMES)} bookings on {due} {SEED_TIMES[0]}-{SEED_TIMES[-1]}")


def random_password() -> str:
    alphabet = string.ascii_letters + string.digits
    core = "".join(secrets.choice(alphabet) for _ in range(16))
    return f"Hc-{core}9a!"


def ensure_users(idp, pool_id: str, env: dict) -> dict:
    passwords = {}
    for username, profile in USERS.items():
        attrs = [
            {"Name": "name", "Value": profile["name"]},
            {"Name": "custom:patient_id", "Value": profile["patient_id"]},
            {"Name": "custom:role", "Value": profile["role"]},
        ]
        try:
            idp.admin_create_user(UserPoolId=pool_id, Username=username, UserAttributes=attrs, MessageAction="SUPPRESS")
            print(f"  created user {username}")
        except ClientError as err:
            if err.response["Error"]["Code"] != "UsernameExistsException":
                raise
            idp.admin_update_user_attributes(UserPoolId=pool_id, Username=username, UserAttributes=attrs)
        password = env.get(f"password_{username}") or random_password()
        idp.admin_set_user_password(UserPoolId=pool_id, Username=username, Password=password, Permanent=True)
        passwords[f"password_{username}"] = password
    return passwords


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset-calendar", action="store_true", help="delete the demo children's appointments")
    args = parser.parse_args()
    env = load_env()
    due = due_date(date.today())

    print("FHIR resources")
    load_fhir(due)
    print("Calendar")
    seed_calendar(session().resource("dynamodb").Table(env["calendar_table"]), due, args.reset_calendar)
    print("Cognito users")
    passwords = ensure_users(session().client("cognito-idp"), env["cognito_user_pool_id"], env)
    update_env(demo_due_date=due.isoformat(), **passwords)
    print(f"Done. Demo due date {due}; test-user passwords are in .env")


if __name__ == "__main__":
    main()
