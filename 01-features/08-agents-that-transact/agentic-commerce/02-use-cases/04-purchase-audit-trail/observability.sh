#!/usr/bin/env bash
# Turn the purchase audit trail's CloudWatch data on or off (see audit/observability.py).
#   ./observability.sh on | off | status
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}" ;; esac
# shellcheck source=audit/venv.sh
source audit/venv.sh
audit_venv
exec .venv/bin/python -m audit.observability "$@"
