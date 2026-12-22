#!/usr/bin/env bash
# Regenerate infrastructure/agent/requirements.lock from requirements.txt:
# every package pinned, with hashes, for the Linux arm64 Python 3.13 platform
# AgentCore Runtime runs direct code deployments on. Run it after editing
# requirements.txt; the CDK bundler installs only from the lock.
set -euo pipefail
cd "$(dirname "$0")/../infrastructure/agent"
command -v uv >/dev/null || { echo "Needs uv: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
uv pip compile requirements.txt \
  --python-platform aarch64-manylinux2014 \
  --python-version 3.13 \
  --only-binary :all: \
  --generate-hashes \
  --no-header \
  --quiet \
  --output-file requirements.lock
echo "Wrote $(pwd)/requirements.lock"
