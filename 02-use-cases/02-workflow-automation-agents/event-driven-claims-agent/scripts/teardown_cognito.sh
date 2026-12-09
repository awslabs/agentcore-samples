#!/bin/bash
set -euo pipefail
# Auth must not be removed while a Runtime/Gateway is live.
echo 'There is no auth-only teardown. To remove the whole owned deployment, review docs/deployment.md and run ./destroy.sh explicitly.' >&2
exit 2
