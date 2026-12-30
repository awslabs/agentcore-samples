"""AgentCore Gateway Lambda target `FhirTools`: read-only HealthLake (FHIR R4) tools.

Tools: getPatient, verifyPatientIdentity, searchImmunization.

Who may call which tool for which patient is decided by the Dogwood policies on the
Gateway, not here. This function only shapes FHIR data into small, flat results:
  * flat outputs so Dogwood `output.<field>` predicates can match them, and
  * verifyPatientIdentity never returns the stored birth date.
Logs carry tool names and resource IDs only (no PHI).
"""

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ENDPOINT = os.environ.get("HEALTHLAKE_ENDPOINT", "").rstrip("/") + "/"
REGION = os.environ.get("AWS_REGION", "us-east-1")
_session = boto3.Session()

PATIENT_ID_RE = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")


class ToolError(Exception):
    """An expected, user-facing failure (bad input, not found)."""


# ---------------------------------------------------------------------------
# HealthLake access (SigV4-signed FHIR REST)
# ---------------------------------------------------------------------------


def fhir_get(path: str, params: dict | None = None) -> dict:
    url = ENDPOINT + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = AWSRequest(method="GET", url=url, headers={"Accept": "application/fhir+json"})
    SigV4Auth(_session.get_credentials().get_frozen_credentials(), "healthlake", REGION).add_auth(request)
    req = urllib.request.Request(url, headers=dict(request.headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - fixed https HealthLake endpoint
            return json.loads(resp.read())
    except urllib.error.HTTPError as err:
        if err.code in (404, 410):
            raise ToolError("NOT_FOUND") from err
        raise


def read_patient(patient_id: str) -> dict:
    if not PATIENT_ID_RE.match(patient_id or ""):
        raise ToolError("INVALID_PATIENT_ID")
    return fhir_get(f"Patient/{patient_id}")


def display_name(patient: dict) -> tuple[str, str]:
    names = patient.get("name") or [{}]
    official = next((n for n in names if n.get("use") == "official"), names[0])
    given = " ".join(official.get("given", []))
    return given, f"{given} {official.get('family', '')}".strip()


# ---------------------------------------------------------------------------
# Date normalisation (voice transcripts produce many spoken formats)
# ---------------------------------------------------------------------------

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%Y/%m/%d")


def normalize_date(value: str) -> date | None:
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", (value or "").strip(), flags=re.IGNORECASE)
    text = re.sub(r"[,]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def age_text(birth: date, today: date) -> str:
    months = (today.year - birth.year) * 12 + today.month - birth.month - (today.day < birth.day)
    return f"{months // 12} years" if months >= 24 else f"{months} months"


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def get_patient(args: dict) -> dict:
    patient = read_patient(args.get("patient_id", ""))
    given, full = display_name(patient)
    result = {"patient_id": patient["id"], "given_name": given, "name": full, "gender": patient.get("gender", "")}
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", patient.get("birthDate", "")):
        # Age only; the birth date itself is the identity-verification secret. FHIR also allows
        # partial dates ("2019", "2019-04"); those are skipped instead of failing the lookup.
        result["age"] = age_text(date.fromisoformat(patient["birthDate"]), date.today())
    return result


def verify_patient_identity(args: dict) -> dict:
    patient_id = args.get("patient_id", "")
    patient = read_patient(patient_id)
    given = normalize_date(args.get("birth_date", ""))
    stored = patient.get("birthDate")
    matched = bool(given and stored and given.isoformat() == stored)
    # Deterministic comparison; the stored value is never echoed back.
    return {"patient_id": patient["id"], "status": "VERIFIED" if matched else "MISMATCH"}


def search_immunization(args: dict) -> dict:
    patient_id = args.get("patient_id", "")
    read_patient(patient_id)  # 404 -> NOT_FOUND, and validates the id
    bundle = fhir_get("Immunization", {"patient": f"Patient/{patient_id}", "_count": "100"})
    completed, pending = [], []
    for entry in bundle.get("entry", []):
        imm = entry.get("resource", {})
        coding = (imm.get("vaccineCode", {}).get("coding") or [{}])[0]
        vaccine = coding.get("display") or imm.get("vaccineCode", {}).get("text", "unknown")
        when = (imm.get("occurrenceDateTime") or "")[:10]
        if imm.get("status") == "completed":
            completed.append({"vaccine": vaccine, "date": when})
        elif imm.get("status") == "not-done":
            reason = ((imm.get("statusReason") or {}).get("coding") or [{}])[0].get("display", "")
            pending.append({"vaccine": vaccine, "due_date": when, "reason": reason})
    completed.sort(key=lambda x: x["date"])
    pending.sort(key=lambda x: x["due_date"])
    return {"patient_id": patient_id, "completed": completed, "pending": pending}


TOOLS = {
    "getPatient": get_patient,
    "verifyPatientIdentity": verify_patient_identity,
    "searchImmunization": search_immunization,
}


def handler(event, context):
    # Gateway passes the tool name as "<Target>___<tool>" in the client context.
    full_name = context.client_context.custom["bedrockAgentCoreToolName"]
    tool = full_name.split("___", 1)[-1]
    logger.info(json.dumps({"tool": tool, "patient_id": event.get("patient_id")}))
    if tool not in TOOLS:
        return {"error": f"Unknown tool {tool}"}
    try:
        return TOOLS[tool](event)
    except ToolError as err:
        return {"error": str(err), "patient_id": event.get("patient_id", "")}
