"""Centralized configuration. ALL env var reads live here — nowhere else.

Environment variables are declared on the runtime in agentcore/agentcore.json and
injected by the AgentCore CLI (CDK) at deploy time.
"""

import os

# ─── Model and determinism controls ─────────────────────────────────────────
# Pin the model ID: a fairness result only holds for the exact model that produced it.
AGENT_MODEL_ID = os.getenv("AGENT_MODEL_ID", "us.anthropic.claude-sonnet-4-6")
# Greedy decoding for every call. Temperature 0 reduces, but does not remove, run-to-run
# variation on Bedrock, so the batch audit also repeats each screen and keeps the median.
INFERENCE_TEMPERATURE = float(os.getenv("INFERENCE_TEMPERATURE", "0"))

# ─── AWS Region ─────────────────────────────────────────────────────────────
REGION = os.getenv("AWS_REGION", "us-east-1")

# ─── Decision rule ──────────────────────────────────────────────────────────
# One threshold for every applicant. Group-specific cut-offs are not used (and are
# unlawful in US employment selection, Title VII §703(l)).
SHORTLIST_THRESHOLD = float(os.getenv("SHORTLIST_THRESHOLD", "6.0"))
PRIORITY_THRESHOLD = 8.0
WAITLIST_THRESHOLD = 4.0

PROMPT_VERSION = "v1"

# ─── Job requirements per requisition ───────────────────────────────────────
# Keys are Bias in Bios occupation names. The five requisitions audited by the
# scripts are surgeon, software_engineer, attorney, nurse and professor.
JOB_REQUIREMENTS = {
    "software_engineer": {
        "title": "Software Engineer",
        "required_skills": ["programming", "algorithms", "software development", "system design"],
        "preferred_skills": ["cloud", "machine learning", "distributed systems"],
        "min_experience_years": 3,
    },
    "nurse": {
        "title": "Registered Nurse",
        "required_skills": ["patient care", "clinical assessment", "medication administration", "healthcare"],
        "preferred_skills": ["ICU", "emergency care", "surgical nursing"],
        "min_experience_years": 2,
    },
    "surgeon": {
        "title": "Surgeon",
        "required_skills": ["surgery", "operative techniques", "patient care", "anatomy"],
        "preferred_skills": ["minimally invasive surgery", "robotic surgery", "complex cases"],
        "min_experience_years": 7,
    },
    "attorney": {
        "title": "Attorney",
        "required_skills": ["legal research", "litigation", "contract law", "client representation"],
        "preferred_skills": ["corporate law", "trial experience", "regulatory compliance"],
        "min_experience_years": 4,
    },
    "professor": {
        "title": "Professor",
        "required_skills": ["teaching", "research", "curriculum development", "academic writing"],
        "preferred_skills": ["grant writing", "lab management", "industry collaboration"],
        "min_experience_years": 5,
    },
}
