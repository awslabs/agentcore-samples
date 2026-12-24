#!/usr/bin/env bash
#
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
#
# cleanup.sh — Tear down everything demo.sh created, so no billable resources leak.
#
# Removal order matters: remove the harness from the project spec, then run
# `agentcore deploy --yes` from the project directory. Once nothing is left in the
# spec, that deploy deletes the CloudFormation stack (IAM execution role, memory).
# The script then confirms the stack is gone. If it cannot confirm that, it keeps
# the workspace and .demo-state and exits nonzero so you can re-run it.
#
# Usage:
#   ./cleanup.sh
#   AWS_REGION=us-west-2 ./cleanup.sh

set -euo pipefail

# Read what demo.sh created (zero-args teardown). Env vars still override if set.
STATE_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.demo-state"
if [[ -f "$STATE_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$STATE_FILE"
fi

REGION="${AWS_REGION:-${REGION:-us-east-1}}"
PROJECT_NAME="${PROJECT_NAME:-agentcoreqa}"
HARNESS_NAME="${HARNESS_NAME:-acqa_assistant}"
WORKDIR="${WORKDIR:-$(pwd)/.demo-workspace-${PROJECT_NAME}}"
STACK_NAME="AgentCore-${PROJECT_NAME}-default"

if [[ -t 1 ]]; then BOLD=$'\033[1m'; YELLOW=$'\033[33m'; GREEN=$'\033[32m'; RESET=$'\033[0m'
else BOLD=""; YELLOW=""; GREEN=""; RESET=""; fi

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo '')"
_OS_USER="$(id -un 2>/dev/null || echo "${USER:-}")"
mask() {
  local -a args=()
  [[ -n "$HOME" ]]     && args+=(-e "s|${HOME}|/Users/<USER>|g")
  [[ -n "$_OS_USER" ]] && args+=(-e "s|/Users/${_OS_USER}|/Users/<USER>|g" \
                                 -e "s|/home/${_OS_USER}|/home/<USER>|g" \
                                 -e "s/${_OS_USER}/<USER>/g")
  [[ -n "$ACCOUNT_ID" ]] && args+=(-e "s/${ACCOUNT_ID}/<ACCOUNT>/g")
  args+=(-e 's/[0-9]\{12\}/<ACCOUNT>/g')
  sed "${args[@]}"
}
run() { echo "${GREEN}\$ $*${RESET}" | mask; "$@" 2>&1 | mask; return "${PIPESTATUS[0]}"; }

HAVE_STATE=""; [[ -f "$STATE_FILE" ]] && HAVE_STATE=1
FAILED=0

# stack_status prints the stack status, GONE if the stack does not exist, or
# UNKNOWN (with the error) if the lookup itself failed (credentials, network).
stack_status() {
  local out
  if out="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" \
              --query 'Stacks[0].StackStatus' --output text 2>&1)"; then
    echo "$out"
  elif [[ "$out" == *"does not exist"* ]]; then
    echo GONE
  else
    echo "UNKNOWN: $out"
  fi
}

echo "${BOLD}Tearing down the observability demo (region ${REGION})${RESET}"

if [[ -d "$WORKDIR/$PROJECT_NAME" ]]; then
  cd "$WORKDIR/$PROJECT_NAME"
  # Removing the harness from the spec also drops its auto-created memory, so a
  # single remove is enough.
  echo "Removing the harness from the project spec..."
  AWS_REGION="$REGION" run agentcore remove harness --name "$HARNESS_NAME" || true
  # With the spec empty, `deploy --yes` tears down all deployed resources and the
  # CloudFormation stack.
  echo "Tearing down deployed resources (agentcore deploy --yes on an empty spec)..."
  AWS_REGION="$REGION" run agentcore deploy --target default --yes \
    || { echo "${YELLOW}agentcore deploy --yes failed.${RESET}"; FAILED=1; }
elif [[ -n "$HAVE_STATE" ]]; then
  # No project directory, but the saved run names the stack: delete it directly.
  echo "No local workspace at ${WORKDIR}; deleting the stack recorded in .demo-state (${STACK_NAME})..."
  if [[ "$(stack_status)" != GONE ]]; then
    run aws cloudformation delete-stack --stack-name "$STACK_NAME" --region "$REGION" || FAILED=1
  fi
else
  echo "No .demo-state and no workspace at ${WORKDIR}: nothing identifies a run to tear down."
  echo "Run this from the directory you ran ./demo.sh in, or set PROJECT_NAME/WORKDIR/HARNESS_NAME."
  exit 1
fi

# Confirm the stack is gone before removing any local state.
STATUS="$(stack_status)"
if [[ "$STATUS" == DELETE_IN_PROGRESS ]]; then
  echo "Waiting for stack deletion to complete..."
  aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" --region "$REGION" 2>&1 | mask || true
  STATUS="$(stack_status)"
fi
if [[ "$STATUS" == GONE || "$STATUS" == DELETE_COMPLETE ]]; then
  echo "${GREEN}✓ Stack ${STACK_NAME} is deleted.${RESET}"
else
  echo "${YELLOW}Stack ${STACK_NAME} is not confirmed deleted (status: ${STATUS}).${RESET}" | mask
  FAILED=1
fi

if (( FAILED )); then
  echo "${YELLOW}${BOLD}Teardown not confirmed.${RESET} Kept the workspace (${WORKDIR}) and .demo-state" | mask
  echo "so you can fix the error above and re-run ./cleanup.sh."
  exit 1
fi

echo "Removing the local workspace and run state..."
rm -rf "$WORKDIR"
rm -f "$STATE_FILE"
echo "${BOLD}Cleanup complete.${RESET}"
echo "${GREEN}The next ./demo.sh run auto-generates a fresh unique name, so you can record again immediately.${RESET}"
