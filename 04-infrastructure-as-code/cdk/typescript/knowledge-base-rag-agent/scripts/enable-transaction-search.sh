#!/bin/bash
# Enable CloudWatch Transaction Search for the current account and Region.
#
# AgentCore Runtime tracing sends spans to CloudWatch Logs, which needs
# Transaction Search. It is an account-wide setting, made once per Region.
# This script is idempotent: it creates the resource policy X-Ray needs to
# write to the aws/spans log group, then points trace segments at CloudWatch
# Logs. Steps follow:
# https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html
#
# Usage: ./scripts/enable-transaction-search.sh [--dry-run]

set -euo pipefail

DRY_RUN=false
[ "${1:-}" = "--dry-run" ] && DRY_RUN=true

# The Region deploy.sh and CDK use, including AWS_REGION in infrastructure/.env
# shellcheck source=preflight.sh
. "$(dirname "$0")/preflight.sh"
require_region || exit 1
REGION=$AWS_DEPLOY_REGION
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
PARTITION=$(aws sts get-caller-identity --query Arn --output text | cut -d: -f2)
POLICY_NAME=TransactionSearchXRayAccess

destination() {
    aws xray get-trace-segment-destination --region "$REGION" \
        --query '[Destination,Status]' --output text | tr '\t' ' '
}

# The switch to CloudWatch Logs starts PENDING; deliveries fail until ACTIVE.
wait_active() {
    for _ in $(seq 1 60); do
        [ "$(destination)" = "CloudWatchLogs ACTIVE" ] && return 0
        sleep 10
    done
    echo "Trace segment destination is still '$(destination)' after 10 minutes." >&2
    return 1
}

CURRENT=$(destination)
echo "Account $ACCOUNT, Region $REGION: trace segment destination is $CURRENT"
if [ "$CURRENT" = "CloudWatchLogs ACTIVE" ]; then
    echo "Transaction Search is already enabled. Nothing to do."
    exit 0
fi
if [ "${CURRENT%% *}" = "CloudWatchLogs" ] && [ "$DRY_RUN" = false ]; then
    echo "Waiting for the destination to become ACTIVE..."
    wait_active
    echo "Transaction Search is enabled."
    exit 0
fi

POLICY=$(cat <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "TransactionSearchXRayAccess",
      "Effect": "Allow",
      "Principal": { "Service": "xray.amazonaws.com" },
      "Action": "logs:PutLogEvents",
      "Resource": [
        "arn:${PARTITION}:logs:${REGION}:${ACCOUNT}:log-group:aws/spans:*",
        "arn:${PARTITION}:logs:${REGION}:${ACCOUNT}:log-group:/aws/application-signals/data:*"
      ],
      "Condition": {
        "ArnLike": { "aws:SourceArn": "arn:${PARTITION}:xray:${REGION}:${ACCOUNT}:*" },
        "StringEquals": { "aws:SourceAccount": "${ACCOUNT}" }
      }
    }
  ]
}
EOF
)

if [ "$DRY_RUN" = true ]; then
    echo "[dry-run] would put CloudWatch Logs resource policy $POLICY_NAME:"
    echo "$POLICY"
    echo "[dry-run] would run: aws xray update-trace-segment-destination --destination CloudWatchLogs"
    exit 0
fi

aws logs put-resource-policy --region "$REGION" --policy-name "$POLICY_NAME" \
    --policy-document "$POLICY" >/dev/null
echo "Put CloudWatch Logs resource policy $POLICY_NAME"

# The policy can take a few seconds to apply; retry the destination update.
for attempt in 1 2 3 4 5 6; do
    if aws xray update-trace-segment-destination --region "$REGION" \
        --destination CloudWatchLogs >/dev/null 2>&1; then
        echo "Trace segment destination set to CloudWatchLogs; waiting for ACTIVE..."
        wait_active
        echo "Transaction Search is enabled. Spans can take about 10 minutes to appear."
        exit 0
    fi
    sleep $((attempt * 5))
done

# The last attempt shows its error; if it succeeds, wait for ACTIVE as above
if aws xray update-trace-segment-destination --region "$REGION" --destination CloudWatchLogs >/dev/null; then
    echo "Trace segment destination set to CloudWatchLogs; waiting for ACTIVE..."
    wait_active
    echo "Transaction Search is enabled. Spans can take about 10 minutes to appear."
    exit 0
fi
echo "Failed to set the trace segment destination (the error is above)." >&2
exit 1
