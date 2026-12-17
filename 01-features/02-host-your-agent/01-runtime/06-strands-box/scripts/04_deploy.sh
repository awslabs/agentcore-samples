#!/usr/bin/env bash
# Step 4: deploy to AgentCore Runtime. Build turns the Box profile into the Box gateway's targets
# and an AgentCore Identity credential for each env:// secret; deploy provisions them.
#
#   04_deploy.sh              build, show what build changed, validate the IAM policy files, deploy
#   04_deploy.sh --build-only the same without the deploy (it changes nothing in AWS)
#
# After build, and before deploy, it prints what build changed in the Box profile for AgentCore
# Runtime (table and key names, never your values), and runs IAM Access Analyzer's validate-policy
# (read-only, no charge) on the runtime's additional policy files and the IAM policy files that build
# wrote in agentcore/. It warns on an ERROR or a SECURITY_WARNING and carries on.
#
# Besides the stack, this script gives a retention period (LOG_RETENTION_DAYS, 30 days unless you set
# it; 0 leaves them as they are) to the deployment's log groups that have none, and records which
# CodeBuild build records and CDK asset versions the deploy made: 99_cleanup.sh deletes those build
# records, and those asset versions only with --delete-cdk-assets. Deploy itself turns on CloudWatch
# Transaction Search for the account and Region unless it's already on.
source "$(dirname "$0")/common.sh"
require_project
BUILD_ONLY=false
case "${1:-}" in
  "") ;;
  --build-only) BUILD_ONLY=true ;;
  *) die "usage: 04_deploy.sh [--build-only]" ;;
esac
# The CDK library that deploy uses, checked on your machine before any AWS call.
reason="$(l3_accepts_project)" ||
  die "agentcore/cdk's @aws/agentcore-cdk can't synthesize this Box project ($reason); see scripts/01_create.sh"
[[ "$(l3_version)" == "$TESTED_CDK_VERSION" ]] ||
  warn "agentcore/cdk has @aws/agentcore-cdk $(l3_version), not $TESTED_CDK_VERSION, which this sample was tested with"
require_aws
cd "$PROJECT_DIR" || exit 1
jq -e '.projectType == "box"' agentcore/agentcore.json >/dev/null ||
  die "agentcore.json lost \"projectType\": \"box\"; put it back before you deploy"
# Build lets the Box gateway's role call only the runtime's modelId.
[[ "$(project_model_id)" == "$(spec_model_id)" ]] ||
  die "app/agent/model/load.py calls '$(project_model_id)' but agentcore.json has modelId '$(spec_model_id)': change both together (scripts/01_create.sh writes MODEL_ID into both)"
if [[ "$LOG_RETENTION_DAYS" != 0 ]] && ! valid_retention_days "$LOG_RETENTION_DAYS"; then
  die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS isn't a CloudWatch Logs retention period: use 0 or one of ${LOG_RETENTION_VALUES[*]}"
fi

if grep -q '^\[egress\.github\]' "$BOX_PROFILE"; then
  # Build reads the secret from the variable the profile names, env://GITHUB_TOKEN. Deploy sends the
  # credential's reserved variable to AgentCore Identity, and prefers it from the environment over
  # agentcore/.env.local, so every deploy provisions the current token.
  load_github_token
  export AGENTCORE_CREDENTIAL_GITHUB="$GITHUB_TOKEN"
fi

info "account $CALLER_ACCOUNT, Region $AWS_REGION, target $DEPLOY_TARGET, stack $STACK_NAME, containment $(jq -r --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .containment // "CONTAINED"' agentcore/agentcore.json)"
if ! jq -e --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .additionalPolicies // [] | index("../../iam/runtime-deny.json")' \
  agentcore/agentcore.json >/dev/null; then
  info "The execution role isn't hardened yet. In a shared account, run scripts/08_harden_iam.sh before you deploy (Step 8)."
fi

if [[ "$BUILD_ONLY" != true ]]; then
  step "CloudWatch Transaction Search (account-wide)"
  destination="$(aws xray get-trace-segment-destination --output json 2>/dev/null || true)"
  if jq -e '.Destination == "CloudWatchLogs" and .Status == "ACTIVE"' <<<"${destination:-null}" >/dev/null 2>&1; then
    info "already on in this account and $AWS_REGION: deploy leaves it as it is"
  else
    info "Off in this account and $AWS_REGION. Deploy turns it on for every workload in the account in"
    info "this Region: X-Ray then sends trace segments to CloudWatch Logs, through a CloudWatch Logs resource"
    info "policy (TransactionSearchXRayAccess) and Application Signals discovery. That can add CloudWatch"
    info "charges, and teardown leaves it on. To keep deploy from changing it, run this first (a setting of"
    info "your user, in ~/.agentcore/config.json, for every project): agentcore config transactionSearch false"
  fi
fi

