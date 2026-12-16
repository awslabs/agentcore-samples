#!/usr/bin/env bash
# Clean up: delete the AWS resources this sample deployed, then report what's left. Safe to run again.
#   99_cleanup.sh                      asks you to type the project name first
#   99_cleanup.sh --yes                no question (for scripts)
#   99_cleanup.sh --delete-vpc         after a private-vpc teardown: list the VPC resources that the
#                                      stack keeps, ask you to type the project name, then delete them
#                                      once AgentCore has released the runtime's network interfaces
#   99_cleanup.sh --delete-cdk-assets  also delete the CDK asset versions that 04_deploy.sh recorded
#                                      (see below); combine with --yes to skip the question
#
# It empties the AgentCore project and deploys it, which deletes the stack, then deletes the services
# stack of Step 3 (03_services.sh delete), which checks that its tables, functions, log groups and roles
# are gone. After the Fast path, which deploys only the services stack, it finds no AgentCore stack,
# skips the teardown deploy and deletes the services stack. Besides the two stacks, it deletes only
# what it can prove this project made: the CodeBuild records of the stack's own image builds. The CDK
# asset versions that this project's deploys uploaded to the account's CDK bootstrap bucket stay
# unless you ask: an asset's key is strands-box/ and a hash of its content, so another Box project's
# stack with the same asset (another copy of this sample, for example) uses the same object, and
# deleting it would break that stack's next update or rollback. The log groups that teardown keeps get
# LOG_RETENTION_DAYS (30 unless you set it; 0 leaves them as they are) where they have no retention:
# three at contained (the runtime's, the image build's and a Lambda function's), six at private-vpc
# (also a second Lambda function's, the DNS query logs and the VPC flow logs). It ends with what stays
# at the account level, and the commands it prints for you to type carry .env's profile and Region,
# which only the scripts read.
source "$(dirname "$0")/common.sh"
require_project
require_aws
cd "$PROJECT_DIR" || exit 1

MODE="" YES=false DELETE_CDK_ASSETS=false
for arg in "$@"; do
  case "$arg" in
    --yes) YES=true ;;
    --delete-vpc) MODE=--delete-vpc ;;
    --delete-cdk-assets) DELETE_CDK_ASSETS=true ;;
    *) die "usage: 99_cleanup.sh [--yes] [--delete-cdk-assets] | 99_cleanup.sh --delete-vpc [--yes]" ;;
  esac
done
problems=0
LOG_GROUPS_FILE="$(run_file log-groups.txt)"
BUILDS_FILE="$(run_file codebuild-builds.txt)"
UPLOADS_FILE="$(run_file cdk-uploads.tsv)"
# The options of each AWS CLI command that this script prints for you to type: .env's profile, so the
# command acts as this script does, and for a regional service also its Region.
CLI_PROFILE="${AWS_PROFILE:+ --profile $AWS_PROFILE}"
CLI_PROFILE_REGION="$CLI_PROFILE --region $AWS_REGION"

# The VPC resources of a private-vpc runtime, which the stack keeps: the CDK library tags them
# agentcore:secure-vpc=<stack>/<runtime>.
kept_vpcs() {
  aws ec2 describe-vpcs --filters "Name=tag:agentcore:secure-vpc,Values=$STACK_NAME/*" \
    --query 'Vpcs[].VpcId' --output text 2>/dev/null | tr '\t' '\n' | grep . || true
}

