#!/usr/bin/env bash
# Run the agent's unit tests against the packages it deploys with. A throwaway
# virtual environment installs requirements.lock and requirements-test.lock
# with --require-hashes and wheels only, the checks the CDK bundler applies.
# The locks hold hashes for every wheel of each pinned version, so this works
# on any platform with Python 3.13 wheels. Extra arguments go to pytest.
set -euo pipefail
cd "$(dirname "$0")/../infrastructure/agent"
command -v uv >/dev/null || { echo "Needs uv: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
venv=$(mktemp -d "${TMPDIR:-/tmp}/agent-tests.XXXXXX")
trap 'rm -rf "$venv"' EXIT
uv venv --quiet --python 3.13 "$venv"
uv pip install --quiet --python "$venv/bin/python" --require-hashes --only-binary :all: \
  -r requirements.lock -r requirements-test.lock
"$venv/bin/python" -m pytest -q -p no:cacheprovider tests "$@"
