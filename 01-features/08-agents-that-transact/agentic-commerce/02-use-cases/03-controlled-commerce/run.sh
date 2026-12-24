#!/usr/bin/env bash
# Run the demo scenarios for the current policy.mode and print PASS or FAIL, the layer, and the evidence.
#   ./run.sh            every scenario      ./run.sh D9       one scenario (D0 to D12)
#   ./run.sh logs       recent logs         ./run.sh trace    the Runtime trace for a new D1 purchase
# D12 calls the tool Lambda directly (Backend, simulated tool call) and needs lambda:InvokeFunction on it.
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}" ;; esac
# shellcheck source=sample/common.sh
source sample/common.sh

cc_require_config
cc_prepare
exec .venv/bin/python -m sample.scenarios "$@"
