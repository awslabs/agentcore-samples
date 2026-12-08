#!/usr/bin/env bash
# One command to set up the controlled-commerce sample. Safe to rerun after a config change.
# Needs config.yaml (copy config.example.yaml; see README "Configure") with an existing READY
# payments.payment_manager_arn and payments.payment_connector_id, and AWS credentials for the target
# account. Setup installs the pinned Boto3, which includes the AgentCore Payments APIs, in .venv.
# Setup creates no payment resources and reads no secret.
set -euo pipefail
case "${BASH_SOURCE[0]}" in */*) cd "${BASH_SOURCE[0]%/*}" ;; esac
# shellcheck source=sample/common.sh
source sample/common.sh

cc_require_config
cc_prepare
exec .venv/bin/python -m sample.setup "$@"
