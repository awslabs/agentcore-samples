"""ApplicationTool Lambda: create an insurance application.

The Gateway calls this function with the tool arguments as the event. The
guardrail policies scan the `message` argument before the call reaches here.
"""

import time

ELIGIBLE_REGIONS = {"US", "CA", "UK", "EU", "AU"}


def handler(event, context):
    applicant_region = event.get("applicant_region") or "UNKNOWN"
    coverage_amount = event.get("coverage_amount") or 0
    message = event.get("message") or ""

    if applicant_region not in ELIGIBLE_REGIONS:
        return {
            "application_id": None,
            "status": "REJECTED",
            "reason": f"Region {applicant_region} is not eligible for coverage",
        }

    application_id = f"APP-{int(time.time() * 1000)}-{applicant_region}"
    return {
        "application_id": application_id,
        "status": "CREATED",
        "applicant_region": applicant_region,
        "coverage_amount": coverage_amount,
        "notes_received": len(message) > 0,
        "summary": f"Application {application_id} created for {applicant_region} region with ${coverage_amount:,} coverage",
    }
