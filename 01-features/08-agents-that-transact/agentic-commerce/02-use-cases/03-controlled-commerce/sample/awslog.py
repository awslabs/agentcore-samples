"""One INFO log line per AWS call: ts, service, op, http, request_id, latency_ms.

`install(client)` adds three botocore event handlers to the client. The start handler is
registered first on `before-call`, because botocore stops `before-call` at the first handler
that returns a response (a Stubber, for example). `after-call` runs when an HTTP response
arrives, for a success or an HTTP error, before botocore raises. `after-call-error` runs when
the call fails before any response (a connection error, DNS failure or timeout); its line has
`http` and `request_id` null and an `error` field with the exception's class name. Parameters,
response bodies and exception messages are never logged.
Standard library and botocore only, so the Lambda can bundle this file.
"""

import datetime as dt
import json
import logging
import time

LOGGER_NAME = "cc.aws"
LOG = logging.getLogger(LOGGER_NAME)
_START = "cc_awslog_start"
_TS = "cc_awslog_ts"
_MARK = "_cc_awslog_installed"


def _on_before_call(context=None, **_):
    if context is not None:
        context[_START] = time.monotonic()
        context[_TS] = dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")


def _on_after_call(http_response=None, parsed=None, model=None, context=None, **_):
    context = context if context is not None else {}
    start = context.get(_START)
    meta = (parsed or {}).get("ResponseMetadata", {}) if isinstance(parsed, dict) else {}
    line = {
        "ts": context.get(_TS) or dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds"),
        "service": model.service_model.service_name if model is not None else None,
        "op": model.name if model is not None else None,
        "http": getattr(http_response, "status_code", None) or meta.get("HTTPStatusCode"),
        "request_id": meta.get("RequestId"),
        "latency_ms": round((time.monotonic() - start) * 1000) if start is not None else None,
    }
    LOG.info(json.dumps(line, separators=(",", ":")))


def _on_after_call_error(exception=None, context=None, event_name=None, **_):
    context = context if context is not None else {}
    start = context.get(_START)
    # event_name is "after-call-error.<service>.<operation>"
    parts = (event_name or "").split(".")
    line = {
        "ts": context.get(_TS) or dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds"),
        "service": parts[1] if len(parts) == 3 else None,
        "op": parts[2] if len(parts) == 3 else None,
        "http": None,
        "request_id": None,
        "error": type(exception).__name__ if exception is not None else None,
        "latency_ms": round((time.monotonic() - start) * 1000) if start is not None else None,
    }
    LOG.info(json.dumps(line, separators=(",", ":")))


def install(client):
    """Attach the per-call log hook to a botocore or boto3 client. Safe to call twice."""
    if getattr(client, _MARK, False):
        return client
    events = client.meta.events
    events.register_first("before-call.*.*", _on_before_call, unique_id="cc-awslog-before-call")
    events.register("after-call.*.*", _on_after_call, unique_id="cc-awslog-after-call")
    events.register("after-call-error.*.*", _on_after_call_error, unique_id="cc-awslog-after-call-error")
    setattr(client, _MARK, True)
    return client
