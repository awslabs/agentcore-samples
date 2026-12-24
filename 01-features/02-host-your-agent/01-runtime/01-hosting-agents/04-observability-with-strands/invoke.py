"""
Invoke the Travel Agent deployed with AgentCore Observability.

Reads runtime_config.json written by deploy.py and sends travel queries.
Each invocation produces spans visible in CloudWatch GenAI Observability.

Usage:
    python invoke.py
    python invoke.py "What are the best beaches in Thailand in December?"
"""

import argparse
import json
import sys
import time
import uuid

import boto3
from utils.provenance import extract_urls, verify_source_urls

# ── Load Config ────────────────────────────────────────────────────────────────


def load_config():
    try:
        with open("runtime_config.json") as f:
            return json.load(f)
    except FileNotFoundError:
        print("runtime_config.json not found. Run deploy.py first.")
        sys.exit(1)


# ── Invoke ─────────────────────────────────────────────────────────────────────


def invoke_agent(
    runtime_arn: str,
    region: str,
    prompt: str,
    session_id: str = "",
    correlation_id: str = "",
) -> str:
    client = boto3.client("bedrock-agentcore", region_name=region)

    payload = {"prompt": prompt}
    if correlation_id:
        payload["correlation_id"] = correlation_id

    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn,
        qualifier="DEFAULT",
        runtimeSessionId=session_id,
        payload=json.dumps(payload).encode(),
    )

    # Read streaming response
    chunks = []
    if hasattr(response.get("response"), "read"):
        raw = response["response"].read()
        chunks.append(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
    else:
        for event in response.get("response", []):
            if isinstance(event, bytes):
                chunks.append(event.decode("utf-8"))
            elif isinstance(event, str):
                chunks.append(event)

    return "".join(chunks)


# ── Main ───────────────────────────────────────────────────────────────────────

SAMPLE_PROMPTS = [
    "What are the top travel destinations in Southeast Asia for a two-week trip?",
    "What is the weather like in Barcelona in October?",
    "Recommend a 5-day itinerary for Tokyo, Japan.",
]


SOURCE_VERIFICATION_PROMPT = "Find the British Museum's official visitor-information page and return the exact URL."


def _fetch_correlated_log_evidence(
    region: str,
    log_group: str,
    correlation_id: str,
    *,
    start_time_ms: int | None = None,
    wait_seconds: float = 15.0,
    poll_interval_seconds: float = 3.0,
) -> tuple[list[str], list[str]]:
    """Query CloudWatch Logs (paginated + polled) for ``source_url_evidence`` matching ``correlation_id``."""
    logs_client = boto3.client("logs", region_name=region)
    deadline = time.monotonic() + max(wait_seconds, 0.0)

    while True:
        log_records: list[str] = []
        retrieved_urls: list[str] = []
        next_token = None
        while True:
            kwargs: dict = {
                "logGroupName": log_group,
                "filterPattern": f'"{correlation_id}"',
            }
            if start_time_ms is not None:
                kwargs["startTime"] = start_time_ms
            if next_token:
                kwargs["nextToken"] = next_token
            resp = logs_client.filter_log_events(**kwargs)
            for event in resp.get("events", []):
                message = event.get("message", "")
                log_records.append(message)
                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if (
                    isinstance(payload, dict)
                    and payload.get("event") == "source_url_evidence"
                    and payload.get("correlation_id") == correlation_id
                    and payload.get("search_backend") != "response"
                ):
                    retrieved_urls.extend(payload.get("retrieved_urls", []))
            next_token = resp.get("nextToken")
            if not next_token:
                break

        if retrieved_urls or time.monotonic() >= deadline:
            return log_records, retrieved_urls
        time.sleep(poll_interval_seconds)


def parse_args():
    parser = argparse.ArgumentParser(description="Invoke the Strands observability travel agent.")
    parser.add_argument("prompt", nargs="?", help="Optional prompt to send.")
    parser.add_argument(
        "--verify-sources",
        action="store_true",
        help="Send a public source-verification prompt with a correlation_id and verify URLs in the response.",
    )
    parser.add_argument(
        "--check-logs",
        action="store_true",
        help="With --verify-sources, cross-check response URLs against CloudWatch source_url_evidence logs.",
    )
    parser.add_argument(
        "--log-group",
        default="",
        help="CloudWatch log group override for --check-logs (defaults to runtime_id from runtime_config.json).",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_config()
    runtime_arn = config["runtime_arn"]
    region = config["region"]

    if args.verify_sources:
        prompts = [args.prompt or SOURCE_VERIFICATION_PROMPT]
    else:
        prompts = [args.prompt] if args.prompt else SAMPLE_PROMPTS

    print(f"Runtime ARN: {runtime_arn}")
    print(f"Region:      {region}")
    print()

    for i, prompt in enumerate(prompts, 1):
        correlation_id = str(uuid.uuid4())
        start_time_ms = int((time.time() - 5) * 1000)
        print(f"[Query {i}] {prompt} (correlation_id={correlation_id})")
        print("-" * 60)
        response = invoke_agent(
            runtime_arn,
            region,
            prompt,
            session_id=f"demo-session-{i:03d}-{uuid.uuid4()}",
            correlation_id=correlation_id,
        )
        print(response)
        if args.verify_sources:
            if args.check_logs:
                runtime_id = config.get("runtime_id", "")
                log_group = args.log_group or (
                    f"/aws/bedrock-agentcore/runtimes/{runtime_id}-DEFAULT" if runtime_id else ""
                )
                if not log_group:
                    raise SystemExit("Cannot determine CloudWatch log group; pass --log-group explicitly.")
                log_records, logged_retrieved_urls = _fetch_correlated_log_evidence(
                    region,
                    log_group,
                    correlation_id,
                    start_time_ms=start_time_ms,
                )
                verdict = verify_source_urls(
                    logged_retrieved_urls,
                    response,
                    log_records=log_records,
                    correlation_id=correlation_id,
                )
            else:
                response_urls = extract_urls(response)
                verdict = {
                    "correlation_id": correlation_id,
                    "response_urls": response_urls,
                    "has_source_urls": bool(response_urls),
                }
            print("\nSource URL check:", json.dumps(verdict, indent=2))
        print()

    print("Traces available at:")
    print("  CloudWatch > GenAI Observability > Bedrock AgentCore")


if __name__ == "__main__":
    main()