delete_vpc() { # delete_vpc <vpc ID>: deletes what the stack kept in it, then the VPC; returns 1 when it has to wait
  local vpc="$1" enis id
  enis="$(aws ec2 describe-network-interfaces --filters "Name=vpc-id,Values=$vpc" \
    --query 'length(NetworkInterfaces)' --output text)"
  if [[ "$enis" != "0" ]]; then
    info "$vpc still has $enis network interfaces; AgentCore can hold them for up to 8 hours. Try again later."
    return 1
  fi
  for id in $(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$vpc" --query 'Subnets[].SubnetId' --output text); do
    aws ec2 delete-subnet --subnet-id "$id" && info "deleted subnet $id"
  done
  for id in $(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=$vpc" \
    --query "SecurityGroups[?GroupName!='default'].GroupId" --output text); do
    aws ec2 delete-security-group --group-id "$id" >/dev/null && info "deleted security group $id"
  done
  # shellcheck disable=SC2016 # a JMESPath literal
  for id in $(aws ec2 describe-route-tables --filters "Name=vpc-id,Values=$vpc" \
    --query 'RouteTables[?length(Associations[?Main]) == `0`].RouteTableId' --output text); do
    aws ec2 delete-route-table --route-table-id "$id" && info "deleted route table $id"
  done
  aws ec2 delete-vpc --vpc-id "$vpc" && info "deleted VPC $vpc"
}

if [[ "$MODE" == "--delete-vpc" ]]; then
  step "Delete the VPC resources that the stack $STACK_NAME kept"
  [[ "$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" 2>&1)" == *"does not exist"* ]] ||
    die "stack $STACK_NAME still exists: run scripts/99_cleanup.sh first"
  vpcs="$(kept_vpcs)"
  [[ -n "$vpcs" ]] || {
    info "no VPC tagged agentcore:secure-vpc=$STACK_NAME/*"
    exit 0
  }
  # A stack name comes from the project name and the target, so in a shared account another
  # person's earlier stack of the same name can have left a VPC with the same tag: show each one first.
  for vpc in $vpcs; do
    info "$vpc ($(aws ec2 describe-vpcs --vpc-ids "$vpc" --query 'Vpcs[0].CidrBlock' --output text 2>/dev/null || echo '?')), tags:"
    aws ec2 describe-vpcs --vpc-ids "$vpc" --query 'Vpcs[0].Tags[].[Key, Value]' --output text 2>/dev/null |
      sed 's/^/      /' || true
    info "  $(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$vpc" --query 'length(Subnets)' --output text 2>/dev/null || echo '?') subnets, $(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=$vpc" --query "length(SecurityGroups[?GroupName!='default'])" --output text 2>/dev/null || echo '?') security groups besides the default one, and their route tables"
  done
  if [[ "$YES" != true ]]; then
    printf 'This deletes the VPCs above and their subnets, security groups and route tables, in account %s, Region %s.\n' "$CALLER_ACCOUNT" "$AWS_REGION"
    read -r -p "Type the project name ($PROJECT_NAME) to continue: " answer ||
      die "not confirmed; nothing deleted (there was no answer to read: run 99_cleanup.sh --delete-vpc --yes from a script)"
    [[ "$answer" == "$PROJECT_NAME" ]] || die "not confirmed; nothing deleted"
  fi
  waiting=0
  for vpc in $vpcs; do
    delete_vpc "$vpc" || waiting=$((waiting + 1))
  done
  ((waiting == 0)) || exit 1
  exit 0
fi

stack_state() { # prints present, absent, or unknown: <error>
  local out
  if out="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" 2>&1)"; then
    echo present
  elif grep -q 'does not exist' <<<"$out"; then
    echo absent
  else
    echo "unknown: $(head -n1 <<<"$out")"
  fi
}

if [[ "$YES" != true ]]; then
  if [[ "$(stack_state)" == absent ]]; then
    # The Fast path deploys no AgentCore stack, only the services stack.
    printf 'There is no stack %s in account %s, Region %s, so this deletes the services stack\n' "$STACK_NAME" "$CALLER_ACCOUNT" "$AWS_REGION"
    printf '%s with its synthetic data, and the CodeBuild records of earlier deploys of the project, if any.\n' "$SERVICES_STACK"
  else
    printf 'This deletes stack %s and its resources in account %s, Region %s, then the CodeBuild\n' "$STACK_NAME" "$CALLER_ACCOUNT" "$AWS_REGION"
    printf 'records of its image builds, then the services stack %s with its synthetic data.\n' "$SERVICES_STACK"
  fi
  if [[ "$DELETE_CDK_ASSETS" == true ]]; then
    printf 'With --delete-cdk-assets, it also deletes the CDK asset versions that its deploys uploaded to the\n'
    printf "account's CDK bootstrap bucket, which other Box projects with the same assets may use too.\n"
  fi
  read -r -p "Type the project name ($PROJECT_NAME) to continue: " answer ||
    die "not confirmed; nothing deleted (there was no answer to read: run 99_cleanup.sh --yes from a script)"
  [[ "$answer" == "$PROJECT_NAME" ]] || die "not confirmed; nothing deleted"
fi
if [[ "$LOG_RETENTION_DAYS" != 0 ]] && ! valid_retention_days "$LOG_RETENTION_DAYS"; then
  die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS isn't a CloudWatch Logs retention period: use 0 or one of ${LOG_RETENTION_VALUES[*]}"
fi

# The runtime ID goes with the stack, so note it first: the runtime's log group outlives the stack.
runtime_id="$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
  --query "Stacks[0].Outputs[?ExportName=='$STACK_NAME-$RUNTIME_NAME-RuntimeId'].OutputValue" --output text 2>/dev/null || true)"
[[ "$runtime_id" == "None" ]] && runtime_id=""

step "Note what the stack leaves behind (read-only)"
# Exact names and IDs from the stack's own resources, which go with the stack, added to what
# 04_deploy.sh recorded.
touch "$LOG_GROUPS_FILE"
{
  cat "$LOG_GROUPS_FILE"
  deployment_log_groups
} | grep . | LC_ALL=C sort -u >"$LOG_GROUPS_FILE.tmp" || true
mv "$LOG_GROUPS_FILE.tmp" "$LOG_GROUPS_FILE"
record_codebuild_builds
touch "$UPLOADS_FILE"
info "$(wc -l <"$LOG_GROUPS_FILE" | tr -d ' ') log groups, $(wc -l <"$BUILDS_FILE" | tr -d ' ') CodeBuild build records, $(wc -l <"$UPLOADS_FILE" | tr -d ' ') recorded CDK asset versions"

step "Remove every resource from the project, then deploy the empty project"
state="$(stack_state)"
state_before="$state"
if [[ "$state" == present ]]; then
  # remove all keeps your code and the Box profile; the deploy of the emptied project deletes the stack.
  ac remove all --yes
  ac deploy --target "$DEPLOY_TARGET" --yes || {
    warn "the teardown deploy failed; checking what's left"
    problems=$((problems + 1))
  }
elif [[ "$state" == absent ]]; then
  info "no stack $STACK_NAME: skipping the teardown deploy"
else
  warn "couldn't check stack $STACK_NAME (${state#unknown: }); skipping the teardown deploy"
  problems=$((problems + 1))
fi

step "Check what's left"
state="$(stack_state)"
case "$state" in
  absent)
    if [[ "$state_before" == absent ]]; then info "stack $STACK_NAME: not there, so nothing to delete"; else info "stack $STACK_NAME: deleted"; fi
    ;;
  present)
    warn "stack $STACK_NAME still exists"
    problems=$((problems + 1))
    ;;
  *)
    warn "couldn't check stack $STACK_NAME (${state#unknown: })"
    problems=$((problems + 1))
    ;;
