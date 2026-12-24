#!/usr/bin/env bash
# Step 4: deploy to AgentCore Runtime. Build turns the Box profile into the Box gateway's targets and
# the IAM policy files of the gateway's role; deploy provisions them.
#
#   04_deploy.sh              harden the execution role if it isn't yet, build, show what build changed,
#                             validate the IAM policy files, deploy, then name the Box gateway's role
#                             in the services stack's resource policies (03_services.sh allow-gateway)
#   04_deploy.sh --build-only the same up to the deploy (it changes nothing in AWS)
#
# Before the first deploy it runs scripts/09_harden_iam.sh, which adds explicit denies to the execution
# role's additionalPolicies (Step 9); HARDEN_IAM=0 skips that, with a warning. After build, and before
# deploy, it prints what build changed in the Box profile for AgentCore Runtime (table and key names,
# never your values), and runs IAM Access Analyzer's validate-policy (read-only, no charge) on the
# runtime's and the Box gateway's additional policy files, agentcore/credit-apis-policy.json included,
# and the IAM policy files that build wrote in agentcore/. It warns on an ERROR or a SECURITY_WARNING
# and carries on.
#
# Besides the stack, this script gives a retention period (LOG_RETENTION_DAYS, 30 days unless you set
# it; 0 leaves them as they are) to the deployment's log groups that have none, and records which
# CodeBuild build records and CDK asset versions the deploy made: 99_cleanup.sh deletes those build
# records, and those asset versions only with --delete-cdk-assets. Deploy itself turns on CloudWatch
# Transaction Search for the account and Region unless it's already on or your AgentCore CLI setting
# transactionSearch is false (agentcore config transactionSearch false).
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
GATEWAY_NAME="$(box_gateway_name)"

info "account $CALLER_ACCOUNT, Region $AWS_REGION, target $DEPLOY_TARGET, stack $STACK_NAME, containment $(jq -r --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .containment // "CONTAINED"' agentcore/agentcore.json)"
hardened() {
  jq -e --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .additionalPolicies // [] | index("../../iam/runtime-deny.json")' \
    agentcore/agentcore.json >/dev/null
}
if ! hardened; then
  if [[ "$HARDEN_IAM" == 0 ]]; then
    warn "HARDEN_IAM=0: the execution role gets no explicit denies (Step 9). An agent that escapes its Box could use whatever else the role may do; don't deploy so in a shared account."
  else
    step "Harden the execution role before the first deploy (scripts/09_harden_iam.sh; HARDEN_IAM=0 skips it)"
    # HARDEN_FROM_DEPLOY=1: 09_harden_iam.sh leaves out its "Next:" line, since this script goes on.
    HARDEN_FROM_DEPLOY=1 "$SAMPLE_DIR/scripts/09_harden_iam.sh" | sed 's/^/  /'
    hardened || die "scripts/09_harden_iam.sh didn't add the execution role's denies"
  fi
fi
# Once the bureau is connected (Step 3), the Box gateway's role needs its own grant for the bureau's
# routes: the bureau's resource policy alone grants nothing.
if bureau_connected && ! jq -e --arg gw "$GATEWAY_NAME" '.agentCoreGateways[]? | select(.name == $gw) | .additionalPolicies // [] | index("agentcore/credit-apis-policy.json")' \
  agentcore/agentcore.json >/dev/null; then
  warn "the profile routes the bureau, but gateway $GATEWAY_NAME's additionalPolicies don't list agentcore/credit-apis-policy.json: run scripts/03_services.sh connect"
fi

if [[ "$BUILD_ONLY" != true ]]; then
  step "CloudWatch Transaction Search (account-wide)"
  destination="$(aws xray get-trace-segment-destination --output json 2>/dev/null || true)"
  if jq -e '.Destination == "CloudWatchLogs" and .Status == "ACTIVE"' <<<"${destination:-null}" >/dev/null 2>&1; then
    info "already on in this account and $AWS_REGION: deploy leaves it as it is"
  elif [[ "$(ac config transactionSearch 2>/dev/null </dev/null || true)" == false ]]; then
    # The CLI's own setting, read on your machine: deploy turns Transaction Search on unless it's false.
    info "off in this account and $AWS_REGION, and your AgentCore CLI setting transactionSearch is false: deploy leaves it off"
  else
    info "Off in this account and $AWS_REGION. This deploy turns it on for every workload in the account in"
    info "this Region: X-Ray then sends trace segments to CloudWatch Logs, through a CloudWatch Logs resource"
    info "policy (TransactionSearchXRayAccess) and Application Signals discovery, and X-Ray's Default indexing"
    info "rule is set to 100% of spans. That can add CloudWatch charges, and teardown leaves all of it. To keep"
    info "it off, stop this run now (Ctrl+C, before the deploy step), run agentcore config"
    info "transactionSearch false (a setting of your user, for every project), and run 04_deploy.sh again."
  fi
