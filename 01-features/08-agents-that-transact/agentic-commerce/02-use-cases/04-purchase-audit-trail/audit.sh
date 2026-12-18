#!/usr/bin/env bash
# Audit one purchase by its payment intent ID (see audit/purchase.py). Read-only.
#   ./audit.sh <payment-intent-id> [--days 7]
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}" ;; esac
# shellcheck source=audit/venv.sh
source audit/venv.sh
audit_venv
exec .venv/bin/python -m audit.purchase "$@"
