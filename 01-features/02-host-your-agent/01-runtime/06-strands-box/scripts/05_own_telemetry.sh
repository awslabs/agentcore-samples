#!/usr/bin/env bash
# Step 5, optional: send Box's policy decisions to a CloudWatch Logs group that you own.
#
# By default, Box on AgentCore Runtime sends its records to the runtime's own log group,
# /aws/bedrock-agentcore/runtimes/<runtime ID>-DEFAULT (stream otel-rt-logs), which AgentCore Runtime
# creates and keeps after the runtime is gone. To use your own group instead (for example with its
# own retention and access policy), create it and its stream, and add a cloudwatch_logs [telemetry]
# table to the Box profile. Build copies the table into the AgentCore Runtime profile in place of the
# default target, and grants the execution role logs:PutLogEvents on that stream
# (agentcore/box-telemetry-policy-agent.json). Box's spans still go to the runtime's log group.
#
#   05_own_telemetry.sh          create /aws/box/<project> (stream agent), with a retention period,
#                                and add the table [telemetry.logs]
#   05_own_telemetry.sh remove   remove the table, and delete the log group if this script created it
# The script records in .work/ that it created the group, and 05 remove and 99_cleanup.sh delete
# the group only then: a group of that name that was there before can be someone else's.
# The group keeps events for LOG_RETENTION_DAYS (30 unless you set it). The group is the sample's own,
# so it gets 30 days even when LOG_RETENTION_DAYS=0, which applies to the deployment's groups only.
# Then run 04_deploy.sh (and restart agentcore dev, which sends its decisions there too). If you
# hardened the role with 08_harden_iam.sh, this script runs it again, so the group is allowed.
source "$(dirname "$0")/common.sh"
require_project
require_aws
cd "$PROJECT_DIR" || exit 1

GROUP="/aws/box/$PROJECT_NAME"
STREAM="$RUNTIME_NAME"
TABLE="telemetry.logs"
CREATED="$(run_file own-log-group.txt)"

add() {
  step "Create log group $GROUP, stream $STREAM"
  mkdir -p "$WORK_DIR"
  if aws logs create-log-group --log-group-name "$GROUP" 2>/dev/null; then
    printf '%s\n' "$GROUP" >"$CREATED"
    info "created it (recorded in $CREATED)"
  elif [[ -f "$CREATED" ]] && grep -qxF "$GROUP" "$CREATED"; then
    info "the log group exists: this script created it earlier"
  else
    warn "the log group $GROUP exists and this script didn't create it, so it may be someone else's; the scripts will send records to it but never delete it"
  fi
  aws logs create-log-stream --log-group-name "$GROUP" --log-stream-name "$STREAM" 2>/dev/null || info "the log stream exists"
  local days="$LOG_RETENTION_DAYS" current
  [[ "$days" != 0 ]] || days=30
  valid_retention_days "$days" ||
    die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS isn't a CloudWatch Logs retention period: use one of ${LOG_RETENTION_VALUES[*]}"
  current="$(log_group_retention "$GROUP")"
  case "$current" in
    none)
      aws logs put-retention-policy --log-group-name "$GROUP" --retention-in-days "$days"
      info "retention: $(log_group_retention "$GROUP") days"
      ;;
    absent) die "log group $GROUP isn't there: create-log-group failed (check your permissions)" ;;
    unknown:*) die "couldn't read log group $GROUP (${current#unknown: })" ;;
    *) info "retention: $current days (left as it is)" ;;
  esac

  step "Add [$TABLE] to $BOX_PROFILE"
  if grep -q "^\[$TABLE\]" "$BOX_PROFILE"; then
    info "already there"
  else
    printf '\n[%s]\nkind = "cloudwatch_logs"\nregion = "%s"\nlog_group = "%s"\nlog_stream = "%s"\ninclude = ["deny", "permit", "trace"]\nsecret.ref = "aws://"\n' \
      "$TABLE" "$AWS_REGION" "$GROUP" "$STREAM" >>"$BOX_PROFILE"
    info "added"
  fi
  sed -n "/^\[$TABLE\]/,/^secret/p" "$BOX_PROFILE" | sed 's/^/      /'
  if [[ -f iam/runtime-own-resources.json ]]; then
    # The hardened role may write only to the runtime's own log groups: allow this one too.
    "$SAMPLE_DIR/scripts/08_harden_iam.sh" >/dev/null && info "re-ran 08_harden_iam.sh, so the hardened role may write to $GROUP"
  fi
  info "Next: scripts/04_deploy.sh"
}

remove() {
  step "Remove [$TABLE] from $BOX_PROFILE"
  py - "$BOX_PROFILE" "$TABLE" <<'PY'
import re, sys
path, table = sys.argv[1:3]
text = open(path, encoding="utf-8").read()
# Drop the table up to the next table header, the next line that starts with "# strands-box-sample:",
# such as the start of 06_add_tools.sh's tables, or the end of the file.
text = re.sub(r"\n*\[" + re.escape(table) + r"\]\n(?:(?!\[|# strands-box-sample:).*\n?)*", "\n\n", text)
open(path, "w", encoding="utf-8").write(re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n")
PY
  step "Delete log group $GROUP"
  if [[ ! -f "$CREATED" ]] || ! grep -qxF "$GROUP" "$CREATED"; then
    info "left as it is: this script didn't create it (aws logs delete-log-group --log-group-name $GROUP deletes it)"
  elif aws logs delete-log-group --log-group-name "$GROUP" 2>/dev/null; then
    rm -f "$CREATED"
    info "deleted"
  else
    rm -f "$CREATED"
    info "no log group $GROUP"
  fi
}

case "${1:-add}" in
  add) add ;;
  remove) remove ;;
  *) die "usage: 05_own_telemetry.sh [add|remove]" ;;
esac