esac

if [[ "$state" == absent ]]; then
  # The image builds' records: only IDs of the stack's own CodeBuild projects, which 04_deploy.sh and
  # this script read from the stack.
  if [[ -s "$BUILDS_FILE" ]]; then
    step "Delete the CodeBuild records of the stack's image builds"
    existing="$(mktemp)"
    while read -r -a chunk; do
      aws codebuild batch-get-builds --ids "${chunk[@]}" --output json 2>/dev/null </dev/null | jq -r '.builds[]?.id' >>"$existing" || true
    done < <(xargs -n 100 <"$BUILDS_FILE")
    builds_left=0
    if [[ -s "$existing" ]]; then
      while read -r -a chunk; do
        if aws codebuild batch-delete-builds --ids "${chunk[@]}" --output json </dev/null |
          jq -e '(.buildsNotDeleted // []) | length == 0' >/dev/null; then
          info "deleted ${#chunk[@]} build records: ${chunk[*]}"
        else
          warn "some CodeBuild build records weren't deleted: ${chunk[*]}"
          builds_left=1
          problems=$((problems + 1))
        fi
      done < <(xargs -n 100 <"$existing")
    else
      info "none left"
    fi
    rm -f "$existing"
    # Keep the record until every build is gone, so that a second run tries again.
    ((builds_left == 1)) || : >"$BUILDS_FILE"
  fi

  # The CDK asset versions that this project's deploys uploaded (04_deploy.sh): each one appeared
  # during the deploy, and the deploy's own asset manifest names its key. A Box project's keys are
  # strands-box/ and a hash of the content, so a later Box project's stack with the same asset uses
  # the same object without uploading it.
  if [[ -s "$UPLOADS_FILE" && "$DELETE_CDK_ASSETS" != true ]]; then
    step "CDK asset versions that this project's deploys uploaded (kept)"
    info "$(wc -l <"$UPLOADS_FILE" | tr -d ' ') versions in the CDK bootstrap bucket, listed in $UPLOADS_FILE, stay:"
    info "another Box project with the same asset (another copy of this sample, for example) uses the same"
    info "object. In an account where no other Box project deploys, delete them with --delete-cdk-assets."
  elif [[ -s "$UPLOADS_FILE" ]]; then
    step "Delete the CDK asset versions that this project's deploys uploaded (--delete-cdk-assets)"
    left="$(mktemp)"
    while IFS=$'\t' read -r bucket key version; do
      [[ -n "$bucket" && -n "$key" && -n "$version" ]] || continue
      if ! aws s3api head-object --bucket "$bucket" --key "$key" --version-id "$version" >/dev/null 2>&1 </dev/null; then
        info "s3://$bucket/$key ($version): already gone"
      elif aws s3api delete-object --bucket "$bucket" --key "$key" --version-id "$version" >/dev/null </dev/null; then
        info "s3://$bucket/$key ($version): deleted"
      else
        warn "s3://$bucket/$key ($version): couldn't delete it"
        printf '%s\t%s\t%s\n' "$bucket" "$key" "$version" >>"$left"
        problems=$((problems + 1))
      fi
    done <"$UPLOADS_FILE"
    mv "$left" "$UPLOADS_FILE"
  fi
