#!/usr/bin/env bash
# Delete everything setup recorded in state/resources.json, after a y/N prompt.
#   ./cleanup.sh          print the plan and ask
#   ./cleanup.sh --yes    print the plan and delete without asking
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}" ;; esac
# shellcheck source=sample/common.sh
source sample/common.sh

confirmed=0
for arg in "$@"; do
  case "$arg" in
    --yes) confirmed=1 ;;
    *) echo "usage: ./cleanup.sh [--yes]" >&2; exit 2 ;;
  esac
done

cc_require_config
cc_prepare
.venv/bin/python -m sample.cleanup --plan
if [[ ! -f state/resources.json ]]; then
  exit 0
fi
if [[ "$confirmed" -ne 1 ]]; then
  read -r -p "Delete these resources? [y/N] " answer || answer=""
  case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Nothing deleted."; exit 0 ;;
  esac
fi
exec .venv/bin/python -m sample.cleanup --yes
