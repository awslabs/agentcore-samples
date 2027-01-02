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
# Besides the stack, it deletes only what it can prove this project made: the CodeBuild records of
# the stack's own image builds, and the log group of 05_own_telemetry.sh when that script created
# it. The CDK asset versions that this project's deploys uploaded to the account's CDK bootstrap
# bucket stay unless you ask: an asset's key is strands-box/ and a hash of its content, so another
# Box project's stack with the same asset (another copy of this sample, for example) uses the same
# object, and deleting it would break that stack's next update or rollback. The log groups that
# teardown keeps get LOG_RETENTION_DAYS (30 unless you set it; 0 leaves them as they are) where they
# have no retention: three at contained (the runtime's, the image build's and a Lambda function's),
# six at private-vpc (also a second Lambda function's, the DNS query logs and the VPC flow logs).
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
    read -r -p "Type the project name ($PROJECT_NAME) to continue: " answer
    [[ "$answer" == "$PROJECT_NAME" ]] || die "not confirmed; nothing deleted"
  fi
  waiting=0
  for vpc in $vpcs; do
    delete_vpc "$vpc" || waiting=$((waiting + 1))
  done
  ((waiting == 0)) || exit 1
  exit 0
fi

if [[ "$YES" != true ]]; then
  printf 'This deletes stack %s and its resources in account %s, Region %s, then the CodeBuild\n' "$STACK_NAME" "$CALLER_ACCOUNT" "$AWS_REGION"
  printf 'records of its image builds, and the log group /aws/box/%s if 05_own_telemetry.sh created it.\n' "$PROJECT_NAME"
  if [[ "$DELETE_CDK_ASSETS" == true ]]; then
    printf 'With --delete-cdk-assets, it also deletes the CDK asset versions that its deploys uploaded to the\n'
    printf "account's CDK bootstrap bucket, which other Box projects with the same assets may use too.\n"
  fi
  read -r -p "Type the project name ($PROJECT_NAME) to continue: " answer
  [[ "$answer" == "$PROJECT_NAME" ]] || die "not confirmed; nothing deleted"
fi
if [[ "$LOG_RETENTION_DAYS" != 0 ]] && ! valid_retention_days "$LOG_RETENTION_DAYS"; then
  die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS isn't a CloudWatch Logs retention period: use 0 or one of ${LOG_RETENTION_VALUES[*]}"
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
if [[ "$state" == present ]]; then
  # remove all keeps your code and the Box profile; the deploy of the emptied project deletes the
  # stack, then the credential providers that the CLI created.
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
  absent) info "stack $STACK_NAME: deleted" ;;
  present)
    warn "stack $STACK_NAME still exists"
    problems=$((problems + 1))
    ;;
  *)
    warn "couldn't check stack $STACK_NAME (${state#unknown: })"
    problems=$((problems + 1))
    ;;
esac

if out="$(aws bedrock-agentcore-control get-api-key-credential-provider --name "$CREDENTIAL_PROVIDER" 2>&1)"; then
  # The CLI deletes the provider after a successful teardown. A teardown that failed earlier can
  # forget it, so delete it if it's still there.
  warn "credential provider $CREDENTIAL_PROVIDER is still in AgentCore Identity; deleting it"
  aws bedrock-agentcore-control delete-api-key-credential-provider --name "$CREDENTIAL_PROVIDER"
elif grep -q 'ResourceNotFoundException' <<<"$out"; then
  info "credential provider $CREDENTIAL_PROVIDER: deleted"
else
  warn "couldn't check credential provider $CREDENTIAL_PROVIDER ($(head -n1 <<<"$out"))"
  problems=$((problems + 1))
fi

# The log group that 05_own_telemetry.sh creates for Box's decisions: deleted only when that script
# recorded that it created it, because a group of that name can be someone else's.
own_group="/aws/box/$PROJECT_NAME"
own_record="$(run_file own-log-group.txt)"
case "$(log_group_retention "$own_group")" in
  absent) rm -f "$own_record" ;;
  unknown:*) warn "couldn't check log group $own_group" ;;
  *)
    if [[ -f "$own_record" ]] && grep -qxF "$own_group" "$own_record"; then
      aws logs delete-log-group --log-group-name "$own_group" && info "log group $own_group: deleted" && rm -f "$own_record"
    else
      info "log group $own_group: left as it is, because 05_own_telemetry.sh from this folder didn't create it"
    fi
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
    info "To delete one: aws logs delete-log-group --log-group-name <name>"
  fi
else
  info "no record of the deployment's log groups (deploy with scripts/04_deploy.sh to record them)"
fi
if [[ -n "$runtime_id" ]]; then
  info "The runtime's log group holds the conversation (prompts, answers and tool output) and Box's records and spans:"
  info "  aws logs delete-log-group --log-group-name /aws/bedrock-agentcore/runtimes/${runtime_id}-DEFAULT"
fi

vpcs="$(kept_vpcs)"
if [[ -n "$vpcs" ]]; then
  info "VPC resources that the stack keeps (private-vpc), tagged agentcore:secure-vpc=$STACK_NAME/*: $(tr '\n' ' ' <<<"$vpcs")"
  info "  Delete them after AgentCore releases the network interfaces (up to 8 hours): scripts/99_cleanup.sh --delete-vpc"
fi

step "On your machine"
# remove all drops AGENTCORE_CREDENTIAL_GITHUB from agentcore/.env.local; drop a dev copy too.
if [[ -f agentcore/.env.local ]] && grep -q '^GITHUB_TOKEN=' agentcore/.env.local; then
  py - agentcore/.env.local <<'PY'
import os, sys
path = sys.argv[1]
lines = [line for line in open(path, encoding="utf-8").read().splitlines() if not line.startswith("GITHUB_TOKEN=")]
fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as out:
    out.write("\n".join(lines) + "\n")
os.replace(path + ".tmp", path)
PY
  info "removed the GitHub token from agentcore/.env.local"
fi
info "Revoke the GitHub token in your GitHub settings if you created it for this sample."
dev_tool="$(container_tool)"
info "Stop agentcore dev if it still runs: scripts/02_dev.sh down"
info "List the local dev images with $dev_tool images --filter 'reference=agentcore-dev/*', and remove each with $dev_tool rmi <image>."
info "If dev didn't stop cleanly, delete the files and folders named agentcore-dev-* in ${TMPDIR:-/tmp}: they hold credentials."
info "Part 2 (06_add_tools.sh) created nothing in AWS; 06_add_tools.sh remove takes it out of the project."
info "Delete the project folder when you're done: $PROJECT_DIR"

((problems == 0)) || die "$problems check(s) need attention; see the warnings above"
