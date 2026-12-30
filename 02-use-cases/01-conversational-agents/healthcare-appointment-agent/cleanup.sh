#!/usr/bin/env bash
# Tear down the healthcare voice agent sample. HealthLake bills hourly, so run this when done.
#   ./cleanup.sh               everything (runtime, gateway, policy engine, bucket, stack)
#   ./cleanup.sh --keep-stack  only the AgentCore resources (runtime, gateway, policies)
#   ./cleanup.sh --dry-run     show what would be deleted
set -euo pipefail
cd "$(dirname "$0")"
uv run cleanup.py "$@"
