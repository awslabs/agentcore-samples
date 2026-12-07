#!/usr/bin/env bash
# Optional helper, not part of setup: create a Stripe test-mode payment manager and connector with Boto3 and
# write their IDs into config.yaml. Stripe only, optional: use this only if you have no payment connector yet.
#   ./scripts/stripe_resources.sh create          create or reuse, then fill config.yaml
#   ./scripts/stripe_resources.sh delete [--yes]  delete what create made (run ./cleanup.sh first)
#   ./scripts/stripe_resources.sh --help
# Needs config.yaml (region, project, tags), AWS credentials, and on the first create a Stripe restricted
# test-mode key in STRIPE_RESTRICTED_KEY or at the hidden prompt (see config.example.yaml `bootstrap:`).
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}/.." ;; *) cd .. ;; esac
case "${1:-}" in
  ""|-h|--help)
    # Usage only: no config, no .venv and no node_modules needed.
    sed -n '2,8s/^# \{0,1\}//p' scripts/stripe_resources.sh
    exit 0
    ;;
esac
# shellcheck source=../sample/common.sh
source sample/common.sh
cc_require_config
cc_prepare
exec .venv/bin/python -m scripts.stripe_resources "$@"
