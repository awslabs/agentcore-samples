"""Redaction applied to every log line the sample writes.

Keys whose name contains `url`, `secret`, `token` (except `clientToken`) or `credential` are
dropped. String values shaped like a payment provider API key or client secret, or like an
approval or checkout URL, are masked whichever provider the connector uses. Standard library
plus the files in BUNDLE_FILES, so the Lambda and the Runtime can bundle it.
"""

import re

MASK = "<redacted>"
_DROP_PARTS = ("url", "secret", "token", "credential")
_KEEP_KEYS = frozenset({"clienttoken"})
# Approval and checkout URLs, and any URL on a hosted checkout or setup page.
_FLOW_URL = re.compile(r"https?://[^\s\"'<>]*(?:approv|checkout|setup|session|client_secret)[^\s\"'<>]*", re.IGNORECASE)
# Provider API keys (<sk|rk|pk>_<test|live>_<chars>) and client secrets (<id>_secret_<chars>), built
# from parts so this file holds no key prefix (the source scan checks this).
_API_KEY = re.compile(r"\b(?:sk|rk|pk)" + "_" + r"(?:test|live)" + "_" + r"[A-Za-z0-9]{6,}")
_CLIENT_SECRET = re.compile(r"\b[a-z]{2,6}_[A-Za-z0-9]{8,}" + "_secret_" + r"[A-Za-z0-9]{6,}")
REDACT_PATTERNS = (_API_KEY, _CLIENT_SECRET)
# The files under sample/ that `import sample.redact` needs. Setup bundles them into the tool
# Lambda and copies them into the Runtime code.
BUNDLE_FILES = ("__init__.py", "errors.py", "redact.py")


def drop_key(key: object) -> bool:
    k = str(key).lower()
    if k in _KEEP_KEYS:
        return False
    return any(part in k for part in _DROP_PARTS)


def redact_text(text: str) -> str:
    for pattern in REDACT_PATTERNS:
        text = pattern.sub(MASK, text)
    return _FLOW_URL.sub(MASK, text)


def redact(obj):
    """Return a redacted copy of a dict, list, tuple or string. Other values pass through."""
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items() if not drop_key(k)}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj
