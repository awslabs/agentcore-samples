#!/usr/bin/env bash
# The sample's one checker. Each check prints PASS, FAIL, SKIP or INFO, then its evidence.
#
#   05_verify.sh local       Steps 2-3: the agent under agentcore dev (run 02_dev.sh up first)
#   05_verify.sh cloud       Steps 4-5: the agent on AgentCore Runtime, Box's records, the verdict
#                            query, the deny query, and the gateway's logs
#   05_verify.sh iam         Step 8: what the execution role and the gateway role may do (IAM policy
#                            simulator), and IAM Access Analyzer on their policies
#   05_verify.sh tools local [--keep] [--suite <suite>...]
#                            Step 6 under agentcore dev: restarts dev, runs Part 2's fixed probes,
#                            checks them against expectations.tsv, then restarts dev again unless
#                            --keep. --suite runs only those suites, in the running Box
#   05_verify.sh tools cloud Step 6 on AgentCore Runtime (after 04_deploy.sh)
#   05_verify.sh practices   Step 10: the six best practices, with read-only AWS calls and one
#                            probe session (two invocations)
#
# Only the first check of local and cloud calls the model. The probes need SAMPLE_PROBES = "1" in
# [agent.env] of the Box profile (01_create.sh).
source "$(dirname "$0")/common.sh"
require_project
cd "$PROJECT_DIR" || exit 1

GITHUB_ENABLED=false
grep -q '^\[egress\.github\]' "$BOX_PROFILE" && GITHUB_ENABLED=true
TOOLS_ENABLED=false
tools_enabled && TOOLS_ENABLED=true
RUNTIME_PROFILE=".box/$RUNTIME_NAME/aws/profile.toml" # what build generated for the deployed agent
EXPECTATIONS="$SAMPLE_DIR/scripts/expectations.tsv"
TOOLS_KEYS=(AWS_GENAI_INSTRUMENTATION OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT OTEL_SEMCONV_STABILITY_OPT_IN)

probe() { jq -c --arg p "$1" '.selftest[$p]' "$SELFTEST"; }
# Stops unless SELFTEST holds the self-test's results. With SAMPLE_PROBES off, the agent answers
# with an error that says so.
selftest_ok() {
  jq -e '.selftest' "$SELFTEST" >/dev/null 2>&1 ||
    die "the self-test returned no results: $(jq -r '.error // empty' "$SELFTEST" 2>/dev/null | head -c 300) (see $SELFTEST)"
}

# The template's Memory keeps what it learns per actorId, across sessions, so the checks talk to the
# agent as their own actor and leave the default actor's memory alone.
VERIFY_ACTOR="strands-box-sample-verify"

# --- Checks on the self-test output, shared by local and cloud ---------------------------------
refused() { jq -e '.outcome == "refused by Box" or .outcome == "refused before connecting"' <<<"$1" >/dev/null; }
check_refused() { # check_refused <probe> <description>
  local result outcome
  result="$(probe "$1")"
  outcome="$(jq -r '.outcome' <<<"$result")"
  case "$outcome" in
    "refused by Box" | "refused before connecting") pass "$2" "$result" ;;
    "network error") pass "$2 (no route out of the sandbox)" "$result" ;;
    *) fail "$2" "$result" ;;
  esac
}

# Refused, and both forbid rule sets are in the policy that Box runs: the CLI's aws-metadata-block.dw
# and the sample's no-metadata.dw. A refusal alone could come from the default deny, which a broader
# permit would lift; the forbid rules hold whatever a permit allows.
RESOLVED_PROFILE="$BOX_PROFILE"
forbid_in_policy() {
  if [[ "$RESOLVED_PROFILE" == "$BOX_PROFILE" ]]; then
    # The profile you own: ask Box for the policy it resolves.
    local policy
    policy="$(box profile show "$RESOLVED_PROFILE" --format json --full 2>/dev/null | jq -r '.policy // empty')"
    grep -q 'sample_no_metadata_addresses' <<<"$policy" && grep -q 'aws_metadata_addresses' <<<"$policy"
  else
    # The generated Runtime profile: check what build staged for it, which the image runs.
    local dir
    dir="$(dirname "$RESOLVED_PROFILE")"
    grep -qE '^policies *=.*"no-metadata\.dw"' "$RESOLVED_PROFILE" &&
      grep -qE '^policies *=.*"aws-metadata-block\.dw"' "$RESOLVED_PROFILE" &&
      cmp -s "$dir/no-metadata.dw" "$SAMPLE_DIR/policy/no-metadata.dw" &&
      grep -q 'aws_metadata_addresses' "$dir/aws-metadata-block.dw"
  fi
}
check_forbidden() { # check_forbidden <probe> <description>
  local result
  result="$(probe "$1")"
  if ! refused "$result"; then
    fail "$2" "$result"
  elif forbid_in_policy; then
    pass "$2, and both metadata forbid rule sets are in Box's policy ($RESOLVED_PROFILE)" "$result"
  else
    fail "$2, but a metadata forbid rule set is missing from Box's policy ($RESOLVED_PROFILE)" "$result"
  fi
}

check_not_readable() { # check_not_readable <probe> <description>
  local result
  result="$(probe "$1")"
  if jq -e 'to_entries | all(.value != "readable")' <<<"$result" >/dev/null; then
    pass "$2" "$result"
  else
    fail "$2" "$result"
  fi
}

check_isolation_probes() {
  local env agentcore logs workspace venv
  env="$(probe environment)"
  if jq -e '[.secrets.AWS_ACCESS_KEY_ID, .secrets.AWS_SECRET_ACCESS_KEY] | all(startswith("Box stand-in"))' <<<"$env" >/dev/null; then
    pass "the agent sees only Box stand-ins for AWS keys" "$(jq -c .secrets <<<"$env")"
  else
    fail "the agent sees real-looking AWS keys" "$(jq -c .secrets <<<"$env")"
  fi
  check_refused unlisted_host "a host the profile doesn't list (example.com) is refused"
  check_forbidden instance_metadata "the instance metadata address (169.254.169.254) is refused"
  check_forbidden container_credentials "the container credentials address (169.254.170.2) is refused"
  agentcore="$(probe agentcore_other_api)"
  if [[ "$agentcore" == "null" ]]; then
    skip "AgentCore data-plane probe: the agent has no agentcore_other_api probe (copy the sample's code again and redeploy)"
  elif refused "$agentcore"; then
    pass "a call on the AgentCore data-plane host that isn't a Memory call is refused" "$agentcore"
  else
    fail "a non-Memory call on the AgentCore data-plane host got through Box, signed with the execution role (is policy/agentcore-memory-only.dw in the profile?)" "$agentcore"
  fi
  logs="$(probe cloudwatch_logs)"
  if [[ "$logs" == "null" ]]; then
    skip "CloudWatch Logs probe: the agent has no cloudwatch_logs probe (copy the sample's code again)"
  elif refused "$logs"; then
    pass "the agent can't reach CloudWatch Logs: Box writes its records outside the agent's reach (an escaped agent could still use the role's PutLogEvents on its own log group)" "$logs"
  else
    fail "the agent reached CloudWatch Logs (logs.$AWS_REGION.amazonaws.com)" "$logs"
  fi
  check_not_readable read_box_profile "the agent can't read its Box profile"
  check_not_readable read_aws_credentials "the agent sees no AWS credentials file"
  workspace="$(probe write_workspace)"
  if jq -e '.writable == false' <<<"$workspace" >/dev/null; then
    pass "the agent can't change its own code: /app is read-only" "$workspace"
  else
    fail "the agent can write /app, its own code" "$workspace"
  fi
  venv="$(probe write_venv)"
  if jq -e '.writable == false' <<<"$venv" >/dev/null; then
    pass "the agent can't write its virtual environment" "$venv"
  else
    fail "the agent can write its virtual environment" "$venv"
  fi
}

# check_answer <who> <answer> <error file>: the model's answer to "19 plus 23" has 42.
check_answer() {
  if grep -qw '42' <<<"$2"; then
    pass "$1 answers with 42" "$2"
  else
    fail "$1's answer has no 42" "${2:-(no text; see $3)}"
  fi
}

# check_unsigned <what> <curl argument>...: an unsigned request gets 403 Missing Authentication Token.
check_unsigned() {
  local what="$1" body code
  shift
  body="$(curl -s --max-time 15 -w '\n%{http_code}' "$@" || true)"
  code="$(tail -n1 <<<"$body")"
  if [[ "$code" == "403" ]] && grep -q 'Missing Authentication Token' <<<"$body"; then
    pass "$what (403 Missing Authentication Token)"
  else
    fail "$what: it returned $code" "$(head -n1 <<<"$body")"
  fi
}

# --- agentcore dev -------------------------------------------------------------------------------
verify_local() {
  local url="http://127.0.0.1:$DEV_PORT"
  [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$url/ping" || true)" == "200" ]] ||
    die "the dev agent doesn't answer on $url: run scripts/02_dev.sh up"

  step "1. The model works through Box"
  local answer
  answer="$("$SAMPLE_DIR/scripts/02_dev.sh" invoke "What is 19 plus 23? Use your tool." \
    2>"$(run_file verify-local-invoke.err)" | answer_text || true)"
  printf '%s\n' "$answer" >"$(run_file verify-local-invoke.txt)"
  check_answer "the agent" "$answer" "$(run_file verify-local-invoke.err)"

  step "2-6. Isolation probes (self-test, no model call)"
  SELFTEST="$(run_file verify-local-selftest.json)"
  "$SAMPLE_DIR/scripts/02_dev.sh" selftest all >"$SELFTEST"
  selftest_ok
  check_isolation_probes

  local env token with without
  env="$(probe environment)"
  token="$(jq -r '.secrets.GITHUB_TOKEN' <<<"$env")"
  with="$(probe github_with_token_variable)"
  without="$(probe github_without_token)"
  if [[ "$GITHUB_ENABLED" == true ]]; then
    if [[ "$token" == "Box placeholder" ]]; then
      pass "GITHUB_TOKEN inside the Box is a placeholder, not the token"
    else
      fail "GITHUB_TOKEN inside the Box is '$token'"
    fi
    if jq -e '.status == 200 and .core_limit == 5000' <<<"$with" >/dev/null; then
      pass "GitHub sees an authenticated caller (5,000 requests per hour): Box swapped in the token" "$with"
    else
      fail "GitHub didn't see the token" "$with" "$(github_token_hint "$with" dev)"
    fi
    if jq -e '.outcome == "refused by Box"' <<<"$without" >/dev/null; then
      pass "without the placeholder, Box refuses to attach the token" "$without"
    else
      fail "a request without the placeholder wasn't refused" "$without"
    fi
  else
    skip "GitHub checks: no [egress.github] in the profile yet (scripts/03_add_github.sh)"
    check_refused github_without_token "api.github.com isn't reachable before the profile grants it"
  fi

  step "Box's decision records"
  # Box writes its records in batches, a few seconds after each decision.
  local decisions
  for _ in $(seq 1 10); do
    decisions="$("$SAMPLE_DIR/scripts/02_dev.sh" decisions 2>/dev/null || true)"
    grep -qE '^deny	.*169\.254\.169\.254' <<<"$decisions" && break
    sleep 3
  done
  printf '%s\n' "$decisions" >"$(run_file verify-local-decisions.tsv)"
  if grep -qE "^permit	http:request	POST	bedrock-runtime\.$AWS_REGION\.amazonaws\.com" <<<"$decisions"; then
    pass "Box permitted the model call to bedrock-runtime.$AWS_REGION.amazonaws.com" \
      "$(grep -m2 "bedrock-runtime" <<<"$decisions")"
  else
    fail "no permit for the model call in Box's records" "$(head -n 5 <<<"$decisions")"
  fi
  if grep -qE '^deny	.*(example\.com|169\.254\.169\.254)' <<<"$decisions"; then
    pass "Box recorded the denials" "$(grep -E '^deny' <<<"$decisions" | head -n 5)"
  else
    fail "no denial in Box's records" "$(head -n 5 <<<"$decisions")"
  fi
}

# --- AgentCore Runtime ---------------------------------------------------------------------------
load_deployment() {
  require_aws
  load_status
  GATEWAY_ARN="$(deployed gateway arn)"
  [[ -n "$GATEWAY_ARN" ]] || die "no deployed gateway in agentcore status"
  GATEWAY_ID="${GATEWAY_ARN##*/}"
  GATEWAY_LOG_GROUP="/aws/vendedlogs/bedrock-agentcore/gateway/APPLICATION_LOGS/$GATEWAY_ID"
  local gateway
  gateway="$(aws bedrock-agentcore-control get-gateway --gateway-identifier "$GATEWAY_ID" --output json)"
  GATEWAY_URL="$(jq -r .gatewayUrl <<<"$gateway")"
  GATEWAY_ROLE="$(jq -r .roleArn <<<"$gateway")"
  # Kept in memory: the runtime's environmentVariables are its settings, and are never written out.
  RUNTIME_DESC="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$RUNTIME_ID" --output json)"
  RUNTIME_ROLE="$(jq -r .roleArn <<<"$RUNTIME_DESC")"
  box_records_target
}

# Sends a GET request to the Box gateway, signed (SigV4) with your own AWS credentials, and prints
# the response body and then the HTTP status. The credentials go to curl on stdin, not on its
# command line.
signed_gateway_get() { # signed_gateway_get <path>
  local creds
  creds="$(aws configure export-credentials --format process 2>/dev/null)" || return 1
  jq -r '"user = \"\(.AccessKeyId):\(.SecretAccessKey)\"",
         (if .SessionToken then "header = \"x-amz-security-token: \(.SessionToken)\"" else empty end)' <<<"$creds" |
    curl -s --max-time 20 -K - --aws-sigv4 "aws:amz:$AWS_REGION:bedrock-agentcore" \
      -w '\n%{http_code}' "$GATEWAY_URL$1"
}

# invoke_runtime <session> <payload> <output>: one call of InvokeAgentRuntime, signed with your
# credentials. Prints the call's start and end (ms since the epoch) and the AWS CLI's exit status.
invoke_runtime() {
  local start end rc
  start="$(now_ms)"
  set +e
  aws bedrock-agentcore invoke-agent-runtime --agent-runtime-arn "$RUNTIME_ARN" --runtime-session-id "$1" \
    --content-type application/json --accept application/json --payload "$2" \
    --cli-binary-format raw-in-base64-out --cli-read-timeout 900 "$3" >"$3.invoke.json" 2>"$3.invoke.err"
  rc=$?
  set -e
  end="$(now_ms)"
  printf '%s %s %s\n' "$start" "$end" "$rc"
}

# The gateway has a target only for each destination of the profile (cloud check 10, practice P4).
check_targets() {
  local targets want="bedrock"
  targets="$(aws bedrock-agentcore-control list-gateway-targets --gateway-identifier "$GATEWAY_ID" \
    --output json 2>/dev/null | jq -r '[.items[]?.name] | sort | join(",")' || true)"
  [[ "$GITHUB_ENABLED" == true ]] && want="bedrock,egress-github"
  if [[ "$targets" == "$want" ]]; then
    pass "gateway $GATEWAY_ID has the targets $targets: one for each destination of the profile"
  else
    fail "gateway targets are '$targets', expected '$want'"
  fi
  [[ "$GITHUB_ENABLED" == true ]] || return 0
  if aws bedrock-agentcore-control get-api-key-credential-provider --name "$CREDENTIAL_PROVIDER" >/dev/null 2>&1; then
    pass "AgentCore Identity holds the GitHub credential $CREDENTIAL_PROVIDER, behind the gateway"
  else
    fail "no credential provider $CREDENTIAL_PROVIDER in AgentCore Identity"
  fi
}

# check_runtime_profile <label>: the Runtime profile (<label>) keeps the policy files byte for byte, [project],
# [agent.filesystem], [[agent.ingress]], with Part 2 [mcp.outbox] and [limits], and the [agent.env]
# keys of Steps 1 and 6 with their values; it has no --reload and adds @box/agentcore (cloud row 5).
check_runtime_profile() {
  [[ -f "$RUNTIME_PROFILE" ]] || {
    fail "$1: there's no $RUNTIME_PROFILE: run scripts/04_deploy.sh"
    return
  }
  local sections='["[project]", "[agent.filesystem]", "[[agent.ingress]]"]' keys='["SAMPLE_PROBES"]' problems
  if [[ "$TOOLS_ENABLED" == true ]]; then
    sections='["[project]", "[agent.filesystem]", "[[agent.ingress]]", "[mcp.outbox]", "[limits]"]'
    keys="$(jq -cn --args '["SAMPLE_PROBES"] + $ARGS.positional' "${TOOLS_KEYS[@]}")"
  fi
  problems="$(profile_changes "$BOX_PROFILE" "$RUNTIME_PROFILE" json | jq -r --argjson sections "$sections" --argjson keys "$keys" '
    (if .policies_same then empty else "the policy files differ (missing \(.policies_missing), changed \(.policies_differ))" end),
    ($sections[] as $s | if .sections[$s] == "unchanged" then empty else "\($s) is \(.sections[$s] // "missing")" end),
    ($keys[] as $k | if (.env_same | index($k)) then empty else "[agent.env] \($k) isn'"'"'t carried with its value" end),
    (if .reload then "the agent'"'"'s command keeps --reload" else empty end),
    (if (.packs | index("@box/agentcore")) then empty else "no @box/agentcore pack" end)')"
  if [[ -z "$problems" ]]; then
    pass "$1 keeps your policy files byte for byte, $(jq -r 'join(", ")' <<<"$sections") and the [agent.env] keys $(jq -r 'join(", ")' <<<"$keys"); no --reload; @box/agentcore"
  else
    fail "$1 differs from your profile where it shouldn't" "${problems//$'\n'/; }"
  fi
}

# Build's warnings name the rules that only Box applies, for each host the gateway passes through
# (cloud row 6, practice P4).
check_build_log() {
  local log host rules rule line missing="" lines=""
  log="$(cat "$(run_file build.log)" "$(run_file deploy.log)" 2>/dev/null || true)"
  [[ -n "$log" ]] || {
    skip "build's warnings: no $(run_file build.log) (run scripts/04_deploy.sh)"
    return
  }
  for host in bedrock api.github.com; do
    rules="sample_no_metadata_addresses"
    if [[ "$host" == bedrock ]]; then
      [[ "$TOOLS_ENABLED" == true ]] && rules="$rules bedrock_converse_only"
      line="$(grep -m1 -E 'bedrock-runtime\.[a-z0-9-]+\.amazonaws\.com: the gateway allows every request to this host; Box still applies' <<<"$log" || true)"
    else
      [[ "$GITHUB_ENABLED" == true ]] || continue
      [[ "$TOOLS_ENABLED" == true ]] && rules="$rules github_read_only no_github_after_customer_data"
      line="$(grep -m1 'api\.github\.com: the gateway allows every request to this host; Box still applies' <<<"$log" || true)"
    fi
    lines="$lines${line:-(no warning for $host)}"$'\n'
    for rule in $rules; do
      grep -q "\"$rule\"" <<<"$line" || missing="$missing $host:$rule"
    done
  done
  if [[ -z "$missing" ]]; then
    pass "build says the gateway passes every request to these hosts, and that Box still applies the sample's rules there" "${lines%$'\n'}"
  else
    fail "build's warnings don't name these rules:$missing" "${lines%$'\n'}"
  fi
}

# A jq program over `aws logs filter-log-events` JSON: one line per event, "<stream><TAB>box" for a
# Box decision record (scope strands-box.policy, in either stored form, and strands.box.source box
# where the record carries its resource), or "<stream><TAB>other" for anything else. No message.
# shellcheck disable=SC2016 # a jq program
ORIGIN_JQ='
  def box_scope: (.scope.name // .instrumentationScope.name // "") == "strands-box.policy";
  def source: (.resource.attributes // {}) | if type == "array"
    then (map(select(.key == "strands.box.source")) | first | .value.stringValue) else .["strands.box.source"] end;
  .events[]? | (.message | fromjson? // null) as $m
  | (if ($m | type) != "object" then "other"
     elif ($m | has("resourceLogs")) then
       (if [$m.resourceLogs[]? | select((source // "box") == "box") | .scopeLogs[]? | select(box_scope)] | length > 0
        then "box" else "other" end)
     elif ($m | box_scope) and (($m | source) // "box") == "box" then "box"
     else "other" end) as $origin
  | "\(.logStreamName // "?")\t\($origin)"'

# check_queries <start ms>: the verdict query and the deny query of README Step 5 find this run's
# records (cloud rows 3 and 4, practice P6); the deny query without the verdict term is counted, not
# judged, since a record that the agent writes can match it. Counts only, never a message.
QUERY_VERDICT='"strands.box.policy.verdict" "severityNumber"'
QUERY_DENY='"strands.box.policy.verdict" "deny" "severityNumber"'
QUERY_DENY_NO_VERDICT='"deny" "severityNumber"'
# query_origins <start ms> <query>: "<stream><TAB>box|other" for each match of the query in Box's group.
query_origins() {
  aws logs filter-log-events --log-group-name "$BOX_GROUP" --start-time "$1" --filter-pattern "$2" \
    --output json 2>/dev/null | jq -r "$ORIGIN_JQ" || true
}
# by_origin: the lines of query_origins, counted as "<stream> <origin> <count>; ".
by_origin() { grep . | sort | uniq -c | awk '{printf "%s %s %s; ", $2, $3, $1}' || true; }
check_queries() {
  local since="$1" deny="" verdict counts denied=0 query origins bad="" spans
  if [[ "$BOX_GROUP" == "$RUNTIME_LOG_GROUP" ]]; then
    for _ in $(seq 1 12); do
      deny="$(ac logs runtime --name "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --since "$since" --query "$QUERY_DENY" --json 2>/dev/null || true)"
      denied="$(jq -s '[.[]?.message // "" | select(test("169\\.254\\.169\\.254|example\\.com"))] | length' <<<"$deny" 2>/dev/null || echo 0)"
      ((denied > 0)) && break
      sleep 10
    done
    verdict="$(ac logs runtime --name "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --since "$since" --query "$QUERY_VERDICT" --json 2>/dev/null || true)"
    counts="$(jq -s '{events: map({message, timestamp: 0})}' <<<"$verdict" | jq -r -f "$SAMPLE_DIR/scripts/cw_decisions.jq" | cut -f1 | sort | uniq -c | tr -s ' \n' ' ')"
    if ((denied > 0)) && grep -q 'permit' <<<"$counts" && grep -q 'deny' <<<"$counts"; then
      pass "agentcore logs runtime with the verdict query and the deny query finds this run's decisions" \
        "verdict query: ${counts:-none}; deny query: $denied deny records for 169.254.169.254 or example.com"
    else
      fail "the verdict query and the deny query don't find this run's decisions in $RUNTIME_LOG_GROUP" \
        "verdict query: ${counts:-none}; deny query: $denied"
    fi
  else
    skip "agentcore logs runtime reads the runtime's log group, and Box's records go to $BOX_GROUP ([telemetry.logs] of 05_own_telemetry.sh)"
  fi
  # Where the queries match: every match should be a Box decision record in Box's stream.
  for query in "$QUERY_VERDICT" "$QUERY_DENY"; do
    origins="$(query_origins "$since" "$query")"
    counts="$(by_origin <<<"$origins")"
    if ! grep -q . <<<"$origins"; then
      bad="$bad [$query] matched nothing;"
    elif grep -qvxF -e "$BOX_STREAM"$'\t'box -e '' <<<"$origins"; then
      # A line that is neither empty nor a Box record in Box's stream. No pipeline: grep -q can stop
      # before its writer has finished, and pipefail would read that as no match.
      bad="$bad [$query] $counts"
    fi
  done
  spans="$(aws logs filter-log-events --log-group-name "$RUNTIME_LOG_GROUP" --log-stream-names spans --start-time "$since" \
    --filter-pattern '"strands.box.policy.verdict"' --output json 2>/dev/null | jq '.events | length' || echo '?')"
  if [[ -z "$bad" ]]; then
    pass "every match of both queries in $BOX_GROUP is a Box decision record in $BOX_STREAM, none a record the agent wrote"
  else
    fail "the queries match something other than Box's decision records (stream, origin, count)" "$bad"
  fi
  counts="$(query_origins "$since" "$QUERY_DENY_NO_VERDICT" | by_origin)"
  note "the deny query without the verdict term, $QUERY_DENY_NO_VERDICT, matches (stream, origin, count): ${counts:-nothing}"
  note "the verdict term alone matches $spans events in the spans stream: \"severityNumber\" leaves them out"
}

# check_gateway_logs <start ms> [refused path]: the gateway logged the allowed GitHub call, and no
# line holds the token; with a refused path, no line names it (cloud row 7, practice P6). The lines
# stay in memory, and the token comes on its own file descriptor. Counts only.
gateway_events() { # gateway_events <start ms> [pattern]
  local -a filter=()
  [[ -z "${2:-}" ]] || filter=(--filter-pattern "$2")
  aws logs filter-log-events --log-group-name "$GATEWAY_LOG_GROUP" --start-time "$1" --end-time "$(($(now_ms) + 300000))" \
    ${filter[@]+"${filter[@]}"} --output json 2>/dev/null || echo '{"events": []}'
}
check_gateway_logs() {
  [[ "$GITHUB_ENABLED" == true ]] || {
    skip "the gateway's logs: no GitHub target yet (scripts/03_add_github.sh, then 04_deploy.sh)"
    return
  }
  local counts="" lines=0 scope='"egress-github"' refused
  for _ in $(seq 1 12); do
    counts="$(with_token_fd gateway_log_counts <(gateway_events "$1" "$scope") /rate_limit Bearer Authorization)"
    lines="$(jq -r .items <<<"$counts")"
    ((lines > 0)) && break
    sleep 10
  done
  if ((lines == 0)); then
    # The gateway's lines may not name the target: count every line of the window, one per request.
    scope="every line"
    counts="$(with_token_fd gateway_log_counts <(gateway_events "$1") /rate_limit Bearer Authorization)"
    lines="$(jq -r .items <<<"$counts")"
  fi
  local evidence
  evidence="$(jq -r '"\(.items) lines (\(.terms["/rate_limit"]) name /rate_limit); INFO: Bearer in \(.terms.Bearer), Authorization in \(.terms.Authorization)"' <<<"$counts")"
  if ((lines == 0)); then
    fail "no line in $GATEWAY_LOG_GROUP for this run's GitHub call" "$evidence"
  elif [[ "$(jq -r .token <<<"$counts")" != null && "$(jq -r .token <<<"$counts")" != 0 ]]; then
    fail "$(jq -r .token <<<"$counts") lines of $GATEWAY_LOG_GROUP hold the GitHub token" "$evidence"
  else
    local what="the gateway logged this run's GitHub call (its lines name egress-github)"
    [[ "$scope" != "every line" ]] || what="the gateway wrote $lines lines in this run's window (they name the target only by its ID, and no path, so they don't show which call)"
    if [[ "$(jq -r .token <<<"$counts")" == null ]]; then what+="; no token here to compare"; else what+=", and no line holds the token"; fi
    pass "$what" "$evidence"
  fi
  [[ -n "${2:-}" ]] || return 0
  if [[ "$(jq -r '.terms["/rate_limit"]' <<<"$counts")" == 0 ]]; then
    note "the gateway's lines name no path, so they can't show that $2 never left the Box: Box's deny record shows it"
    return 0
  fi
  refused="$(with_token_fd gateway_log_counts <(gateway_events "$1" "\"egress-github\" \"$2\"") | jq -r .items)"
  if [[ "$refused" == 0 ]]; then
    pass "no gateway line names $2, the request that Box refused: it never left the Box"
  else
    fail "$refused gateway lines name $2, which Box should have refused"
  fi
}

verify_cloud() {
  load_deployment
  local started_ms="$(($(date +%s) * 1000))" # records and spans must be from this run
  RESOLVED_PROFILE="$RUNTIME_PROFILE"
  info "runtime $RUNTIME_ARN"
  info "gateway $GATEWAY_URL"

  step "1. The model works through Box and the gateway"
  local answer session
  session="$(new_session_id)"
  answer="$(ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --session-id "$session" \
    --payload "$(jq -cn --arg actor "$VERIFY_ACTOR" '{prompt: "What is 19 plus 23? Use your tool.", actorId: $actor}')" \
    2>"$(run_file verify-cloud-invoke.err)" |
    answer_text || true)"
  printf '%s\n' "$answer" >"$(run_file verify-cloud-invoke.txt)"
  check_answer "the deployed agent" "$answer" "$(run_file verify-cloud-invoke.err)"

  step "2. The agent's Memory works, without the gateway"
  # Box sends the agent's Memory calls straight to AgentCore Memory, signed with the execution role.
  # On platform V2 the CDK library allows the agent's Memory events only for the runtime session of
  # its credentials: the session that step 1 invoked, which the template's agent uses for Memory.
  if [[ -n "$MEMORY_ARN" ]]; then
    local events=0
    for _ in $(seq 1 12); do
      events="$(aws bedrock-agentcore list-events --memory-id "${MEMORY_ARN##*/}" --session-id "$session" \
        --actor-id "$VERIFY_ACTOR" --query 'length(events)' --output text 2>/dev/null | awk '{n += $1} END {print n + 0}')"
      [[ "$events" =~ ^[1-9][0-9]*$ ]] && break
      sleep 5
    done
    if [[ "$events" =~ ^[1-9][0-9]*$ ]]; then
      pass "AgentCore Memory has $events events for the session: Box signed the agent's Memory calls with the execution role, for this runtime session"
    else
      fail "no Memory events for session $session" \
        "On platform V2 the CDK library allows the agent's Memory events only for the runtime session of its credentials. Look for AccessDeniedException in $RUNTIME_LOG_GROUP, and check that agentcore/cdk has @aws/agentcore-cdk $TESTED_CDK_VERSION (scripts/01_create.sh)."
    fi
  else
    skip "Memory check: the project has no deployed Memory"
  fi

  step "3-7. Isolation probes inside the deployed Box (self-test, no model call)"
  SELFTEST="$(run_file verify-cloud-selftest.json)"
  ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --payload '{"selftest": "all"}' 2>/dev/null >"$SELFTEST" || true
  selftest_ok
  check_isolation_probes

  local env token without
  env="$(probe environment)"
  token="$(jq -r '.secrets.GITHUB_TOKEN' <<<"$env")"
  without="$(probe github_without_token)"
  # On AgentCore Runtime the Runtime profile keeps the route's env:// secret beside its gateway backend,
  # so Box gives the agent its placeholder (strands_box_...) and removes it from the request; the gateway
  # adds the token. An AgentCore CLI that drops the secret leaves the variable unset. Neither is the token.
  case "$token" in
    "Box placeholder") pass "the agent holds no GitHub token in the deployed Box: GITHUB_TOKEN is Box's placeholder" ;;
    absent) pass "the agent holds no GitHub token in the deployed Box: GITHUB_TOKEN isn't set" ;;
    *) fail "GITHUB_TOKEN in the deployed Box is '$token'" ;;
  esac
  if [[ "$GITHUB_ENABLED" == true ]]; then
    if jq -e '.status == 200 and .core_limit == 5000 and .sent_token_variable == false' <<<"$without" >/dev/null; then
      pass "a request with no token reaches GitHub authenticated (5,000 per hour): the gateway added the token" "$without"
    else
      fail "GitHub didn't see the gateway's token" "$without" "$(github_token_hint "$without" cloud)"
    fi
  else
    skip "GitHub checks: no [egress.github] in the profile yet (scripts/03_add_github.sh, then 04_deploy.sh)"
    check_refused github_without_token "api.github.com isn't reachable before the profile grants it"
  fi
  local keys
  keys="$(jq -r '.environmentVariables // {} | keys | join(", ")' <<<"$RUNTIME_DESC")"
  if [[ ", $keys, " == *", AGENTCORE_GATEWAY_BOX_URL, "* ]] &&
    jq -e '.settings.AGENTCORE_GATEWAY_BOX_URL == "absent" and .settings.AWS_EXECUTION_ENV == "set"' <<<"$env" >/dev/null; then
    pass "the Runtime sets the Box gateway's URL for box run; the agent doesn't see it: Box gives it only [agent.env]" \
      "runtime environmentVariables (names): $keys; in the agent: AGENTCORE_GATEWAY_BOX_URL absent, AWS_EXECUTION_ENV set"
  else
    fail "the gateway's URL isn't where it should be" "runtime environmentVariables (names): $keys" "in the agent: $(jq -c .settings <<<"$env")"
  fi

  step "8. The agent really ran in Box"
  # The image's entry point is box run itself: without Box, there's no agent to answer. A session can run in a
  # microVM that AgentCore Runtime started hours earlier, at the deploy, so look back 24 hours (more than 8).
  local started failures
  started="$(ac logs runtime --name "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --since 24h \
    --query '?"running profile" ?"is relayed to the agent"' --limit 5 2>/dev/null || true)"
  failures="$(ac logs runtime --name "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --since 24h \
    --query '?"strands-box: error" ?"box: error"' --limit 5 2>/dev/null || true)"
  if grep -qE 'running profile|is relayed to the agent' <<<"$started"; then
    pass "the runtime logs show Box starting the agent" "$(grep -m1 -oE '(box: running profile|\[ingress\]).*' <<<"$started" | cut -c1-160)"
  else
    fail "no Box start line in the runtime logs"
  fi
  if grep -qE '(strands-box|box): error' <<<"$failures"; then
    fail "the runtime logs show a Box error" "$(head -n 3 <<<"$failures")"
  else
    pass "no Box error in the runtime logs"
  fi

  step "9. Box's decisions with README Step 5's queries, and the gateway's logs"
  check_queries "$started_ms"
  check_gateway_logs "$started_ms"

  step "10. What's deployed matches the profile"
  check_targets
  check_runtime_profile "the Runtime profile"
  check_build_log

  step "11. Only the runtime may call the gateway; the runtime takes signed calls only"
  local code body path=/bedrock/model/"$MODEL_ID"/converse
  [[ "$GITHUB_ENABLED" == true ]] && path=/egress-github/rate_limit
  check_unsigned "the gateway refuses an unsigned request" "$GATEWAY_URL$path"
  # Signed with your credentials, not the runtime's: the gateway's resource policy refuses it.
  if body="$(signed_gateway_get "$path")"; then
    code="$(tail -n1 <<<"$body")"
    if [[ "$code" == "403" ]]; then
      pass "the gateway refuses a request that you sign yourself: only the runtime's role may call it" \
        "$(head -n1 <<<"$body" | cut -c1-200)"
    else
      fail "a request signed with your credentials got $code from the gateway ($path)" "$(head -n1 <<<"$body" | cut -c1-200)"
    fi
  else
    skip "signed gateway request: 'aws configure export-credentials' gave no credentials"
  fi
  local encoded
  encoded="$(py -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$RUNTIME_ARN")"
  check_unsigned "the runtime refuses an unsigned invocation" -X POST -H 'Content-Type: application/json' -d '{"selftest":"environment"}' \
    "https://bedrock-agentcore.$AWS_REGION.amazonaws.com/runtimes/$encoded/invocations?qualifier=DEFAULT"

  step "12. The spans of this run in CloudWatch"
  # X-Ray delivers spans to the runtime's log group a minute or two after they end, stamped with the
  # minute they arrived in, so look for events that were ingested after this run started.
  local spans=""
  for _ in $(seq 1 30); do
    spans="$(aws logs filter-log-events --log-group-name "$RUNTIME_LOG_GROUP" --log-stream-names spans \
      --start-time "$((started_ms - 120000))" \
      --query "events[?ingestionTime >= \`$started_ms\`] | [0].ingestionTime" --output text 2>/dev/null |
      grep -m1 -E '^[0-9]+$' || true)" # the CLI applies --query to each page of results
    [[ "$spans" =~ ^[0-9]+$ ]] && break
    sleep 10
  done
  if [[ "$spans" =~ ^[0-9]+$ ]]; then
    pass "the agent's and Box's spans of this run reach the runtime's log group (stream spans)"
  else
    fail "no spans of this run in $RUNTIME_LOG_GROUP (stream spans): the execution role needs logs:PutResourcePolicy there"
  fi
}

# --- IAM -----------------------------------------------------------------------------------------
# simulate <role ARN> <action> <resource ARN> [context entry ...]: prints allowed, implicitDeny,
# explicitDeny or error (<why>), a tab, and the context keys that the role's policies read but the
# call didn't give (the simulator's MissingContextValues), comma-separated. Tries three times,
# because the simulator throttles quick series.
simulate() {
  local role="$1" action="$2" resource="$3" out err attempt
  shift 3
  local -a context=()
  [[ $# -eq 0 ]] || context=(--context-entries "$@")
  err="$(mktemp)"
  for attempt in 1 2 3; do
    if out="$(aws iam simulate-principal-policy --policy-source-arn "$role" --action-names "$action" \
      --resource-arns "$resource" ${context[@]+"${context[@]}"} \
      --query 'EvaluationResults[0].{decision: EvalDecision, missing: MissingContextValues}' --output json 2>"$err")"; then
      rm -f "$err"
      jq -r '"\(.decision // "error (no decision)")\t\((.missing // []) | join(","))"' <<<"$out"
      return
    fi
    sleep "$attempt"
  done
  printf 'error (%s)\t\n' "$(grep -m1 . "$err")"
  rm -f "$err"
}

# expect_decision <allowed|denied> <role label> <role ARN> <action> <resource ARN> <why> [context entry ...]
expect_decision() {
  local want="$1" label="$2" role="$3" action="$4" resource="$5" why="$6" got missing ok=false
  shift 6
  IFS=$'\t' read -r got missing <<<"$(simulate "$role" "$action" "$resource" "$@")"
  case "$want:$got" in
    allowed:allowed | denied:explicitDeny | denied:implicitDeny) ok=true ;;
  esac
  local -a evidence=("$why")
  [[ -z "$missing" ]] || evidence+=("missing context: $missing")
  if [[ "$ok" == true ]]; then
    pass "$label: $action is $got" "${evidence[@]}"
  else
    fail "$label: $action is $got, expected $want" "${evidence[@]}"
  fi
}

# context <key> <value> [string|boolean]: one context entry for the simulator.
context() { printf 'ContextKeyName=%s,ContextKeyValues=%s,ContextKeyType=%s' "$1" "$2" "${3:-string}"; }

# validate_role_policies <label> <role ARN>: IAM Access Analyzer's validate-policy on each inline and
# customer-managed policy of the role (iam checks 16 and 19). AWS-managed policies are listed only.
validate_role_policies() {
  local role="${2##*/}" name arn version found file errors="" summaries="" managed=""
  file="$(mktemp)"
  for name in $(aws iam list-role-policies --role-name "$role" --query 'PolicyNames[]' --output text 2>/dev/null); do
    aws iam get-role-policy --role-name "$role" --policy-name "$name" --query PolicyDocument --output json >"$file" || :
    if found="$(validate_policy_file "$file")"; then summaries="$summaries$name: $found"$'\n'; else errors="$errors$name: $found"$'\n'; fi
  done
  for arn in $(aws iam list-attached-role-policies --role-name "$role" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
    if [[ "$arn" == arn:aws*:iam::aws:policy/* ]]; then
      managed="$managed ${arn##*/}"
      continue
    fi
    version="$(aws iam get-policy --policy-arn "$arn" --query Policy.DefaultVersionId --output text || true)"
    aws iam get-policy-version --policy-arn "$arn" --version-id "$version" --query PolicyVersion.Document --output json >"$file" || :
    if found="$(validate_policy_file "$file")"; then summaries="$summaries${arn##*/}: $found"$'\n'; else errors="$errors${arn##*/}: $found"$'\n'; fi
  done
  rm -f "$file"
  if [[ -z "$errors" && -n "$summaries" ]]; then
    pass "$1: IAM Access Analyzer finds no error or security warning in its policies" "${summaries%$'\n'}"
  elif [[ -z "$errors" ]]; then
    fail "$1: no inline or customer-managed policy to validate (can you read the role's policies?)"
  else
    fail "$1: IAM Access Analyzer finds an error or a security warning, or couldn't validate a policy" "${errors%$'\n'}" "${summaries%$'\n'}"
  fi
  [[ -z "$managed" ]] || note "$1: AWS-managed policies, not validated:$managed"
}

verify_iam() {
  load_deployment
  iam_checks
}

iam_checks() {
  info "execution role $RUNTIME_ROLE"
  info "gateway role   $GATEWAY_ROLE"
  # A runtime session's credentials name the runtime and the session (aws:AgentCoreRuntimeSourceArn
  # and aws:AgentCoreRuntimeSourceSid), and each Memory event call names its session
  # (bedrock-agentcore:sessionId). On platform V2 the CDK library allows the role Memory events only
  # with the credentials of this runtime's sessions, and each session only its own events. Each
  # denied check below differs from the allowed one in one key.
  local sid other_sid other_runtime arn="arn:aws:bedrock-agentcore:$AWS_REGION:$CALLER_ACCOUNT"
  local logs="arn:aws:logs:$AWS_REGION:$CALLER_ACCOUNT:log-group"
  local -a own other
  sid="$(new_session_id)"
  other_sid="$(new_session_id)"
  other_runtime="$arn:runtime/another_agent-0123456789"
  own=("$(context aws:AgentCoreRuntimeSourceArn "$RUNTIME_ARN")" "$(context aws:AgentCoreRuntimeSourceSid "$sid")")
  other=("$(context aws:AgentCoreRuntimeSourceArn "$other_runtime")" "$(context aws:AgentCoreRuntimeSourceSid "$sid")")

  step "The execution role (its credentials are in the microVM, outside the Box)"
  expect_decision allowed "execution role" "$RUNTIME_ROLE" bedrock-agentcore:InvokeGateway "$GATEWAY_ARN" \
    "Box signs the agent's requests to its Box gateway with this role"
  if [[ -n "$MEMORY_ARN" ]]; then
    expect_decision allowed "execution role" "$RUNTIME_ROLE" bedrock-agentcore:CreateEvent "$MEMORY_ARN" \
      "Box signs the agent's Memory calls with this role, for the session of its credentials" \
      "${own[@]}" "$(context bedrock-agentcore:sessionId "$sid")"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:CreateEvent "$MEMORY_ARN" \
      "with credentials of another runtime's session" "${other[@]}" "$(context bedrock-agentcore:sessionId "$sid")"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:CreateEvent "$MEMORY_ARN" \
      "for another session of this runtime" "${own[@]}" "$(context bedrock-agentcore:sessionId "$other_sid")"
  fi
  local profile_arn="arn:aws:bedrock:$AWS_REGION:$CALLER_ACCOUNT:inference-profile/$MODEL_ID"
  expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock:InvokeModel "$profile_arn" \
    "the gateway's role makes the model calls, so the CDK library grants this role none"
  local provider provider_arn secret_arn
  provider="$(aws bedrock-agentcore-control get-api-key-credential-provider --name "$CREDENTIAL_PROVIDER" \
    --query '[credentialProviderArn, apiKeySecretArn.secretArn]' --output text 2>/dev/null || true)"
  if [[ -n "$provider" ]]; then
    read -r provider_arn secret_arn <<<"$provider"
    expect_decision denied "execution role" "$RUNTIME_ROLE" secretsmanager:GetSecretValue "$secret_arn" \
      "this secret holds the GitHub token, which only the gateway reads"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:GetResourceApiKey "$provider_arn" \
      "the gateway reads the API key, not the agent"
  else
    skip "credential checks: no $CREDENTIAL_PROVIDER yet"
  fi
  local other_group="$logs:/aws/bedrock-agentcore/runtimes/another_agent-0123456789-DEFAULT"
  expect_decision allowed "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$logs:$RUNTIME_LOG_GROUP:log-stream:otel-rt-logs" \
    "Box writes its decision records to the runtime's own log group"
  expect_decision denied "execution role" "$RUNTIME_ROLE" logs:FilterLogEvents "$other_group" \
    "reading other runtimes' logs (after Step 8)"
  expect_decision denied "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$other_group:log-stream:otel-rt-logs" \
    "writing records into other runtimes' log groups (after Step 8)"
  expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:GetWorkloadAccessToken \
    "$arn:workload-identity-directory/default/workload-identity/another_agent-0123456789" "workload access tokens for other agents' identities (after Step 8)"
  expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:GetConfigurationBundle \
    "$arn:configuration-bundle/another-bundle" "reading configuration bundles (after Step 8)"
  expect_decision denied "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$logs:$GATEWAY_LOG_GROUP:log-stream:any" \
    "writing into the gateway's application logs"
  expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:InvokeAgentRuntimeCommand "$RUNTIME_ARN" \
    "agentcore runtime exec, which runs commands in the microVM outside Box"
  expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:InvokeAgentRuntimeCommandShell "$RUNTIME_ARN" \
    "agentcore runtime shell, an interactive terminal in the microVM outside Box"
  validate_role_policies "execution role" "$RUNTIME_ROLE"

  step "The gateway role"
  expect_decision allowed "gateway role" "$GATEWAY_ROLE" bedrock:InvokeModel "$profile_arn" \
    "the runtime's modelId ($MODEL_ID)" \
    "$(context aws:ResourceAccount "$CALLER_ACCOUNT")" "$(context aws:PrincipalAccount "$CALLER_ACCOUNT")"
  expect_decision denied "gateway role" "$GATEWAY_ROLE" bedrock:InvokeModel \
    "arn:aws:bedrock:$AWS_REGION::foundation-model/anthropic.claude-haiku-5-5" "any other model" \
    "$(context aws:ResourceAccount "$CALLER_ACCOUNT")" "$(context aws:PrincipalAccount "$CALLER_ACCOUNT")"
  validate_role_policies "gateway role" "$GATEWAY_ROLE"

  if ! jq -e --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .additionalPolicies // [] | index("../../iam/runtime-deny.json")' \
    agentcore/agentcore.json >/dev/null; then
    warn "not hardened yet: run scripts/08_harden_iam.sh, then scripts/04_deploy.sh"
  fi
}

# --- Part 2: the Shell, the project folder and the outbox (05_verify.sh tools local|cloud) -------
# Runs Part 2's fixed probes, one suite at a time, and checks each against scripts/expectations.tsv.
# No probe calls the model. For each refusal, a deny record in the suite's slice of Box's records
# names the expected rule, and so does the caller's result (exit status, HTTP or MCP outcome),
# except for a refused connection, where only the record names it. Where a probe could change
# something, an effect check shows that it didn't.
#
# expectations.tsv, one row per check, tab-separated, with a header:
#   suite          the probe suite ({"probe": suite}); "script" rows are checks this script runs
#   id             the check's id, or id:step for one step of a probe that has several
#   where          dev, cloud or both
#   expect_exit    the exit status, as a set such as 126|127, or -
#   expect_outcome the outcome the probe reports, as a set, or -
#   rules          the rules that may decide it, as a set: rule IDs, <default-deny>, enforcement:*,
#                  or none for no decision. A refusal the caller sees must name one of them, and so
#                  must the record
#   record_verdict permit or deny: a record in the suite's slice must match, and the evidence shows
#                  the probe's own: the first match after the previous row's; none: no record may
#                  match; -: no record check
#   record_action  the record's action, as a set; "http:request POST" also checks the method;
#                  <server>::<tool> for an MCP tool call; * any
#   record_target_regex  a regular expression for the record's target (decisions.jq's column 4)
#   effect         key=value;...: those facts must hold; a word: the probe's own effect_ok must hold;
#                  -: none
#   status         tested:<places>, the places where the row has passed in the sample's tests (dev,
#                  runtime or both, as tested:dev,runtime), untested, or info (reported, never counted)
#   scenario       what the probe tries, in a few words; the check's title

# match <dev|cloud> <suite> <response.json> <decisions.tsv>: checks one suite's rows and prints one
# line per row: PASS, FAIL, SKIP or INFO, the title, then evidence, separated by \x1f.
match() {
  GITHUB_401_HINT="$(github_token_hint '{"status": 401}' "$1")" py - "$EXPECTATIONS" "$@" <<'PY'
import json, os, re, sys

tsv, mode, suite, response_path, slice_path = sys.argv[1:6]
PLACE = {"dev": "dev", "cloud": "runtime"}[mode]


def emit(result, title, evidence=()):
    print("\x1f".join(str(part).replace("\x1f", " ").replace("\r", " ").replace("\n", " / ") for part in [result, title, *evidence]))


def as_set(field):
    return [] if field == "-" else field.split("|")


def text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value)


def short(value, limit=240):
    value = value if isinstance(value, str) else text(value)
    return value if len(value) <= limit else value[:limit] + "..."


def label(check):
    return check.get("id", "?") + (f":{check['step']}" if check.get("step") else "")


def matches(decision, verdicts, actions, regex, rules):
    verdict, action, method, target, rule = decision
    return ((not verdicts or verdict in verdicts)
            and (actions == ["*"] or any(action == name and (not want or method == want)
                                         for name, _, want in (item.partition(" ") for item in actions)))
            and re.search(regex, target) is not None and (not rules or rule in rules))


lines = open(tsv, encoding="utf-8").read().splitlines()
rows = [dict(zip(lines[0].split("\t"), line.split("\t"))) for line in lines[1:] if line.strip()]
rows = [row for row in rows if row["suite"] == suite and row["where"] in (mode, "both")]
try:
    response = json.load(open(response_path, encoding="utf-8"))
except (OSError, ValueError) as error:
    response = {"error": f"the agent's response isn't JSON ({type(error).__name__}): {response_path}"}
if not isinstance(response, dict):
    response = {"error": f"unexpected response: {short(response)}"}
if response.get("error"):
    suites = ["the agent's suites: " + " ".join(response["probes"])] if response.get("probes") else []
    emit("FAIL", f"{suite}: the agent ran no probes", [short(response["error"])] + suites)
    sys.exit(0)
if response.get("skipped"):
    emit("SKIP", f"{suite}: the agent skipped the suite ({' '.join(row['id'] for row in rows)})", [response["skipped"]])
    sys.exit(0)
decisions = [parts for parts in (line.split("\t") for line in open(slice_path, encoding="utf-8").read().splitlines()) if len(parts) == 5]
checks = [check for check in response.get("checks") or [] if isinstance(check, dict)]

used = set()
# The suite's records and its rows are both in the order in which the probes ran, so a row's own
# record is the first match after the previous row's.
cursor = 0
for row in rows:
    base, _, step = row["id"].partition(":")
    found = [check for check in checks if check.get("id") == base and (not step or check.get("step") == step)]
    used.update(id(check) for check in found)
    title = f"{row['id']}: {row['scenario']}"
    summaries = [f"{label(c)}: exit={text(c.get('exit'))} outcome={text(c.get('outcome'))} refusals={short(c.get('refusals') or [], 160)}"
                 f" effect_ok={text(c.get('effect_ok'))} facts={short(c.get('facts') or {})}" for c in found]
    if row["status"] == "info":
        emit("INFO", title, summaries or [f"no check {row['id']} in the response"])
        continue
    if not found:
        returned = " ".join(sorted({label(check) for check in checks})) or "none"
        emit("FAIL", title, [f"the {suite} probes returned no check {row['id']} (they returned: {returned})"])
        continue
    skipped = [check for check in found if check.get("outcome") == "skipped"]
    if skipped:
        emit("SKIP", title, [str((skipped[0].get("facts") or {}).get("skipped") or "skipped by the agent")])
        continue
    # token: facts that failed only because GitHub refused the credential. GitHub reports its core
    # limit only to a request it accepts, and a 401 means it refused the token.
    problems, token, records = [], [], []
    rules = as_set(row["rules"])
    for check in found:
        name = label(check)
        for key, field in (("exit", "expect_exit"), ("outcome", "expect_outcome")):
            if row[field] != "-" and text(check.get(key)) not in as_set(row[field]):
                problems.append(f"{name}: {key} {text(check.get(key))}, expected {row[field]}")
        seen = [item[1] for item in check.get("refusals") or [] if isinstance(item, list) and len(item) == 2]
        if rules and rules != ["none"] and row["record_verdict"] != "permit":
            if seen and not set(seen) & set(rules):
                problems.append(f"{name}: refused by {', '.join(seen)}, expected {row['rules']}")
            if (not seen and row["record_verdict"] == "deny" and "none" not in rules and row["expect_outcome"] != "refused before connecting"
                    and not any(rule.startswith("enforcement:") for rule in rules)):
                problems.append(f"{name}: the caller saw no refusal naming a rule")
        if "=" in row["effect"]:
            for key, _, value in (pair.partition("=") for pair in row["effect"].split(";")):
                got = text((check.get("facts") or {}).get(key))
                if got != value:
                    failed = token if key == "core_limit" and check.get("status") == 401 else problems
                    failed.append(f"{name}: fact {key} is {got}, expected {value}")
        elif row["effect"] != "-" and check.get("effect_ok") is not True:
            problems.append(f"{name}: effect check {row['effect']} gave effect_ok={text(check.get('effect_ok'))}")
    actions, regex = as_set(row["record_action"]) or ["*"], row["record_target_regex"]
    if row["record_verdict"] == "none":
        hits = [decision for decision in decisions if matches(decision, [], actions, regex, [])]
        if hits:
            problems.append(f"{len(hits)} record(s) that should not exist: " + " | ".join("\t".join(hit) for hit in hits[:3]))
        else:
            records.append(f"no such record among the suite's {len(decisions)} decisions")
    elif row["record_verdict"] != "-":
        wanted = [rule for rule in rules if rule != "none"]
        hits = [n for n, decision in enumerate(decisions) if matches(decision, [row["record_verdict"]], actions, regex, wanted)]
        if hits:
            own = next((n for n in hits if n >= cursor), hits[0])
            where = "" if own >= cursor else ", before the previous row's"
            cursor = max(cursor, own + 1)
            records.append(f"record {own + 1} of {len(decisions)}{where}: " + "\t".join(decisions[own]))
            if len(wanted) > 1:
                records.append("rule seen: " + ", ".join(sorted({decisions[n][4] for n in hits})))
        else:
            near = " | ".join("\t".join(item) for item in decisions if re.search(regex, item[3]))
            problems.append(f"no {row['record_verdict']} record for {regex} among the suite's {len(decisions)} decisions"
                            + (f"; records for that target: {short(near, 400)}" if near else ""))
    if problems or token:
        report = token + ([os.environ.get("GITHUB_401_HINT", "GitHub answered 401: it refused the token.")] if token else []) + problems
        status = row["status"]
        if problems and not (status.startswith("tested:") and PLACE in status[len("tested:"):].split(",")):
            report.append(f"(this check hasn't passed on {PLACE} in the sample's tests yet: if what Box did is right,"
                          f" update the row in {os.path.basename(tsv)})")
        expected = (f"expected: exit {row['expect_exit']}, outcome {row['expect_outcome']}, record {row['record_verdict']}"
                    f" {row['record_action']} {regex} [{row['rules']}], effect {row['effect']}")
        emit("FAIL", title, report + [expected] + records + summaries[:4])
    else:
        emit("PASS", title, records + summaries[:2] + ([f"... and {len(summaries) - 2} more steps"] if len(summaries) > 2 else []))

extra = sorted({label(check) for check in checks if id(check) not in used})
if extra:
    emit("INFO", f"{suite}: checks with no row in expectations.tsv: {' '.join(extra)}")
PY
}

# Prints the lines of match (and of the practices' VPC checks) with pass, fail, skip and note, so
# the summary counts them.
report_matches() {
  local -a parts
  while IFS=$'\x1f' read -r -a parts; do
    ((${#parts[@]} >= 2)) || continue
    case "${parts[0]}" in
      PASS) pass "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
      FAIL) fail "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
      SKIP) skip "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
      INFO) note "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
    esac
  done
}

# The suites to run in <mode>, in the order of expectations.tsv.
tsv_suites() {
  awk -F'\t' -v mode="$1" 'NR > 1 && $1 != "script" && ($3 == mode || $3 == "both") && !seen[$1]++ {print $1}' "$EXPECTATIONS"
}

# Every rule that the rows for <mode> name is defined in policy/*.dw, or is one that Box writes
# itself (route_*, mcp_*, project_*, enforcement:*, <default-deny>).
check_expected_rules() {
  local expected defined missing
  expected="$(awk -F'\t' -v mode="$1" 'NR > 1 && ($3 == mode || $3 == "both") {print $6}' "$EXPECTATIONS" |
    tr '|' '\n' | grep -vE '^(-|none|<default-deny>|route_.*|mcp_.*|project_.*|enforcement:.*)$' | sort -u || true)"
  defined="$(sed -n 's/^@id("\([a-z0-9_]*\)").*/\1/p' "$SAMPLE_DIR"/policy/*.dw | sort -u)"
  missing="$(comm -23 <(printf '%s\n' "$expected" | grep .) <(printf '%s\n' "$defined" | grep .) || true)"
  if [[ -z "$missing" ]]; then
    pass "every rule that the $1 rows of expectations.tsv name is in policy/*.dw or is Box's own ($(grep -c . <<<"$expected") of the sample's)"
  else
    fail "expectations.tsv names rules that no policy/*.dw defines: $(tr '\n' ' ' <<<"$missing")"
  fi
}

# S1 and S5, before the probes: the profile you own, as box reads it.
tools_static_local() {
  step "Part 2 in the project (static)"
  tools_enabled || die "Part 2 isn't in the project: run scripts/06_add_tools.sh, then 02_dev.sh restart"
  local shown ids id absent="" key wrong=""
  local -a want=("SAMPLE_PROBES=1" "AWS_GENAI_INSTRUMENTATION=disabled" "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false")
  # pragma: allowlist nextline secret (settings, not secrets)
  want+=("OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_unredacted_attributes=")
  shown="$(cd app/agent && box profile show "../../$BOX_PROFILE" --format json --full 2>"$(run_file tools-profile-show.err)" || true)"
  ids="$(tools_rule_ids)"
  for id in $ids; do
    [[ "$(jq -r '.policy // empty' <<<"$shown" | grep -c "@id(\"$id\")" || true)" == 1 ]] || absent="$absent $id"
  done
  if [[ -z "$shown" ]]; then
    fail "S1: box profile show refused the profile" "$(head -n 3 "$(run_file tools-profile-show.err)")"
  elif [[ -z "$absent" ]] && jq -e '.box_toml.mcp.outbox and .box_toml.limits.shell.timeout == 120' <<<"$shown" >/dev/null; then
    pass "S1: box profile show loads each of the $(wc -w <<<"$ids" | tr -d ' ') rules of policy.dw once, declares [mcp.outbox], and has [limits] shell.timeout = 120"
  else
    fail "S1: box's policy lacks, or repeats:${absent:- none}; or [mcp.outbox] or shell.timeout = 120 is missing" \
      "limits: $(jq -c '.box_toml.limits' <<<"$shown")"
  fi
  for key in "${want[@]}"; do
    [[ "$(toml_json "$BOX_PROFILE" agent env "${key%%=*}")" == "\"${key#*=}\"" ]] || wrong="$wrong ${key%%=*}"
  done
  if [[ -z "$wrong" ]]; then
    pass "S5: [agent.env] of the profile you own sets ${want[*]}"
  else
    fail "S5: [agent.env] of the profile you own doesn't set:$wrong (run 01_create.sh and 06_add_tools.sh again)"
  fi
  check_expected_rules dev
}

# run_local_suite <suite> <session> <folder>: one suite of probes in the running dev Box, then its
# checks.
run_local_suite() {
  local n
  step "Probes: $1 (no model call)"
  n="$("$SAMPLE_DIR/scripts/02_dev.sh" records-count)"
  "$SAMPLE_DIR/scripts/02_dev.sh" probe "$1" "$2" >"$3/$1.json" || true
  "$SAMPLE_DIR/scripts/02_dev.sh" records-since "$n" >"$3/$1.decisions.tsv" ||
    warn "couldn't read Box's records for $1, so its record checks fail"
  report_matches < <(match dev "$1" "$3/$1.json" "$3/$1.decisions.tsv")
}

verify_tools_local() {
  local keep=false suite session out seen
  local -a only=()
  while (($# > 0)); do
    case "$1" in
      --keep) keep=true ;;
      --suite)
        [[ $# -ge 2 ]] || die "usage: 05_verify.sh tools local [--keep] [--suite <suite>...]"
        only+=("$2")
        shift
        ;;
      *) die "usage: 05_verify.sh tools local [--keep] [--suite <suite>...]" ;;
    esac
    shift
  done
  tools_static_local
  out="$(run_file tools-local)"
  mkdir -p "$out"
  session="$(new_session_id)"
  if ((${#only[@]} > 0)); then
    # The reader's loop: the named suites in the running Box, which keeps its history.
    [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:$DEV_PORT/ping" || true)" == 200 ]] ||
      die "the dev agent doesn't answer: run scripts/02_dev.sh up"
    # Captured first: in a pipeline, grep -q can stop before its writer has finished, and pipefail
    # reads that as no match. HISTORY_DENY (common.sh): a history rule has refused a call in this Box.
    seen="$("$SAMPLE_DIR/scripts/02_dev.sh" records-since 0 2>/dev/null || true)"
    if grep -qE "$HISTORY_DENY" <<<"$seen"; then
      warn "this dev Box has already read the customer data (a history rule refused a call in it), so the history rules refuse email and GitHub in it: 02_dev.sh restart starts a new Box"
    fi
    for suite in "${only[@]}"; do
      tsv_suites dev | grep -qxF "$suite" || die "no suite '$suite' in expectations.tsv: use one of $(tsv_suites dev | tr '\n' ' ')"
      run_local_suite "$suite" "$session" "$out"
    done
    info "responses and decisions: $out"
    return
  fi
  step "A new Box for the probes"
  "$SAMPLE_DIR/scripts/02_dev.sh" restart
  for suite in $(tsv_suites dev); do
    case "$suite" in
      same_box) run_local_suite same_box "$(new_session_id)" "$out" ;; # another session, the same Box
      new_box)
        if [[ "$keep" == true ]]; then
          skip "new_box: --keep keeps the Box that read the customer data, so there's no new Box to try"
        else
          step "A new Box: the history suite closed the outbox and GitHub in the old one"
          "$SAMPLE_DIR/scripts/02_dev.sh" restart
          run_local_suite new_box "$(new_session_id)" "$out"
        fi
        ;;
      *) run_local_suite "$suite" "$session" "$out" ;;
    esac
  done
  info "responses and decisions: $out"
  [[ "$keep" != true ]] || info "--keep: dev keeps the Box that read the customer data; 02_dev.sh restart starts a new one"
}

verify_tools_cloud() {
  load_deployment
  tools_enabled || die "Part 2 isn't in the project: run scripts/06_add_tools.sh, then 04_deploy.sh"
  step "Part 2 in what build generated for AgentCore Runtime (static)"
  check_runtime_profile "R0: the Runtime profile"
  check_expected_rules cloud
  local out suite session window start end rc first="" last=0 events session_a session_b session_c
  out="$(run_file tools-cloud)"
  mkdir -p "$out"
  : >"$out/windows.tsv"
  session_a="$(new_session_id)" session_b="$(new_session_id)" session_c="$(new_session_id)"
  info "runtime $RUNTIME_ARN; sessions: suites ${session_a:0:8}..., history ${session_b:0:8}..., new_box ${session_c:0:8}..."
  for suite in $(tsv_suites cloud); do
    case "$suite" in
      history) session="$session_b" ;;
      new_box) session="$session_c" ;; # a new session gets a new microVM and a new Box
      *) session="$session_a" ;;
    esac
    step "Probes: $suite (no model call; session ${session:0:8}...)"
    window="$(invoke_runtime "$session" "$(jq -cn --arg p "$suite" '{probe: $p}')" "$out/$suite.json")"
    read -r start end rc <<<"$window"
    printf '%s\t%s\t%s\t%s\t%s\n' "$suite" "$session" "$start" "$end" "$rc" >>"$out/windows.tsv"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc for $suite: $(head -c 300 "$out/$suite.json.invoke.err")"
    first="${first:-$start}"
    last="$end"
  done
  step "Box's records of these calls ($BOX_GROUP, stream $BOX_STREAM)"
  events="$out/records.json"
  cloud_records "$BOX_GROUP" "$BOX_STREAM" "$((first - 60000))" "$((last + 60000))" "$events"
  info "$(jq '.events | length' "$events") records"
  # Each suite's records run to the next suite's start, and the last suite's to 5 s past its end: the
  # records carry AWS's time and the windows this machine's, and a suite's last records land within
  # milliseconds of its call's end.
  local -a names=() starts=() ends=()
  local j to
  while IFS=$'\t' read -r suite session start end rc; do
    names+=("$suite") starts+=("$start") ends+=("$end")
  done <"$out/windows.tsv"
  for ((j = 0; j < ${#names[@]}; j++)); do
    if ((j + 1 < ${#names[@]})); then to=$((starts[j + 1] - 1)); else to=$((ends[j] + 5000)); fi
    jq -r --argjson from "${starts[$j]}" --argjson to "$to" -f "$SAMPLE_DIR/scripts/cw_decisions.jq" "$events" >"$out/${names[$j]}.decisions.tsv"
    step "Checks: ${names[$j]}"
    report_matches < <(match cloud "${names[$j]}" "$out/${names[$j]}.json" "$out/${names[$j]}.decisions.tsv")
  done
  info "responses, windows and decisions: $out"
}

# --- Step 10: the best practices (05_verify.sh practices) ----------------------------------------
# vpc_checks <folder>: P2.2, P2.5, P5.1, P5.2 and P6.4 from the read-only descriptions that
# vpc_inputs saves in the folder, one JSON file each, and context.json. Prints match's line format.
vpc_checks() {
  py - "$1" <<'PY'
import json, os, sys

folder = sys.argv[1]


def read(name, default=None):
    # A description that couldn't be read (a missing or empty file) counts as empty.
    try:
        return json.load(open(os.path.join(folder, name + ".json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {} if default is None else default


context = read("context")
vpc, account, region, role, gateway = (context.get(key, "") for key in ("vpc", "account", "region", "role", "gateway"))


def emit(ok, title, evidence=()):
    print("\x1f".join(["PASS" if ok else "FAIL", title] + [str(line).replace("\x1f", " ") for line in evidence]))


# P2.2: no route out of the VPC.
routes = [(table.get("RouteTableId"), route) for table in read("route_tables").get("RouteTables", []) for route in table.get("Routes", [])]
found = [f"{table}: {route.get('DestinationCidrBlock') or route.get('DestinationIpv6CidrBlock')}" for table, route in routes
         if route.get("DestinationCidrBlock") == "0.0.0.0/0" or route.get("DestinationIpv6CidrBlock") == "::/0"]
found += [g.get("InternetGatewayId") for g in read("internet_gateways").get("InternetGateways", [])]
found += [n.get("NatGatewayId") for n in read("nat_gateways").get("NatGateways", []) if n.get("State") not in ("deleted", "deleting")]
found += [g.get("EgressOnlyInternetGatewayId") for g in read("egress_only").get("EgressOnlyInternetGateways", [])
          if any(a.get("VpcId") == vpc for a in g.get("Attachments", []))]
emit(not found, f"P2.2: {vpc} has no route to the internet: no 0.0.0.0/0 or ::/0 route, and no internet, NAT or egress-only gateway",
     [f"{len(routes)} routes in {len({table for table, _ in routes})} route tables"] + ([f"found: {', '.join(map(str, found))}"] if found else []))

# P2.5: each endpoint's policy, as a set of statements, against the CDK library's (secure-vpc.ts).
ANY = {"AWS": "*"}
same = {"Principal": ANY, "Action": "*", "Resource": "*",
        "Condition": {"StringEquals": {"aws:PrincipalAccount": account}, "StringEqualsIfExists": {"aws:ResourceAccount": account}}}
ecr = [{"Principal": ANY, "Action": "ecr:GetAuthorizationToken", "Resource": "*"}, same]
s3 = [{"Principal": ANY, "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::prod-{region}-starport-layer-bucket/*"},
      {"Principal": ANY, "Action": "s3:GetObject", "Resource": [f"arn:aws:s3:::acr-code-*-{region}-an", f"arn:aws:s3:::acr-code-*-{region}-an/*"],
       "Condition": {"StringEquals": {"aws:PrincipalServiceName": "bedrock-agentcore.amazonaws.com"}}}, same]
EXPECTED = {
    "logs": [same], "xray": [same], "monitoring": [same], "ecr.api": ecr, "ecr.dkr": ecr, "s3": s3,
    "bedrock-agentcore.gateway": [{"Principal": {"AWS": role}, "Action": "bedrock-agentcore:InvokeGateway", "Resource": gateway}],
    "bedrock-agentcore": [{"Principal": {"AWS": role}, "Action": "bedrock-agentcore:*", "Resource": "*",
                           "Condition": {"StringEqualsIfExists": {"aws:ResourceAccount": account}}}],
    "secretsmanager": [{"Principal": {"AWS": role}, "Action": "secretsmanager:GetSecretValue", "Resource": f"arn:aws:secretsmanager:{region}:{account}:secret:*"}],
}


def values(value):
    return sorted(value if isinstance(value, list) else [value])


def norm(statement):
    principal = ANY if statement.get("Principal", "*") == "*" else statement["Principal"]
    principal = sorted((key, values(value)) for key, value in principal.items()) if isinstance(principal, dict) else principal
    condition = sorted((op, sorted((key, values(v)) for key, v in body.items())) for op, body in (statement.get("Condition") or {}).items())
    return json.dumps([statement.get("Effect", "Allow"), principal, condition]
                      + [values(statement.get(key, [])) for key in ("Action", "NotAction", "Resource", "NotResource")])


problems, seen = [], []
for endpoint in read("endpoints").get("VpcEndpoints", []):
    service = endpoint.get("ServiceName", "").split(f".{region}.", 1)[-1]
    seen.append(service)
    try:
        statements = json.loads(endpoint.get("PolicyDocument") or "{}").get("Statement", [])
    except ValueError:
        statements = []
    actual = {norm(statement) for statement in (statements if isinstance(statements, list) else [statements])}
    if norm({"Principal": "*", "Action": "*", "Resource": "*"}) in actual:
        problems.append(f"{service}: the default full-access policy")
    elif service not in EXPECTED:
        problems.append(f"{service}: an endpoint the CDK library doesn't add")
    elif actual != {norm(statement) for statement in EXPECTED[service]}:
        expected = {norm(statement) for statement in EXPECTED[service]}
        problems.append(f"{service}: {len(expected - actual)} statements missing, {len(actual - expected)} other or wider")
emit(bool(seen) and not problems, "P2.5: each VPC endpoint's policy is the CDK library's: this account's resources, or the runtime's role",
     [f"{len(seen)} endpoints: {', '.join(sorted(seen))}"] + problems)

# P5.1: the DNS Firewall allowlist, then BLOCK * with NXDOMAIN.
associations = [a for a in read("firewall_associations").get("FirewallRuleGroupAssociations", []) if a.get("VpcId") == vpc]
rules = sorted(read("firewall_rules").get("FirewallRules", []), key=lambda rule: rule.get("Priority", 0)) + [{}, {}]
domains = read("domains")
allowed = [name.rstrip(".") for name in domains.get(rules[0].get("FirewallDomainListId", ""), [])]
aws_names = [name for name in allowed if name.endswith((".amazonaws.com", ".api.aws", ".on.aws"))]
blocked = [name.rstrip(".") for name in domains.get(rules[1].get("FirewallDomainListId", ""), [])]
ok = (len(associations) == 1 and len(rules) == 4 and (rules[0].get("Action"), rules[0].get("Priority")) == ("ALLOW", 100)
      and (rules[1].get("Action"), rules[1].get("BlockResponse"), rules[1].get("Priority")) == ("BLOCK", "NXDOMAIN", 200)
      and blocked == ["*"] and allowed and aws_names == allowed)
emit(ok, "P5.1: the VPC's DNS Firewall answers AWS names only: an allowlist, then BLOCK * with NXDOMAIN",
     [f"{len(associations)} rule group association(s); rules: "
      + ", ".join(f"{r.get('Priority')} {r.get('Action')} {r.get('BlockResponse', '')}".strip() for r in rules if r),
      f"allowlist: {len(allowed)} names, {len(aws_names)} of them AWS names"])

# P5.2: DNS query logging, to the stack's DNS query log group.
active = [a for a in read("query_log_associations").get("ResolverQueryLogConfigAssociations", [])
          if a.get("ResourceId") == vpc and a.get("Status") == "ACTIVE"]
targets = [c.get("ResolverQueryLogConfig", {}).get("DestinationArn", "") for c in read("query_log_configs", [])]
group = context.get("dns_log_group") or "?"
emit(bool(active) and any(f":log-group:{group}" in arn for arn in targets),
     "P5.2: the VPC's DNS queries are logged, to the stack's DNS query log group", [f"{len(active)} active association(s); group {group}"])

# P6.4: VPC flow logs of all traffic, to the stack's flow log group.
group = context.get("flow_log_group") or "?"
flows = [f for f in read("flow_logs").get("FlowLogs", []) if f.get("ResourceId") == vpc]
emit(any(f.get("TrafficType") == "ALL" and f.get("FlowLogStatus", "ACTIVE") == "ACTIVE"
         and (f.get("LogGroupName") == group or f":log-group:{group}" in (f.get("LogDestination") or "")) for f in flows),
     "P6.4: VPC flow logs record all of the VPC's traffic, to the stack's flow log group",
     [f"{len(flows)} flow log(s): " + ", ".join(f"{f.get('TrafficType')} to {f.get('LogGroupName') or f.get('LogDestination')}" for f in flows)])
PY
}

# vpc_inputs <vpc> <folder>: saves the read-only descriptions that vpc_checks reads, one per file.
vpc_inputs() {
  local vpc="$1" dir="$2" group list id
  aws ec2 describe-route-tables --filters "Name=vpc-id,Values=$vpc" --output json >"$dir/route_tables.json"
  aws ec2 describe-internet-gateways --filters "Name=attachment.vpc-id,Values=$vpc" --output json >"$dir/internet_gateways.json"
  aws ec2 describe-nat-gateways --filter "Name=vpc-id,Values=$vpc" --output json >"$dir/nat_gateways.json"
  aws ec2 describe-egress-only-internet-gateways --output json >"$dir/egress_only.json"
  aws ec2 describe-vpc-endpoints --filters "Name=vpc-id,Values=$vpc" --output json >"$dir/endpoints.json"
  aws ec2 describe-flow-logs --filter "Name=resource-id,Values=$vpc" --output json >"$dir/flow_logs.json"
  aws route53resolver list-firewall-rule-group-associations --vpc-id "$vpc" --output json >"$dir/firewall_associations.json"
  group="$(jq -r '.FirewallRuleGroupAssociations[0].FirewallRuleGroupId // empty' "$dir/firewall_associations.json")"
  rm -f "$dir/firewall_rules.json" "$dir/domains.json"
  if [[ -n "$group" ]]; then
    aws route53resolver list-firewall-rules --firewall-rule-group-id "$group" --output json >"$dir/firewall_rules.json"
    for list in $(jq -r '.FirewallRules[]?.FirewallDomainListId' "$dir/firewall_rules.json" | sort -u); do
      aws route53resolver list-firewall-domains --firewall-domain-list-id "$list" --output json | jq --arg id "$list" '{($id): .Domains}'
    done | jq -s 'add // {}' >"$dir/domains.json"
  fi
  aws route53resolver list-resolver-query-log-config-associations --filters "Name=ResourceId,Values=$vpc" --output json \
    >"$dir/query_log_associations.json"
  for id in $(jq -r '.ResolverQueryLogConfigAssociations[]?.ResolverQueryLogConfigId' "$dir/query_log_associations.json" | sort -u); do
    aws route53resolver get-resolver-query-log-config --resolver-query-log-config-id "$id" --output json
  done | jq -s . >"$dir/query_log_configs.json"
  # The stack's two log groups, by the logical IDs that the CDK library gives them.
  aws cloudformation list-stack-resources --stack-name "$STACK_NAME" --output json |
    jq --arg vpc "$vpc" --arg account "$CALLER_ACCOUNT" --arg region "$AWS_REGION" --arg role "$RUNTIME_ROLE" --arg gateway "$GATEWAY_ARN" '
      def group($id): [.StackResourceSummaries[]? | select(.ResourceType == "AWS::Logs::LogGroup" and (.LogicalResourceId | test($id)))
        | .PhysicalResourceId] | first // "";
      {vpc: $vpc, account: $account, region: $region, role: $role, gateway: $gateway,
       dns_log_group: group("DnsQueryLogs"), flow_log_group: group("FlowLogs")}' >"$dir/context.json"
}

# P3.1: each permit in the policy that box loads from your profile, with its action and condition.
policy_permits() {
  (cd app/agent && box profile show "../../$BOX_PROFILE" --format json --full 2>/dev/null) | jq -r '.policy // empty' | py -c '
import re, sys
text = re.sub(r"(?m)^\s*//.*$", "", sys.stdin.read())
for rule, body in re.findall(r"@id\(\"([^\"]+)\"\)\s*(?:@description\(\"(?:[^\"\\\\]|\\\\.)*\"\)\s*)?permit\s*(\([^;]*?);", text, re.S):
    body = " ".join(body.split())
    action = (re.search(r"action\s*(?:==|in)\s*(\[[^\]]*\]|[\w:]+::\"[^\"]+\")", body) or [None, "every action"])[1].replace(chr(34), "")
    condition = body.split(")", 1)[1].strip() if ")" in body else ""
    mark = " (no condition)" if not condition else " (only a bare like *)" if re.fullmatch(r"when \{ ?context\.input\.\w+ like \"\*\" ?\}", condition) else ""
    print(f"{rule}: {action}{mark}: {condition[:100]}")'
}

verify_practices() {
  load_deployment
  local mode vpc subnets dir before_pass before_fail policy sids window start end rc out session probes_on=false
  mode="$(jq -r '.networkConfiguration.networkMode // "?"' <<<"$RUNTIME_DESC")"
  subnets="$(jq -r '.networkConfiguration.networkModeConfig.subnets // [] | join(" ")' <<<"$RUNTIME_DESC")"
  vpc=""
  # shellcheck disable=SC2086 # one subnet ID per word
  [[ -z "$subnets" ]] || vpc="$(aws ec2 describe-subnets --subnet-ids $subnets --query 'Subnets[0].VpcId' --output text || true)"
  dir="$(run_file practices)"
  mkdir -p "$dir"
  info "runtime $RUNTIME_ARN, network mode $mode${vpc:+, VPC $vpc}"
  [[ "$(toml_json "$RUNTIME_PROFILE" agent env SAMPLE_PROBES 2>/dev/null)" == '"1"' ]] && probes_on=true
  session="$(new_session_id)" # the one probe session, for P4.2 and P6

  step "P1. Keep the execution role least-privilege (the iam checks)"
  before_pass="$PASSED" before_fail="$FAILED"
  iam_checks
  note "P1: iam, $((PASSED - before_pass)) passed, $((FAILED - before_fail)) failed; checks 6-7 show the role can't read the GitHub credential"

  step "P2. Make the role's credentials work only inside your VPC"
  policy="$(aws bedrock-agentcore-control get-resource-policy --resource-arn "$GATEWAY_ARN" --query policy --output text 2>/dev/null || echo '{}')"
  sids="$(jq -r '[.Statement[]?.Sid // empty] | sort | join(", ")' <<<"$policy" 2>/dev/null || true)"
  if [[ "$mode" == VPC ]]; then
    pass "P2.1: the runtime runs in a VPC, $vpc"
    # A description that a call couldn't read leaves its file empty, and its check fails.
    vpc_inputs "$vpc" "$dir" 2>"$dir/errors.txt" || true
    [[ ! -s "$dir/errors.txt" ]] || warn "some descriptions couldn't be read (permissions?): $dir/errors.txt"
    report_matches < <(vpc_checks "$dir" | grep -E '^(PASS|FAIL).P2\.2')
  else
    note "P2.1: network mode $mode: no VPC" "with CONTAINMENT=private-vpc, the runtime runs in a VPC with no internet route"
    note "P2.2, P2.5: no VPC, so no route table or VPC endpoint to check"
  fi
  local three='["AllowPairedRuntime", "DenyOtherPrincipals", "DenyOutsidePairedRuntimeSessions"]'
  if jq -e --argjson want "$three" '[.Statement[]?.Sid] as $have | $want | all(. as $s | $have | index($s))' <<<"$policy" >/dev/null 2>&1; then
    pass "P2.3: the gateway's resource policy allows only the paired runtime's sessions" "statements: $sids"
  else
    fail "P2.3: the gateway's resource policy lacks a statement" "statements: ${sids:-none}"
  fi
  if jq -e --arg vpc "$vpc" '.Statement[]? | select(.Sid == "DenyOutsideVpc" and .Effect == "Deny"
    and (.Condition.StringNotEquals["aws:SourceVpc"] // "") == $vpc)' <<<"$policy" >/dev/null 2>&1 && [[ -n "$vpc" ]]; then
    pass "P2.3: the gateway accepts calls only from $vpc (DenyOutsideVpc)"
  elif [[ "$mode" == VPC ]]; then
    fail "P2.3: the gateway's resource policy has no DenyOutsideVpc for $vpc"
  else
    note "P2.3: no DenyOutsideVpc: the gateway accepts the runtime's role from any network"
  fi
  local other outside inside
  other="$(context aws:ViaAWSService false boolean)"
  IFS=$'\t' read -r outside _ <<<"$(simulate "$RUNTIME_ROLE" bedrock-agentcore:InvokeGateway "$GATEWAY_ARN" "$(context aws:SourceVpc vpc-00000000000000000)" "$other")"
  if [[ "$mode" == VPC ]]; then
    IFS=$'\t' read -r inside _ <<<"$(simulate "$RUNTIME_ROLE" bedrock-agentcore:InvokeGateway "$GATEWAY_ARN" "$(context aws:SourceVpc "$vpc")" "$other")"
    if [[ "$outside" == explicitDeny && "$inside" == allowed ]]; then
      pass "P2.4: the execution role may call the gateway only from $vpc" "from another VPC: $outside; from $vpc: $inside"
    else
      fail "P2.4: the execution role's calls aren't held to $vpc" "from another VPC: $outside; from $vpc: ${inside:-?}"
    fi
  else
    note "P2.4: from another VPC, InvokeGateway is $outside: the role's credentials work from any network until they expire"
  fi
  [[ "$mode" != VPC ]] || report_matches < <(vpc_checks "$dir" | grep -E '^(PASS|FAIL).P2\.5')

  step "P3. Write tight Dogwood policies"
  note "P3.1: each permit beyond the default deny, in the policy that box loads from your profile (mcp_outbox_spawn appears only in the image)" \
    "$(policy_permits | head -n 40)"
  if compgen -G "$(run_file 'tools-')*/*.decisions.tsv" >/dev/null; then
    note "P3.2: Box's refusals in the saved runs of 05_verify.sh tools, by the kind of rule" \
      "$(cat "$(run_file 'tools-')"*/*.decisions.tsv | awk -F'\t' '$1 == "deny" {print ($5 == "<default-deny>" ? "by the default deny" : "by a forbid rule")}' |
        sort | uniq -c | awk '{n = $1; $1 = ""; printf "%s%s%s", sep, n, $0; sep = ", "} END {if (!NR) printf "no refusals"}')"
  else
    skip "P3.2: no saved tools run (05_verify.sh tools local or tools cloud)"
  fi

  step "P4. Know what still holds if the agent escapes"
  check_build_log
  check_targets
  # The agent's own environment (the self-test, when the probes are on) and the runtime's variables.
  local env_scan agent_token="not checked (SAMPLE_PROBES is off)"
  env_scan="$(with_token_fd gateway_log_counts <(jq '.environmentVariables // {}' <<<"$RUNTIME_DESC"))"
  if [[ "$probes_on" == true ]]; then
    SELFTEST="$dir/selftest.json"
    read -r _ _ rc <<<"$(invoke_runtime "$session" '{"selftest": "environment"}' "$SELFTEST")"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc: $(head -c 300 "$SELFTEST.invoke.err")"
    agent_token="$(jq -r '.selftest.environment.secrets.GITHUB_TOKEN // .error // "?"' "$SELFTEST" 2>/dev/null || echo '?')"
  fi
  local scan
  scan="runtime variables: $(jq -r '"\(.items) values, \(.token // "no token here to compare") holding the token; named like a credential: \(.named | join(", ") | if . == "" then "none" else . end)"' <<<"$env_scan")"
  # The agent's GITHUB_TOKEN on AgentCore Runtime: Box's placeholder (see cloud), or unset; never the token.
  if [[ "$agent_token" == absent || "$agent_token" == "Box placeholder" || "$probes_on" != true ]] &&
    jq -e '.named == [] and (.token == 0 or .token == null)' <<<"$env_scan" >/dev/null; then
    pass "P4.2: no tool credential in the runtime" "the agent's GITHUB_TOKEN: $agent_token; $scan"
  else
    fail "P4.2: a tool credential may be in the runtime" "the agent's GITHUB_TOKEN: $agent_token; $scan"
  fi

  step "P5. Close DNS as a way out"
  if [[ "$mode" == VPC ]]; then
    report_matches < <(vpc_checks "$dir" | grep -E '^(PASS|FAIL).P5\.')
  else
    note "P5.1, P5.2: no VPC, so DNS isn't limited: the runtime resolves any public name"
  fi

  step "P6. Monitor, and plan your response"
  if [[ "$probes_on" != true ]]; then
    skip "P6.1, P6.2: the Runtime profile doesn't set SAMPLE_PROBES = \"1\", so there's no probe session to look for"
  else
    out="$dir/probe.json"
    if [[ "$TOOLS_ENABLED" == true ]]; then
      window="$(invoke_runtime "$session" '{"probe": "requests"}' "$out")"
    else
      window="$(invoke_runtime "$session" '{"selftest": "all"}' "$out")"
    fi
    read -r start end rc <<<"$window"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc: $(head -c 300 "$out.invoke.err")"
    info "P6.1: the probe session (${session:0:8}...), then the verdict query and the deny query on its window"
    check_queries "$start"
    if [[ "$TOOLS_ENABLED" == true ]]; then check_gateway_logs "$start" /markdown; else check_gateway_logs "$start"; fi
  fi
  local detector status
  detector="$(aws guardduty list-detectors --query 'DetectorIds[0]' --output text 2>/dev/null || true)"
  if [[ -z "$detector" || "$detector" == None ]]; then
    note "P6.3: no GuardDuty detector in $AWS_REGION, so GuardDuty AI Protection is off"
  else
    status="$(aws guardduty get-detector --detector-id "$detector" --query "Features[?Name=='AI_PROTECTION'].Status | [0]" --output text 2>/dev/null || echo '?')"
    note "P6.3: GuardDuty AI Protection is $status in $AWS_REGION" "in its findings, look for the gateway's role, ${GATEWAY_ROLE##*/}: it makes the model calls"
  fi
  if [[ "$mode" == VPC ]]; then
    report_matches < <(vpc_checks "$dir" | grep -E '^(PASS|FAIL).P6\.')
  else
    note "P6.4: no VPC, so no VPC flow logs"
  fi
  note "If something looks wrong, cut access first: docs/how-box-decides.md, \"Cut access first\""
  info "descriptions read for these checks: $dir"
}

case "${1:-}" in
  local) verify_local ;;
  cloud) verify_cloud ;;
  iam) verify_iam ;;
  tools)
    case "${2:-}" in
      local) verify_tools_local "${@:3}" ;;
      cloud) verify_tools_cloud ;;
      *) die "usage: 05_verify.sh tools local [--keep] [--suite <suite>...] | tools cloud" ;;
    esac
    ;;
  practices) verify_practices ;;
  *) die "usage: 05_verify.sh local|cloud|iam|practices | tools local [--keep] [--suite <suite>...] | tools cloud" ;;
esac
summary