fi

step "agentcore build"
set +e
ac build 2>&1 | tee "$(run_file build.log)"
build_status=${PIPESTATUS[0]}
set -e
[[ $build_status -eq 0 ]] || die "agentcore build failed; see $(run_file build.log)"

step "What build changed in the Box profile for AgentCore Runtime"
# Build writes the Runtime profile from the one you own. + added, - removed, ~ changed, = unchanged.
aws_profile=".box/$RUNTIME_NAME/aws/profile.toml"
if [[ -f "$aws_profile" ]]; then
  profile_changes "$BOX_PROFILE" "$aws_profile" | tee "$(run_file build-changes.txt)" | sed 's/^/    /'
  info "The agent's command and environment change too, not only its paths and outbound routes."
else
  warn "build wrote no $aws_profile, so there's nothing to compare"
fi

step "The Box gateway's targets"
# Build writes a target for each destination of the profile: bedrock for the model, egress-<name> for
# each [egress.<name>] route. Each signs with the gateway's own role (GATEWAY_IAM_ROLE).
jq -r --arg gw "$GATEWAY_NAME" '.agentCoreGateways[]? | select(.name == $gw) | .targets[]? |
  "\(.name): \(.outboundAuth.type // "?") \(.outboundAuth.service // "-") \(.outboundAuth.region // "-") -> \(.passthrough.endpoint // "?")"' \
  agentcore/agentcore.json | tee "$(run_file build-targets.txt)" | sed 's/^/    /'

step "IAM Access Analyzer on the policy files (validate-policy, read-only)"
# The runtime's additionalPolicies resolve from its codeLocation (app/agent), the gateway's from the
# project folder. Build writes its own IAM policy files in agentcore/, beside files of other kinds.
policy_files="$(
  {
    jq -r --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | (.codeLocation // "app/agent") as $code
      | (.additionalPolicies // [])[] | "\($code)/\(.)"' agentcore/agentcore.json
    jq -r --arg gw "$GATEWAY_NAME" '.agentCoreGateways[]? | select(.name == $gw) | (.additionalPolicies // [])[]' agentcore/agentcore.json
    # An if, so that a last file that isn't a policy doesn't fail the loop, and with it this script.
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
info "Skip the CLI's next step above: this script prints the next command at its end."

step "agentcore status --target $DEPLOY_TARGET"
ac status --target "$DEPLOY_TARGET" | tee "$(run_file status.json)"

step "Log retention of the deployment's log groups"
# Exact names from the deployed stack. The runtime's group and the image build's are created with no
# retention, and the Lambda functions' with 731 days; teardown keeps them all. With private-vpc,
# teardown also keeps the DNS query and flow log groups, which keep their events for 90 days.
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

# The bureau's and the loan system's resource policies can name the Box gateway's role only once the
# deploy has made it. Until they do, the deployed agent's calls to them get an explicit deny.
if bureau_connected; then
  step "Name the Box gateway's role in the APIs' resource policies (03_services.sh allow-gateway)"
  "$SAMPLE_DIR/scripts/03_services.sh" allow-gateway ||
    die "03_services.sh allow-gateway failed, so the deployed agent's calls to the bureau and the loan system get an explicit deny: run it again"
else
  info "The bureau isn't connected yet (Step 3: scripts/03_services.sh deploy and connect), so no API names the gateway's role."
fi
if tools_enabled; then
  info "Next: scripts/05_verify.sh cloud, then scripts/05_verify.sh tools cloud"
else
  info "Next, from this folder, invoke the deployed agent in its project folder with your profile:"
  info "  (cd ${PROJECT_DIR#"$SAMPLE_DIR"/} && ${AWS_PROFILE:+AWS_PROFILE=$AWS_PROFILE }${AGENTCORE_TELEMETRY_DISABLED:+AGENTCORE_TELEMETRY_DISABLED=$AGENTCORE_TELEMETRY_DISABLED }agentcore invoke --runtime $RUNTIME_NAME --target $DEPLOY_TARGET --payload '{\"prompt\": \"Check the bureau connection.\", \"actorId\": \"$ACTOR_ID\"}')"
  info "then scripts/05_verify.sh cloud"
fi
