#!/usr/bin/env bash
# Run the agent's unit tests against the package versions it deploys with:
# requirements.txt, pinned to the versions in requirements.lock. The lock's
# hashes are for Linux arm64, so only its versions are used here, which works
# on any platform. Extra arguments go to pytest.
set -euo pipefail
cd "$(dirname "$0")/../infrastructure/agent"
command -v uv >/dev/null || { echo "Needs uv: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
pins=$(mktemp "${TMPDIR:-/tmp}/agent-pins.XXXXXX")
trap 'rm -f "$pins"' EXIT
sed -n 's/^\([A-Za-z0-9_.-]*\(\[[^]]*\]\)\{0,1\}==[^ ;\\]*\).*/\1/p' requirements.lock > "$pins"
[ -s "$pins" ] || { echo "No pinned versions found in requirements.lock" >&2; exit 1; }
uv run --no-project --python 3.13 --with-requirements requirements.txt \
  --with-requirements "$pins" --with pytest python -m pytest -q -p no:cacheprovider tests "$@"