step "agentcore build"
set +e
ac build 2>&1 | tee "$(run_file build.log)"
build_status=${PIPESTATUS[0]}
set -e
if [[ $build_status -ne 0 ]]; then
  if grep -q 'before its first deployment' "$(run_file build.log)"; then
    info "Expected on the first deployment: an env:// credential must exist in AgentCore Identity"
    info "before the build can resolve it. Deploy provisions the credential, then builds."
  else
    die "agentcore build failed; see $(run_file build.log)"
  fi
fi

step "What build changed in the Box profile for AgentCore Runtime"
# Build writes the Runtime profile from the one you own. + added, - removed, ~ changed, = unchanged.
aws_profile=".box/$RUNTIME_NAME/aws/profile.toml"
if [[ -f "$aws_profile" ]]; then
  profile_changes "$BOX_PROFILE" "$aws_profile" | tee "$(run_file build-changes.txt)" | sed 's/^/    /'
  info "The agent's command and environment change too, not only its paths and outbound routes."
else
  warn "build wrote no $aws_profile, so there's nothing to compare"
fi

step "IAM Access Analyzer on the policy files (validate-policy, read-only)"
# The runtime's additionalPolicies resolve from its codeLocation (app/agent). Build writes its own
# IAM policy files in agentcore/, beside files of other kinds.
policy_files="$(
  {
    jq -r --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | (.codeLocation // "app/agent") as $code
      | (.additionalPolicies // [])[] | "\($code)/\(.)"' agentcore/agentcore.json
    for file in agentcore/box-*.json; do
      if [[ -f "$file" ]] && jq -e 'type == "object" and has("Version") and has("Statement")' "$file" >/dev/null 2>&1; then
        printf '%s\n' "$file"
      fi
    done
  } | py -c 'import os, sys
seen = set()
for line in sys.stdin.read().split():
    path = os.path.relpath(os.path.realpath(line))
    if path not in seen and os.path.isfile(path):
        seen.add(path)
        print(path)'
)"
if [[ -z "$policy_files" ]]; then
  info "no IAM policy files to validate"
else
  while read -r file; do
    if found="$(validate_policy_file "$file")"; then
      info "$file: $found"
    else
      case $? in
        1) warn "$file: $found. Review the finding with aws accessanalyzer validate-policy before you deploy." ;;
        *) warn "$file: $found" ;;
      esac
    fi
  done <<<"$policy_files"
fi

if [[ "$BUILD_ONLY" == true ]]; then
  step "Done (--build-only: no deploy)"
  info "Build's warnings, such as the rules that only Box applies, are in $(run_file build.log)"
  exit 0
fi

# The CDK asset versions that exist before the deploy, to find the ones it uploads (read-only).
bucket="$(cdk_assets_bucket)"
versions_before="$(mktemp)"
cdk_versions "$bucket" "$versions_before"

step "agentcore deploy --target $DEPLOY_TARGET"
set +e
ac deploy --target "$DEPLOY_TARGET" 2>&1 | tee "$(run_file deploy.log)"
deploy_status=${PIPESTATUS[0]}
set -e

# Record what this deploy made outside the stack, even when it failed part way.
[[ -n "$bucket" ]] || bucket="$(cdk_assets_bucket)" # the first deploy bootstraps the bucket
record_cdk_uploads "$bucket" "$versions_before"
rm -f "$versions_before"
record_codebuild_builds
[[ $deploy_status -eq 0 ]] || die "agentcore deploy failed (exit $deploy_status); see $(run_file deploy.log)"

step "agentcore status --target $DEPLOY_TARGET"
ac status --target "$DEPLOY_TARGET" | tee "$(run_file status.json)"

step "Log retention of the deployment's log groups"
# Exact names from the deployed stack. The runtime's group, the image build's and the Lambda
# functions' are created with no retention, and teardown keeps them. With private-vpc, teardown also
# keeps the DNS query and flow log groups, which keep their events for 90 days.
groups="$(deployment_log_groups)"
if [[ -z "$groups" ]]; then
  info "no log groups found for stack $STACK_NAME"
else
  printf '%s\n' "$groups" >"$(run_file log-groups.txt)"
  # shellcheck disable=SC2086 # one exact name per word
  report_log_retention $groups
  if [[ "$LOG_RETENTION_DAYS" != 0 ]]; then
    info "Setting $LOG_RETENTION_DAYS days where a group has none (LOG_RETENTION_DAYS=0 leaves them as they are):"
    # shellcheck disable=SC2086
    set_log_retention $groups
  fi
fi
info "Records for 99_cleanup.sh: $(run_file log-groups.txt), $(run_file codebuild-builds.txt), $(run_file cdk-uploads.tsv)"
if tools_enabled; then
  info "Next: scripts/05_verify.sh cloud, then scripts/05_verify.sh tools cloud"
else
  info "Next: scripts/05_verify.sh cloud"
fi
