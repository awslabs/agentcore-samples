"""The AWS Region the agent runs in."""

import os


def aws_region() -> str:
    """AWS_REGION, which AgentCore Runtime sets. There is no fallback: a wrong
    Region would send the agent's calls to resources that don't exist there."""
    region = os.environ.get("AWS_REGION")
    if not region:
        raise RuntimeError("AWS_REGION must be set")
    return region