else
  info "The stack is still there, so its CodeBuild records and CDK asset versions stay; run this script again."
fi

step "Delete the services stack $SERVICES_STACK (03_services.sh delete)"
# The synthetic bureau and loan system: its APIs, functions, tables, log groups and IAM roles.
# This script has already asked (or got --yes), so delete doesn't ask for the stack name again.
if ! "$SAMPLE_DIR/scripts/03_services.sh" delete --yes; then
  warn "03_services.sh delete didn't finish (see why above): run scripts/03_services.sh delete"
  problems=$((problems + 1))
fi

step "Log groups that teardown keeps"
# By their exact names: three at contained (the runtime's, the image build's and a Lambda
# function's), six at private-vpc (also a second Lambda function's, the DNS query logs and the VPC
# flow logs). The groups the stack deleted, such as the gateway's APPLICATION_LOGS, show as not there.
if [[ -s "$LOG_GROUPS_FILE" ]]; then
  kept=()
  while read -r group; do
    [[ "$(log_group_retention "$group")" == absent ]] || kept+=("$group")
  done <"$LOG_GROUPS_FILE"
  if ((${#kept[@]} == 0)); then
    info "none: every log group of the deployment is gone"
  else
    report_log_retention "${kept[@]}"
    if [[ "$LOG_RETENTION_DAYS" != 0 ]]; then
      info "Setting $LOG_RETENTION_DAYS days where a group has none (LOG_RETENTION_DAYS=0 leaves them as they are):"
      set_log_retention "${kept[@]}"
    fi
    info "To delete one: aws logs delete-log-group --log-group-name <name>$CLI_PROFILE_REGION"
  fi
else
  info "none on record: 04_deploy.sh records them after each deploy, and this script reads them from the stack before teardown"
fi
if [[ -n "$runtime_id" ]]; then
  info "The runtime's log group holds Box's records and spans and the agent's own lines, with message content left out:"
  info "  aws logs delete-log-group --log-group-name /aws/bedrock-agentcore/runtimes/${runtime_id}-DEFAULT$CLI_PROFILE_REGION"
fi

vpcs="$(kept_vpcs)"
if [[ -n "$vpcs" ]]; then
  info "VPC resources that the stack keeps (private-vpc), tagged agentcore:secure-vpc=$STACK_NAME/*: $(tr '\n' ' ' <<<"$vpcs")"
  info "  Delete them after AgentCore releases the network interfaces (up to 8 hours): scripts/99_cleanup.sh --delete-vpc"
fi

step "What stays at the account level (read-only)"
# Settings and resources that a deploy can create once for the whole account, and that other
# workloads may use: teardown leaves each. Where Transaction Search was off, deploy turned it on in the
# Region, unless the CLI's transactionSearch setting is false (scripts/04_deploy.sh), with three more
# changes: a CloudWatch Logs resource policy, where it was missing; X-Ray's Default indexing rule at
# 100% of spans; and Application Signals discovery, which creates its service-linked role and a
# service-linked CloudTrail channel. Turning Transaction Search off leaves those three as they are.
destination="$(aws xray get-trace-segment-destination --output json 2>/dev/null || true)"
if jq -e '.Destination == "CloudWatchLogs" and .Status == "ACTIVE"' <<<"${destination:-null}" >/dev/null 2>&1; then
  info "CloudWatch Transaction Search is on in $AWS_REGION, for every workload of the account. Once nothing else uses it, this turns it off, without undoing the other changes that turning it on made:"
  info "  aws xray update-trace-segment-destination --destination XRay$CLI_PROFILE_REGION"
fi
if aws logs describe-resource-policies --output json 2>/dev/null |
  jq -e 'any(.resourcePolicies[]?; .policyName == "TransactionSearchXRayAccess")' >/dev/null 2>&1; then
  info "The CloudWatch Logs resource policy TransactionSearchXRayAccess is in $AWS_REGION (deploy adds it, where it's missing, when it turns Transaction Search on). It lets X-Ray write to the log groups aws/spans and /aws/application-signals/data: once nothing in this Region uses Transaction Search or Application Signals, you can delete it:"
  info "  aws logs delete-resource-policy --policy-name TransactionSearchXRayAccess$CLI_PROFILE_REGION"
fi
indexed="$(aws xray get-indexing-rules --output json 2>/dev/null | jq -r 'first(.IndexingRules[]? | select(.Name == "Default")
  | .Rule.Probabilistic.DesiredSamplingPercentage | numbers | select(. > 1) | . + 0) // empty' 2>/dev/null || true)"
if [[ -n "$indexed" ]]; then
  info "X-Ray's Default indexing rule indexes $indexed% of spans in $AWS_REGION, for every workload of the account (deploy sets 100% when it turns Transaction Search on; by default, 1% is indexed, for free). Unless other workloads need more, this sets 1% again:"
  info "  aws xray update-indexing-rule --name Default --rule '{\"Probabilistic\": {\"DesiredSamplingPercentage\": 1}}'$CLI_PROFILE_REGION"
fi
if aws iam get-role --role-name AWSServiceRoleForCloudWatchApplicationSignals >/dev/null 2>&1; then
  info "The CloudWatch Application Signals service-linked role exists. Application Signals discovery creates it when it's missing, with a service-linked CloudTrail channel (aws-service-channel/application-signals/...), and deploy starts discovery when it turns Transaction Search on. Both stay: other workloads that use Application Signals rely on them."
fi
if aws iam get-role --role-name AWSServiceRoleForRoute53Resolver >/dev/null 2>&1; then
  info "The Route 53 Resolver service-linked role exists (a private-vpc deploy creates it for its DNS query logs when it's missing). It delivers Resolver query logs: once no Resolver query logging configuration is left in any Region, you can delete it:"
  info "  aws iam delete-service-linked-role --role-name AWSServiceRoleForRoute53Resolver$CLI_PROFILE"
fi
# AgentCore's own service-linked roles (AgentCore Developer Guide, "Using service-linked roles"):
# AgentCore creates each one with a runtime when the account has none, and teardown leaves it.
if aws iam get-role --role-name AWSServiceRoleForBedrockAgentCoreRuntimeIdentity >/dev/null 2>&1; then
  info "The AgentCore Runtime Identity service-linked role exists (AgentCore creates it when a deploy creates or updates the runtime and the role is missing, at any containment). It manages the runtimes' workload access tokens: once no AgentCore Runtime is left in any Region, you can delete it:"
  info "  aws iam delete-service-linked-role --role-name AWSServiceRoleForBedrockAgentCoreRuntimeIdentity$CLI_PROFILE"
fi
if aws iam get-role --role-name AWSServiceRoleForBedrockAgentCoreNetwork >/dev/null 2>&1; then
  info "The AgentCore Network service-linked role exists (AgentCore creates it when a private-vpc deploy creates the runtime in its VPC and the role is missing). It manages the network interfaces in your VPCs: once no AgentCore Runtime, Code Interpreter or Browser with a VPC configuration is left in any Region, you can delete it:"
  info "  aws iam delete-service-linked-role --role-name AWSServiceRoleForBedrockAgentCoreNetwork$CLI_PROFILE"
fi
if aws cloudformation describe-stacks --stack-name CDKToolkit >/dev/null 2>&1; then
  info "The CDK bootstrap stack CDKToolkit is in $AWS_REGION; other CDK apps of the account may use it"
fi

step "On your machine"
dev_tool="$(container_tool)"
info "Stop agentcore dev if it still runs: scripts/02_dev.sh down"
info "List the local dev images with $dev_tool images --filter 'reference=agentcore-dev/*', and remove each with $dev_tool rmi <image>."
info "If dev didn't stop cleanly, delete the files and folders named agentcore-dev-* in ${TMPDIR:-/tmp}: they hold credentials."
info "Part 2 (06_add_tools.sh) created nothing in AWS; 06_add_tools.sh remove takes it out of the project."
info "Delete the project folder when you're done: $PROJECT_DIR"

((problems == 0)) || die "$problems check(s) need attention; see the warnings above"
