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


SOURCE_VERIFICATION_PROMPT = (
    "Find the British Museum's official visitor-information page and return the exact URL."
)


def parse_args():
    parser = argparse.ArgumentParser(description="Invoke the Strands observability travel agent.")
    parser.add_argument("prompt", nargs="?", help="Optional prompt to send.")
    parser.add_argument(
        "--verify-sources",
        action="store_true",
        help="Send a public source-verification prompt with a correlation_id and verify URLs in the response.",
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
            verdict = verify_source_urls(extract_urls(response), response, correlation_id=correlation_id)
            print("\nSource URL check:", json.dumps(verdict, indent=2))
        print()

    print("Traces available at:")
    print("  CloudWatch > GenAI Observability > Bedrock AgentCore")


if __name__ == "__main__":
    main()
