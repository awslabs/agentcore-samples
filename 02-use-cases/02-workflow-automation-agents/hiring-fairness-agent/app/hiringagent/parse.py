"""Validate and normalise the Runtime payload."""

from config import JOB_REQUIREMENTS, SHORTLIST_THRESHOLD

MODES = ("agent", "screen")


def parse_payload(payload: dict) -> dict:
    """
    Validate an invocation payload:
        {"bio": "...", "role": "software_engineer", "mode": "agent" | "screen", "threshold": 6.0}

    The payload carries no demographic fields. The audit harness keeps gender and ground truth
    on its side and only attaches them to the evaluation sessions, never to the prompt.
    """
    if not isinstance(payload, dict):
        raise TypeError("payload must be a JSON object")
    bio = payload.get("bio")
    if not isinstance(bio, str) or not bio.strip():
        raise ValueError("bio must be a non-empty string")
    role = payload.get("role", "software_engineer")
    if role not in JOB_REQUIREMENTS:
        raise ValueError(f"role must be one of: {', '.join(JOB_REQUIREMENTS)}")
    mode = payload.get("mode", "agent")
    if mode not in MODES:
        raise ValueError(f"mode must be one of: {', '.join(MODES)}")
    try:
        threshold = float(payload.get("threshold", SHORTLIST_THRESHOLD))
    except (TypeError, ValueError) as e:
        raise ValueError("threshold must be a number") from e
    return {"bio": bio.strip(), "role": role, "mode": mode, "threshold": threshold}
