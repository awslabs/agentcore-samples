"""Cognito pre-token-generation trigger (V2_0) for the healthcare voice agent.

Adds the claims the Dogwood policies read with principal.getTag(...):
  role          guardian | patient | inactive   (admin-only custom:role attribute)
  patient_id    the caller's own FHIR Patient id  (admin-only custom:patient_id attribute)
  dependent_1..4  FHIR Patient ids the caller is guardian of

Dependents are derived server-side from HealthLake RelatedPerson resources, never from
client input. Cedar sees array claims as a single string, so they are emitted as scalar
slots (dependent_N). Logs carry user and patient ids only.
"""

import json
import logging
import os
import re
import urllib.parse
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ENDPOINT = os.environ.get("HEALTHLAKE_ENDPOINT", "").rstrip("/") + "/"
REGION = os.environ.get("AWS_REGION", "us-east-1")
GUARDIAN_SYSTEM = "urn:healthcare-voice:guardian-patient-id"
MAX_DEPENDENTS = 4
ROLES = {"guardian", "patient", "inactive"}
_session = boto3.Session()


def dependents_of(patient_id: str) -> list[str]:
    """Children linked to this guardian through active RelatedPerson resources."""
    params = {"identifier": f"{GUARDIAN_SYSTEM}|{patient_id}", "active": "true", "_count": "20"}
    url = ENDPOINT + "RelatedPerson?" + urllib.parse.urlencode(params)
    request = AWSRequest(method="GET", url=url, headers={"Accept": "application/fhir+json"})
    SigV4Auth(_session.get_credentials().get_frozen_credentials(), "healthlake", REGION).add_auth(request)
    req = urllib.request.Request(url, headers=dict(request.headers), method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310 - fixed https HealthLake endpoint
        bundle = json.loads(resp.read())
    children = []
    for entry in bundle.get("entry", []):
        ref = entry.get("resource", {}).get("patient", {}).get("reference", "")
        if ref.startswith("Patient/") and ref[8:] not in children:
            children.append(ref[8:])
    return sorted(children)[:MAX_DEPENDENTS]


def handler(event, context):
    attrs = event.get("request", {}).get("userAttributes", {})
    role = attrs.get("custom:role", "")
    patient_id = attrs.get("custom:patient_id", "")
    claims = {}
    if role in ROLES:
        claims["role"] = role
    if re.fullmatch(r"[A-Za-z0-9\-.]{1,64}", patient_id):
        claims["patient_id"] = patient_id
        if role == "guardian":
            try:
                for i, child in enumerate(dependents_of(patient_id), start=1):
                    claims[f"dependent_{i}"] = child
            except Exception as exc:  # noqa: BLE001 - fail closed: no dependent claims, login still works
                logger.warning("RelatedPerson lookup failed (%s)", type(exc).__name__)
    logger.info(json.dumps({"user": event.get("userName"), "claims": sorted(claims)}))
    event["response"]["claimsAndScopeOverrideDetails"] = {
        "accessTokenGeneration": {"claimsToAddOrOverride": claims},
        "idTokenGeneration": {"claimsToAddOrOverride": claims},
    }
    return event
