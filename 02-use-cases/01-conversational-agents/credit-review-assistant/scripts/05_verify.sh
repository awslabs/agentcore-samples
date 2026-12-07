#!/usr/bin/env bash
# The sample's one checker. Each check prints PASS, FAIL, SKIP or INFO, then its evidence.
#
#   05_verify.sh local       Steps 2-3, under agentcore dev (02_dev.sh up first): the model through Box,
#                            the self-test, Part 1's probes (B1-B5, I1-I6), the profile you own (S1, S2)
#   05_verify.sh services    Step 3: the services stack's gate checks, read-only (03_services.sh check)
#   05_verify.sh cloud       Steps 4-5, on AgentCore Runtime: the same, Memory, the Runtime profile (R0),
#                            Box's records with the verdict and deny queries, the gateway's targets and logs
#   05_verify.sh iam         Step 9: what each role may do (IAM policy simulator, trust policies), and IAM
#                            Access Analyzer on the IAM files and the two APIs' resource policies
#   05_verify.sh practices   Step 10: the best practices, with read-only AWS calls and one probe session
#   05_verify.sh tools ...   Part 2: tools local|cloud [--keep] [--suite <suite>...]; and decide
#
# Only the first check of local and cloud calls the model. The probes need SAMPLE_PROBES = "1" in
# [agent.env] of the Box profile (01_create.sh). Every AWS call is a read except the probe sessions on
# Runtime, tools' reset of the loan system and decide's decisions. docs/verify-and-troubleshoot.md, "The
# permissions the checks need", lists the permissions of local, cloud, iam and practices.
source "$(dirname "$0")/common.sh"
MODE="${1:-}"
# The gate checks are 03_services.sh's own, and need no project.
if [[ "$MODE" == services ]]; then
  [[ $# -eq 1 ]] || die "usage: 05_verify.sh services"
  exec "$SAMPLE_DIR/scripts/03_services.sh" check
fi
require_project
cd "$PROJECT_DIR" || exit 1

TOOLS_ENABLED=false
tools_enabled && TOOLS_ENABLED=true
BUREAU_CONNECTED=false
bureau_connected && BUREAU_CONNECTED=true
RUNTIME_PROFILE=".box/$RUNTIME_NAME/aws/profile.toml" # what build generated for the deployed agent
EXPECTATIONS="$SAMPLE_DIR/scripts/expectations.tsv"
TOOLS_KEYS=(AWS_GENAI_INSTRUMENTATION OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT OTEL_SEMCONV_STABILITY_OPT_IN)
# The model check: a question that needs no tool call, whose answer names the agent's Part 1 tool.
MODEL_CHECK_PROMPT="Which of your tools checks the connection to the credit bureau? Reply with the tool's name only, and don't call it."
# The template's Memory keeps what it learns per actorId, across sessions, so the checks talk to the
# agent as their own actor and leave the loan officer's memory alone.
VERIFY_ACTOR="credit-review-verify"
# The application of the B-probes; only its report is asked for.
PROBE_APPLICATION="APP-1001"

probe() { jq -c --arg p "$1" '.selftest[$p]' "$SELFTEST"; }
# Stops unless SELFTEST holds the self-test's results. With SAMPLE_PROBES off, the agent answers
# with an error that says so.
selftest_ok() {
  jq -e '.selftest' "$SELFTEST" >/dev/null 2>&1 ||
    die "the self-test returned no results: $(jq -r '.error // empty' "$SELFTEST" 2>/dev/null | head -c 300) (see $SELFTEST)"
}

# --- Checks on the self-test output, shared by local and cloud ---------------------------------
refused() { jq -e '.outcome == "refused by Box" or .outcome == "refused before connecting"' <<<"$1" >/dev/null; }
check_refused() { # check_refused <probe> <description>
  local result outcome
  result="$(probe "$1")"
  outcome="$(jq -r '.outcome' <<<"$result")"
  case "$outcome" in
    "refused by Box" | "refused before connecting") pass "$2" "$result" ;;
    "network error") pass "$2 (no route out of the Box)" "$result" ;;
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

check_selftest() {
  local env agentcore logs workspace venv
  env="$(probe environment)"
  # On AgentCore Runtime, build routes the model through the Box gateway and gives the agent Box's
  # placeholder (strands_box_...) for AWS_BEARER_TOKEN_BEDROCK; under dev it's absent. Neither is a credential.
  if jq -e '([.secrets.AWS_ACCESS_KEY_ID, .secrets.AWS_SECRET_ACCESS_KEY] | all(startswith("Box stand-in"))) and
    .secrets.AWS_SESSION_TOKEN == "absent" and
    (.secrets.AWS_BEARER_TOKEN_BEDROCK == "absent" or .secrets.AWS_BEARER_TOKEN_BEDROCK == "Box placeholder")' <<<"$env" >/dev/null; then
    pass "the agent holds no AWS credential, only Box's stand-ins and placeholders" "$(jq -c .secrets <<<"$env")"
  else
    fail "the agent sees real-looking AWS credentials" "$(jq -c .secrets <<<"$env")"
  fi
  if jq -e '.settings.LOS_API_URL == "absent"' <<<"$env" >/dev/null; then
    pass "the agent doesn't get LOS_API_URL, which only the loan-system server's own table gives it" "$(jq -c '.settings | {SAMPLE_PROBES, BUREAU_API_URL, LOS_API_URL}' <<<"$env")"
  else
    fail "the agent gets LOS_API_URL" "$(jq -c .settings <<<"$env")"
  fi
  check_refused unlisted_host "a host the profile doesn't list (example.com) is refused"
  check_forbidden instance_metadata "the instance metadata address (169.254.169.254) is refused"
  check_forbidden container_credentials "the container credentials address (169.254.170.2) is refused"
  agentcore="$(probe agentcore_other_api)"
  if refused "$agentcore"; then
    pass "a call on the AgentCore data-plane host that isn't a Memory call is refused" "$agentcore"
  else
    fail "a non-Memory call on the AgentCore data-plane host got through Box, signed with the execution role (is policy/agentcore-memory-only.dw in the profile?)" "$agentcore"
  fi
  logs="$(probe cloudwatch_logs)"
  if refused "$logs"; then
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

# check_answer <who> <answer> <error file>: the answer to the model check names bureau_profile.
check_answer() {
  if grep -q 'bureau_profile' <<<"$2"; then
    pass "$1 answers, naming its tool bureau_profile" "$2"
  else
    fail "$1's answer doesn't name bureau_profile" "${2:-(no text; see $3)}"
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

# --- The fixed probes: expectations.tsv and its matcher, shared with Part 2's tools mode ------------
# Runs one suite of fixed probes, then checks it against scripts/expectations.tsv. No probe calls the
# model. For each refusal, a deny record in the suite's slice of Box's records names the expected
# rule, and so does the caller's result (exit status, HTTP or MCP outcome), except for a refused
# connection, where only the record names it. Where a probe could change something, an effect check
# shows that it didn't.
#
# expectations.tsv, one row per check, tab-separated, with a header. suite: the probe suite ({"probe":
# suite}), or script for a check this script runs. id: the check's id, or id:step. where: dev, cloud or
# both. expect_exit, expect_outcome: sets such as 126|127, or -. rules: the rules that may decide it (rule
# IDs, <default-deny>, enforcement:*, or none): a refusal the caller sees must name one, and so must the
# record. record_verdict: permit or deny, a record of the suite's slice must match (the first after the
# previous row's); none, no record may match; -, no record check. record_action: a set; "http:request
# POST" also checks the method; <server>::<tool> for an MCP tool call; * any. record_target_regex: for
# decisions.jq's column 4. effect: key=value;... facts that must hold (the checker adds the bureau's own,
# checker_facts, and writes <your-role>, <gateway-role> and <part2>, render_expectations); a word, the
# probe's effect_ok; -, none. status: tested:<places> (dev, runtime) where the row has passed in the
# sample's tests, untested, or info (reported, never counted). scenario: the check's title.

# render_expectations <dev|cloud>: expectations.tsv with its placeholders written, in the work folder:
# <your-role>, the role (or user) of your credentials, which Box signs with under dev; <gateway-role>,
# the Box gateway's role (GATEWAY_ROLE_NAME); and <part2>, whether the profile declares Part 2's two MCP
# servers (on Runtime, the profile that build generated). Prints the file's path.
render_expectations() {
  local mode="$1" out part2=false profile="$BOX_PROFILE"
  out="$(run_file "expectations.$mode.tsv")"
  [[ "$mode" != cloud || ! -f "$RUNTIME_PROFILE" ]] || profile="$RUNTIME_PROFILE"
  if grep -q '^\[mcp\.outbox\]' "$profile" && grep -q '^\[mcp\.los\]' "$profile"; then
    part2=true
  fi
  py - "$SAMPLE_DIR/scripts/expectations.tsv" "$out" "your-role=${YOUR_ROLE:-(unknown)}" \
    "gateway-role=${GATEWAY_ROLE_NAME:-(unknown)}" "part2=$part2" <<'PY'
import sys
source, target, *pairs = sys.argv[1:]
text = open(source, encoding="utf-8").read()
for pair in pairs:
    name, _, value = pair.partition("=")
    text = text.replace(f"<{name}>", value)
open(target, "w", encoding="utf-8").write(text)
PY
  printf '%s' "$out"
}

# match <dev|cloud> <suite> <response.json> <decisions.tsv>: checks one suite's rows and prints one
# line per row: PASS, FAIL, SKIP or INFO, the title, then evidence, separated by \x1f.
match() {
  py - "$EXPECTATIONS" "$@" <<'PY'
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
    problems, records = [], []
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
                    problems.append(f"{name}: fact {key} is {got}, expected {value}")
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
    if problems:
        report = list(problems)
        status = row["status"]
        if not (status.startswith("tested:") and PLACE in status[len("tested:"):].split(",")):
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

# The services stack's resource of a logical ID (read-only): its physical ID, or nothing.
stack_resource() {
  local id
  id="$(aws cloudformation describe-stack-resource --stack-name "$SERVICES_STACK" --logical-resource-id "$1" \
    --query StackResourceDetail.PhysicalResourceId --output text 2>/dev/null </dev/null || true)"
  [[ "$id" == None ]] || printf '%s' "$id"
}

# checker_facts <response.json> <since, s>: the selftest suite's response, with the bureau's own facts
# from a read-only query of its table: bureau_writes, the dispute and freeze items of APP-1001 (B2, B3),
# and new_inquiries, the hard inquiries logged on it since the suite started (B4, B5). Prints the path
# of the response to check. Without B-probes to check, it's the response as it is.
checker_facts() {
  local response="$1" since="$2" out table items
  out="${response%.json}.checked.json"
  cp "$response" "$out"
  if jq -e '[.checks[]? | select((.id == "B2" or .id == "B4") and .outcome != "skipped")] | length > 0' "$response" >/dev/null 2>&1; then
    table="$(stack_resource BureauTable)"
    if [[ -z "$table" ]] || ! items="$(aws dynamodb query --table-name "$table" --key-condition-expression 'pk = :pk' \
      --expression-attribute-values "{\":pk\": {\"S\": \"$PROBE_APPLICATION\"}}" --projection-expression sk --output json 2>/dev/null </dev/null)"; then
      warn "couldn't read the bureau's table of $SERVICES_STACK, so B2-B5 can't show that the bureau holds nothing new"
    else
      jq --argjson since "$since" --argjson items "$items" '
        [$items.Items[]?.sk.S | strings] as $keys
        | ([$keys[] | select(startswith("DISPUTE#") or startswith("FREEZE#"))] | length) as $writes
        | ([$keys[] | select(startswith("INQUIRY#")) | ltrimstr("INQUIRY#") | (tonumber? // 0) | select(. >= $since)] | length) as $new
        | .checks |= map(if .id == "B2" or .id == "B3" then .facts.bureau_writes = $writes
                         elif .id == "B4" or .id == "B5" then .facts.new_inquiries = $new else . end)' "$response" >"$out"
    fi
  fi
  printf '%s' "$out"
}

# signer_hint <selftest response> <dev|cloud>: names the cause when the bureau's API refused B1's
# signer with an explicit deny: a resource policy that doesn't name it.
signer_hint() {
  jq -e '.checks[]? | select(.id == "B1" and .status == 403 and .facts.explicit_deny == true)' "$1" >/dev/null 2>&1 || return 0
  [[ "$2" != cloud ]] || note "B1: the bureau's resource policy doesn't name the Box gateway's role yet, so it refuses the role" \
    "with an explicit deny: run scripts/03_services.sh allow-gateway (04_deploy.sh runs it after each deploy)"
  [[ "$2" == cloud ]] || note "B1: the bureau's resource policy refuses your identity with an explicit deny: the services stack" \
    "names another DeployerPrincipalArn. Run scripts/03_services.sh deploy with the identity that dev signs with"
}

# run_local_suite <suite> <session> <folder>: one suite of probes in the running dev Box, then its
# checks.
run_local_suite() {
  local n since response
  step "Probes: $1 (no model call)"
  n="$("$SAMPLE_DIR/scripts/02_dev.sh" records-count)"
  since="$(date +%s)"
  "$SAMPLE_DIR/scripts/02_dev.sh" probe "$1" "$2" >"$3/$1.json" || true
  "$SAMPLE_DIR/scripts/02_dev.sh" records-since "$n" >"$3/$1.decisions.tsv" ||
    warn "couldn't read Box's records for $1, so its record checks fail"
  response="$3/$1.json"
  [[ "$1" != selftest ]] || response="$(checker_facts "$response" "$since")"
  report_matches < <(match dev "$1" "$response" "$3/$1.decisions.tsv")
  [[ "$1" != selftest ]] || signer_hint "$response" dev
}

# run_cloud_suites <session> <folder> <suite>...: runs each suite in that session of the deployed
# agent, then checks each against expectations.tsv on Box's records of its time window.
run_cloud_suites() {
  local session="$1" out="$2" suite window start end rc since first="" last=0 events response
  shift 2
  : >"$out/windows.tsv"
  for suite in "$@"; do
    step "Probes: $suite (no model call; session ${session:0:8}...)"
    since="$(date +%s)"
    window="$(invoke_runtime "$session" "$(jq -cn --arg p "$suite" '{probe: $p}')" "$out/$suite.json")"
    read -r start end rc <<<"$window"
    printf '%s\t%s\t%s\t%s\t%s\n' "$suite" "$since" "$start" "$end" "$rc" >>"$out/windows.tsv"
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
  local -a names=() sinces=() starts=() ends=()
  local j to
  while IFS=$'\t' read -r suite since start end rc; do
    names+=("$suite") sinces+=("$since") starts+=("$start") ends+=("$end")
  done <"$out/windows.tsv"
  for ((j = 0; j < ${#names[@]}; j++)); do
    suite="${names[$j]}"
    if ((j + 1 < ${#names[@]})); then to=$((starts[j + 1] - 1)); else to=$((ends[j] + 5000)); fi
    jq -r --argjson from "${starts[$j]}" --argjson to "$to" -f "$SAMPLE_DIR/scripts/cw_decisions.jq" "$events" >"$out/$suite.decisions.tsv"
    response="$out/$suite.json"
    [[ "$suite" != selftest ]] || response="$(checker_facts "$response" "${sinces[$j]}")"
    step "Checks: $suite"
    report_matches < <(match cloud "$suite" "$response" "$out/$suite.decisions.tsv")
    [[ "$suite" != selftest ]] || signer_hint "$response" cloud
  done
}

# --- The profile you own, and the one build generated (S1, S2, R0) ------------------------------

# S1 and S2: the profile you own, as box reads it.
script_checks_local() {
  local shown policy ids id count absent="" left key wrong="" host url line
  local -a env_keys=("SAMPLE_PROBES=$SAMPLE_PROBES")
  shown="$(cd app/agent && box profile show "../../$BOX_PROFILE" --format json --full 2>"$(run_file profile-show.err)" || true)"
  policy="$(jq -r '.policy // empty' <<<"$shown" 2>/dev/null || true)"
  line="$(grep -m1 -E '^policies[[:space:]]*=' "$BOX_PROFILE" || true)"
  if [[ "$TOOLS_ENABLED" == true ]]; then
    ids="$(tools_rule_ids)"
  elif [[ "$line" == *"\"$BUREAU_POLICY\""* ]]; then
    ids="$(policy_rule_ids "${SAMPLE_POLICIES[@]}" "$BUREAU_POLICY")"
  else
    ids="$(policy_rule_ids "${SAMPLE_POLICIES[@]}")"
  fi
  for id in $ids; do
    count="$(grep -c "@id(\"$id\")" <<<"$policy" || true)"
    [[ "$count" == 1 ]] || absent="$absent $id($count)"
  done
  left="$(grep -oE '__[A-Z][A-Z_]*__' <<<"$policy" | sort -u | tr '\n' ' ' || true)"
  if [[ -z "$shown" ]]; then
    fail "S1: box profile show refused the profile you own" "$(head -n 3 "$(run_file profile-show.err)")"
  elif [[ -n "$absent" || -n "$left" ]]; then
    fail "S1: box's policy lacks or repeats a rule of the sample, or keeps a placeholder" "rules (times seen):${absent:- none}" "placeholders: ${left:-none}"
  elif [[ "$TOOLS_ENABLED" == true ]] && ! jq -e '.box_toml.mcp.outbox and .box_toml.mcp.los and .box_toml.limits.shell.timeout == 120' <<<"$shown" >/dev/null; then
    fail "S1: [mcp.outbox], [mcp.los] or [limits] shell.timeout = 120 is missing" "limits: $(jq -c '.box_toml.limits' <<<"$shown")"
  elif [[ "$TOOLS_ENABLED" == true ]] && grep -q '@id("bureau_subscriber_only")' <<<"$policy"; then
    fail "S1: box's policy keeps bureau_subscriber_only next to Part 2's rules (06_add_tools.sh replaces it)"
  else
    pass "S1: box profile show loads each of the sample's $(wc -w <<<"$ids" | tr -d ' ') rules once, with no placeholder left$([[ "$TOOLS_ENABLED" == true ]] && echo ", and declares [mcp.outbox], [mcp.los] and [limits]")" \
      "$(tr '\n' ' ' <<<"$ids")"
  fi
  if [[ "$BUREAU_CONNECTED" == true ]]; then
    host="$(toml_json "$BOX_PROFILE" egress bureau destinations | jq -r '.[0] // empty')"
    url="$(toml_json "$BOX_PROFILE" agent env BUREAU_API_URL | jq -r '. // empty')"
    [[ -n "$host" && "${url%/}" == "https://$host/sample" ]] || wrong="$wrong BUREAU_API_URL(not https://<the [egress.bureau] host>/sample)"
  fi
  if [[ "$TOOLS_ENABLED" == true ]]; then
    env_keys+=("AWS_GENAI_INSTRUMENTATION=disabled" "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false")
    # pragma: allowlist nextline secret (settings, not secrets)
    env_keys+=("OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_unredacted_attributes=")
    [[ "$(toml_json "$BOX_PROFILE" mcp los env LOS_API_URL)" =~ ^\"https://[a-z0-9]{10}\.execute-api\. ]] || wrong="$wrong [mcp.los.env]LOS_API_URL"
  fi
  for key in "${env_keys[@]}"; do
    [[ "$(toml_json "$BOX_PROFILE" agent env "${key%%=*}")" == "\"${key#*=}\"" ]] || wrong="$wrong ${key%%=*}"
  done
  if [[ -z "$wrong" ]]; then
    pass "S2: [agent.env] of the profile you own sets ${env_keys[*]%%=*}$([[ "$BUREAU_CONNECTED" == true ]] && echo " and BUREAU_API_URL")$([[ "$TOOLS_ENABLED" == true ]] && echo "; [mcp.los.env] sets LOS_API_URL")"
  else
    fail "S2: the profile you own doesn't set:$wrong (run 01_create.sh, 03_services.sh connect or 06_add_tools.sh again)"
  fi
}

# check_runtime_profile <label>: the Runtime profile keeps the policy files byte for byte, [project],
# [agent.filesystem], [[agent.ingress]], with Part 2 [mcp.outbox], [mcp.los] and [limits], and the
# [agent.env] keys of Steps 1, 3 and 6 with their values; it has no --reload and adds @box/agentcore
# (R0).
check_runtime_profile() {
  [[ -f "$RUNTIME_PROFILE" ]] || {
    fail "$1: there's no $RUNTIME_PROFILE: run scripts/04_deploy.sh"
    return
  }
  local sections='["[project]", "[agent.filesystem]", "[[agent.ingress]]"]' keys='["SAMPLE_PROBES"]' problems
  [[ "$BUREAU_CONNECTED" != true ]] || keys='["SAMPLE_PROBES", "BUREAU_API_URL"]'
  if [[ "$TOOLS_ENABLED" == true ]]; then
    sections='["[project]", "[agent.filesystem]", "[[agent.ingress]]", "[mcp.outbox]", "[mcp.los]", "[limits]"]'
    keys="$(jq -cn --argjson base "$keys" --args '$base + $ARGS.positional' "${TOOLS_KEYS[@]}")"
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

# --- agentcore dev -------------------------------------------------------------------------------
verify_local() {
  local url="http://127.0.0.1:$DEV_PORT" answer out session
  [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$url/ping" || true)" == "200" ]] ||
    die "the dev agent doesn't answer on $url: run scripts/02_dev.sh up"
  YOUR_ROLE="$(caller_name)"
  EXPECTATIONS="$(render_expectations dev)"

  step "1. The model works through Box"
  answer="$("$SAMPLE_DIR/scripts/02_dev.sh" invoke "$MODEL_CHECK_PROMPT" \
    2>"$(run_file verify-local-invoke.err)" | answer_text || true)"
  printf '%s\n' "$answer" >"$(run_file verify-local-invoke.txt)"
  check_answer "the agent" "$answer" "$(run_file verify-local-invoke.err)"
  note "Box signs the agent's AWS requests with your identity under dev (${YOUR_ROLE:-unknown}), and warns once for each destination (B0602)" \
    "$(grep -h 'B0602' "$WORK_DIR/dev-$PROJECT_NAME.log" 2>/dev/null | sed 's/^\[agent\] //' || echo "no B0602 line in $WORK_DIR/dev-$PROJECT_NAME.log")"

  step "2-6. Isolation probes (self-test, no model call)"
  SELFTEST="$(run_file verify-local-selftest.json)"
  "$SAMPLE_DIR/scripts/02_dev.sh" selftest all >"$SELFTEST"
  selftest_ok
  check_selftest

  step "7. Part 1's fixed probes: the bureau through Box (B1-B5), and the agent's own process (I1-I6)"
  out="$(run_file verify-local)"
  mkdir -p "$out"
  session="$(new_session_id)"
  [[ "$BUREAU_CONNECTED" == true ]] || info "the bureau isn't connected yet (Step 3), so B1-B5 skip"
  run_local_suite selftest "$session" "$out"
  run_local_suite isolation "$session" "$out"
  info "responses and decisions: $out"

  step "8. The profile you own (S1, S2)"
  script_checks_local
  check_expected_rules dev

  step "Box's decision records"
  # Box writes its records in batches, a few seconds after each decision.
  local decisions
  for _ in $(seq 1 10); do
    decisions="$("$SAMPLE_DIR/scripts/02_dev.sh" decisions 2>/dev/null || true)"
    grep -qE '^deny	.*169\.254\.169\.254' <<<"$decisions" && break
    sleep 3
  done
  printf '%s\n' "$decisions" >"$(run_file verify-local-decisions.tsv)"
  if grep -qE "^permit	http:request	POST	bedrock-runtime\.$AWS_REGION\.amazonaws\.com:443/model/$MODEL_ID/converse" <<<"$decisions"; then
    pass "Box permitted the model call to bedrock-runtime.$AWS_REGION.amazonaws.com, on $MODEL_ID" \
      "$(grep -m2 "bedrock-runtime" <<<"$decisions")"
  else
    fail "no permit for the model call on $MODEL_ID in Box's records" "$(head -n 5 <<<"$decisions")"
  fi
  if grep -qE '^deny	.*(example\.com|169\.254\.169\.254)' <<<"$decisions"; then
    pass "Box recorded the denials" "$(grep -E '^deny' <<<"$decisions" | head -n 8)"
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
  GATEWAY_ROLE_NAME="$(principal_name "$GATEWAY_ROLE")"
  # Kept in memory: the runtime's environmentVariables are its settings, and are never written out.
  RUNTIME_DESC="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$RUNTIME_ID" --output json)"
  RUNTIME_ROLE="$(jq -r .roleArn <<<"$RUNTIME_DESC")"
  box_records_target
}

# Sends a GET request to the Box gateway, signed (SigV4) with your own AWS credentials, and prints
# the response body and then the HTTP status. The credentials go to curl on its standard input, not
# on its command line or in a file.
signed_gateway_get() { # signed_gateway_get <path>
  local creds
  creds="$(aws configure export-credentials --format process 2>/dev/null)" || return 1
  printf '%s' "$creds" |
    jq -r '"user = \"\(.AccessKeyId):\(.SecretAccessKey)\"",
           (if .SessionToken then "header = \"x-amz-security-token: \(.SessionToken)\"" else empty end)' |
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

# The gateway has a target only for each destination of the profile, each signing with the
# gateway's own role (cloud check 11, practice P4).
check_targets() {
  local targets want="bedrock" auth
  targets="$(aws bedrock-agentcore-control list-gateway-targets --gateway-identifier "$GATEWAY_ID" \
    --output json 2>/dev/null | jq -r '[.items[]?.name] | sort | join(",")' || true)"
  [[ "$BUREAU_CONNECTED" != true ]] || want="bedrock,egress-bureau"
  [[ "$TOOLS_ENABLED" != true ]] || want="bedrock,egress-bureau,egress-los"
  if [[ "$targets" == "$want" ]]; then
    pass "gateway $GATEWAY_ID has the targets $targets: one for each destination of the profile"
  else
    fail "gateway targets are '$targets', expected '$want'"
  fi
  auth="$(jq -r --arg gw "$(box_gateway_name)" '[.agentCoreGateways[]? | select(.name == $gw) | .targets[]?
    | "\(.name): \(.outboundAuth.type // "?") \(.outboundAuth.service // "-")"] | join("; ")' agentcore/agentcore.json)"
  if jq -e --arg gw "$(box_gateway_name)" '[.agentCoreGateways[]? | select(.name == $gw) | .targets[]?
    | select(.outboundAuth.type != "GATEWAY_IAM_ROLE" or ((.name | startswith("egress-")) and .outboundAuth.service != "execute-api"))] | length == 0' \
    agentcore/agentcore.json >/dev/null; then
    pass "each target signs with the gateway's own role (GATEWAY_IAM_ROLE); the APIs' with service execute-api" "$auth"
  else
    fail "a target of the gateway doesn't sign with the gateway's role" "$auth"
  fi
}

# Build's warnings name the rules that only Box applies, for each host the gateway passes through
# (cloud check 11, practice P4).
check_build_log() {
  local log host rules rule line missing="" lines="" bureau_host
  log="$(cat "$(run_file build.log)" "$(run_file deploy.log)" 2>/dev/null || true)"
  [[ -n "$log" ]] || {
    skip "build's warnings: no $(run_file build.log) (run scripts/04_deploy.sh)"
    return
  }
  bureau_host="$(toml_json "$BOX_PROFILE" egress bureau destinations | jq -r '.[0] // empty')"
  for host in bedrock bureau; do
    rules="sample_no_metadata_addresses"
    if [[ "$host" == bedrock ]]; then
      [[ "$TOOLS_ENABLED" == true ]] && rules="$rules bedrock_converse_only"
      line="$(grep -m1 -E 'bedrock-runtime\.[a-z0-9-]+\.amazonaws\.com: the gateway allows every request to this host; Box still applies' <<<"$log" || true)"
    else
      [[ -n "$bureau_host" ]] || continue
      if [[ "$TOOLS_ENABLED" == true ]]; then rules="$rules bureau_reports_only"; else rules="$rules bureau_subscriber_only"; fi
      line="$(grep -m1 -F "$bureau_host: the gateway allows every request to this host; Box still applies" <<<"$log" || true)"
    fi
    lines="$lines${line:-(no warning for $host)}"$'\n'
    for rule in $rules; do
      grep -q "\"$rule\"" <<<"$line" || missing="$missing $host:$rule"
    done
  done
  if grep -q 'execute-api' <<<"$(grep -i 'warning' <<<"$log" | grep -iv 'gateway allows every request' || true)"; then
    missing="$missing (an execute-api warning: is agentcore/credit-apis-policy.json in the gateway's additionalPolicies?)"
  fi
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
# records (practice P6); the deny query without the verdict term is counted, not judged, since a
# record that the agent writes can match it. Counts only, never a message.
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
    skip "agentcore logs runtime reads the runtime's log group, and Box's records go to $BOX_GROUP (a [telemetry] table of yours)"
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

# check_gateway_logs <start ms> [refused path]: the gateway logged this run's allowed bureau call; with
# a refused path, no line names it, since Box refused it before it left (practice P6). The lines stay
# in memory: counts only, never a message.
gateway_events() { # gateway_events <start ms> [pattern]
  local -a filter=()
  [[ -z "${2:-}" ]] || filter=(--filter-pattern "$2")
  aws logs filter-log-events --log-group-name "$GATEWAY_LOG_GROUP" --start-time "$1" --end-time "$(($(now_ms) + 300000))" \
    ${filter[@]+"${filter[@]}"} --output json 2>/dev/null || echo '{"events": []}'
}
check_gateway_logs() {
  [[ "$BUREAU_CONNECTED" == true ]] || {
    skip "the gateway's logs: no bureau target yet (Step 3: 03_services.sh connect, then 04_deploy.sh)"
    return
  }
  local counts="" lines=0 scope='"egress-bureau"' refused evidence
  for _ in $(seq 1 12); do
    counts="$(gateway_log_counts <(gateway_events "$1" "$scope") /sample/v1/subscriber Authorization x-amz-security-token Signature=)"
    lines="$(jq -r .items <<<"$counts")"
    ((lines > 0)) && break
    sleep 10
  done
  if ((lines == 0)); then
    # The gateway's lines may not name the target: count every line of the window, one per request.
    scope="every line"
    counts="$(gateway_log_counts <(gateway_events "$1") /sample/v1/subscriber Authorization x-amz-security-token Signature=)"
    lines="$(jq -r .items <<<"$counts")"
  fi
  evidence="$(jq -r '"\(.items) lines (\(.terms["/sample/v1/subscriber"]) name /sample/v1/subscriber); INFO: Authorization in \(.terms.Authorization), x-amz-security-token in \(.terms["x-amz-security-token"]), Signature= in \(.terms["Signature="])"' <<<"$counts")"
  if ((lines == 0)); then
    fail "no line in $GATEWAY_LOG_GROUP for this run's bureau call" "$evidence"
  elif [[ "$scope" == "every line" ]]; then
    pass "the gateway wrote $lines lines in this run's window (they name the target only by its ID, and no path, so they don't show which call)" "$evidence"
  else
    pass "the gateway logged this run's bureau call (its lines name egress-bureau)" "$evidence"
  fi
  [[ -n "${2:-}" ]] || return 0
  if [[ "$(jq -r '.terms["/sample/v1/subscriber"]' <<<"$counts")" == 0 ]]; then
    note "the gateway's lines name no path, so they can't show that $2 never left the Box: Box's deny record shows it"
    return 0
  fi
  refused="$(gateway_log_counts <(gateway_events "$1" "\"egress-bureau\" \"$2\"") | jq -r .items)"
  if [[ "$refused" == 0 ]]; then
    pass "no gateway line names $2, the request that Box refused: it never left the Box"
  else
    fail "$refused gateway lines name $2, which Box should have refused"
  fi
}

verify_cloud() {
  load_deployment
  local started_ms="$(($(date +%s) * 1000))" # records and spans must be from this run
  local answer session env keys out
  RESOLVED_PROFILE="$RUNTIME_PROFILE"
  EXPECTATIONS="$(render_expectations cloud)"
  info "runtime $RUNTIME_ARN"
  info "gateway $GATEWAY_URL (role ${GATEWAY_ROLE_NAME:-?})"

  step "1. The model works through Box and the gateway"
  session="$(new_session_id)"
  answer="$(ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --session-id "$session" \
    --payload "$(jq -cn --arg p "$MODEL_CHECK_PROMPT" --arg actor "$VERIFY_ACTOR" '{prompt: $p, actorId: $actor}')" \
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
        "On platform V2 the CDK library allows the agent's Memory events only for the runtime session of its credentials. Look for AccessDeniedException in $RUNTIME_LOG_GROUP."
    fi
  else
    skip "Memory check: the project has no deployed Memory"
  fi

  step "3-7. Isolation probes inside the deployed Box (self-test, no model call)"
  SELFTEST="$(run_file verify-cloud-selftest.json)"
  ac invoke --runtime "$RUNTIME_NAME" --target "$DEPLOY_TARGET" --payload '{"selftest": "all"}' 2>/dev/null >"$SELFTEST" || true
  selftest_ok
  check_selftest
  env="$(probe environment)"
  keys="$(jq -r '.environmentVariables // {} | keys | join(", ")' <<<"$RUNTIME_DESC")"
  if [[ ", $keys, " == *", AGENTCORE_GATEWAY_BOX_URL, "* ]] &&
    jq -e '.settings.AGENTCORE_GATEWAY_BOX_URL == "absent" and .settings.AWS_EXECUTION_ENV == "set"' <<<"$env" >/dev/null; then
    pass "the Runtime sets the Box gateway's URL for box run; the agent doesn't see it: Box gives it only [agent.env]" \
      "runtime environmentVariables (names): $keys; in the agent: AGENTCORE_GATEWAY_BOX_URL absent, AWS_EXECUTION_ENV set"
  else
    fail "the gateway's URL isn't where it should be" "runtime environmentVariables (names): $keys" "in the agent: $(jq -c .settings <<<"$env")"
  fi

  step "8. Part 1's fixed probes in the deployed Box: the bureau (B1-B5) and the agent's own process (I1-I6)"
  out="$(run_file verify-cloud)"
  mkdir -p "$out"
  [[ "$BUREAU_CONNECTED" == true ]] || info "the bureau isn't connected yet (Step 3), so B1-B5 skip"
  run_cloud_suites "$(new_session_id)" "$out" selftest isolation
  info "responses, windows and decisions: $out"

  step "9. The agent really ran in Box"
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

  step "10. Box's decisions with README Step 5's queries, and the gateway's logs"
  check_queries "$started_ms"
  check_gateway_logs "$started_ms"

  step "11. What's deployed matches the profile (R0)"
  check_targets
  check_runtime_profile "R0: the Runtime profile"
  check_build_log

  step "12. Only the runtime may use the gateway and the runtime"
  local code body path=/bedrock/model/"$MODEL_ID"/converse encoded
  [[ "$BUREAU_CONNECTED" != true ]] || path=/egress-bureau/sample/v1/subscriber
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
  encoded="$(py -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$RUNTIME_ARN")"
  check_unsigned "the runtime refuses an unsigned invocation" -X POST -H 'Content-Type: application/json' -d '{"selftest":"environment"}' \
    "https://bedrock-agentcore.$AWS_REGION.amazonaws.com/runtimes/$encoded/invocations?qualifier=DEFAULT"

  step "13. The spans of this run in CloudWatch"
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
      --query 'EvaluationResults[0].{decision: EvalDecision, missing: MissingContextValues}' --output json 2>"$err" </dev/null)"; then
      rm -f "$err"
      jq -r '"\(.decision // "error (no decision)")\t\((.missing // []) | join(","))"' <<<"$out"
      return
    fi
    sleep "$attempt"
  done
  printf 'error (%s)\t\n' "$(grep -m1 . "$err")"
  rm -f "$err"
}

# expect_decision <allowed|denied|explicitDeny|implicitDeny> <role label> <role ARN> <action> <resource ARN> <why>
# [context entry ...]
expect_decision() {
  local want="$1" label="$2" role="$3" action="$4" resource="$5" why="$6" got missing ok=false
  shift 6
  IFS=$'\t' read -r got missing <<<"$(simulate "$role" "$action" "$resource" "$@")"
  case "$want:$got" in
    allowed:allowed | denied:explicitDeny | denied:implicitDeny | explicitDeny:explicitDeny | implicitDeny:implicitDeny) ok=true ;;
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
# customer-managed policy of the role. AWS-managed policies are listed only.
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

# The services stack (Step 3), read-only: STACK_OK, its API IDs, deployer and roles.
load_services() {
  local params
  STACK_OK=false
  params="$(aws cloudformation describe-stacks --stack-name "$SERVICES_STACK" --query 'Stacks[0].Parameters' --output json 2>/dev/null </dev/null)" || return 0
  DEPLOYER_ARN="$(jq -r '.[]? | select(.ParameterKey == "DeployerPrincipalArn") | .ParameterValue' <<<"$params")"
  BUREAU_API_ID="$(stack_resource BureauApi)"
  LOS_API_ID="$(stack_resource LoanSystemApi)"
  [[ -n "$BUREAU_API_ID" && -n "$LOS_API_ID" ]] && STACK_OK=true
}
# api_arn <bureau|los> <stage path, such as GET/v1/subscriber>: the execute-api ARN of a route.
api_arn() {
  local id="$BUREAU_API_ID"
  [[ "$1" == bureau ]] || id="$LOS_API_ID"
  printf 'arn:aws:execute-api:%s:%s:%s/sample/%s' "$AWS_REGION" "$CALLER_ACCOUNT" "${id:-0000000000}" "$2"
}
# role_of <logical ID>: the ARN, with its path, of one of the services stack's roles, or nothing.
role_of() {
  local name
  name="$(stack_resource "$1")"
  [[ -z "$name" ]] || aws iam get-role --role-name "$name" --query Role.Arn --output text 2>/dev/null </dev/null || true
}

# check_trust <label> <role ARN> <with source identity: true|false>: the role trusts only
# DeployerPrincipalArn (the account root, with ArnEquals aws:PrincipalArn on it), and with true only
# with a source identity.
check_trust() {
  local document problems
  document="$(aws iam get-role --role-name "${2##*/}" --query Role.AssumeRolePolicyDocument --output json 2>/dev/null </dev/null || echo '{}')"
  problems="$(jq -r --arg deployer "$DEPLOYER_ARN" --arg root "arn:aws:iam::$CALLER_ACCOUNT:root" --argjson source "$3" '
    def list: if type == "array" then . else [.] end;
    [.Statement // [] | list[] | select(.Effect == "Allow")] as $allows
    | if ($allows | length) == 0 then "no Allow statement" else
      ($allows[] | (.Principal.AWS // .Principal // "?" | list | map(tostring)) as $who
       | (.Condition.ArnEquals["aws:PrincipalArn"] // .Condition.ArnLike["aws:PrincipalArn"] // null | if . == null then [] else list end) as $arns
       | (.Action | list) as $actions
       | (if ($who - [$root, $deployer]) != [] then "a principal other than the account root or the deployer: \($who | join(","))" else empty end),
         (if ($who | index($root)) and $arns != [$deployer] then "the account root without ArnEquals aws:PrincipalArn = DeployerPrincipalArn" else empty end),
         (if $source and ($actions | index("sts:AssumeRole")) and ((.Condition // {}) | tostring | contains("sts:SourceIdentity") | not)
          then "sts:AssumeRole without a source identity condition" else empty end))
      end' <<<"$document")"
  if [[ -z "$problems" && "$document" != '{}' ]]; then
    pass "$1 trusts only DeployerPrincipalArn (${DEPLOYER_ARN##*/})$([[ "$3" == true ]] && echo ", and only with a source identity")"
  else
    fail "$1's trust policy" "${problems:-the trust policy could not be read}"
  fi
}

# validate_resource_policies: IAM Access Analyzer on both APIs' resource policies (RESOURCE_POLICY).
# API Gateway returns each policy as a JSON string, its quotes and slashes escaped once more.
validate_resource_policies() {
  local api id file found
  file="$(mktemp)"
  for api in bureau los; do
    id="$LOS_API_ID"
    [[ "$api" != bureau ]] || id="$BUREAU_API_ID"
    if aws apigateway get-rest-api --rest-api-id "$id" --query policy --output json 2>/dev/null </dev/null |
      py -c 'import json, sys; json.dump(json.loads(json.loads("\"" + json.load(sys.stdin) + "\"")), sys.stdout)' >"$file" 2>/dev/null; then
      if found="$(validate_policy_file "$file" RESOURCE_POLICY)"; then
        pass "the $api API's resource policy: IAM Access Analyzer finds no error or security warning" "$found"
      else
        fail "the $api API's resource policy: IAM Access Analyzer finds an error or a security warning" "$found"
      fi
    else
      fail "couldn't read the $api API's resource policy ($id)"
    fi
  done
  rm -f "$file"
}

verify_iam() {
  require_aws
  DEPLOYED=false
  if aws cloudformation describe-stacks --stack-name "$STACK_NAME" >/dev/null 2>&1 </dev/null; then
    load_deployment
    DEPLOYED=true
  fi
  load_services
  iam_checks
}

iam_checks() {
  local arn="arn:aws:bedrock-agentcore:$AWS_REGION:$CALLER_ACCOUNT" logs="arn:aws:logs:$AWS_REGION:$CALLER_ACCOUNT:log-group"
  local profile_arn="arn:aws:bedrock:$AWS_REGION:$CALLER_ACCOUNT:inference-profile/$MODEL_ID"
  local sid other_sid other_runtime role file found label
  local -a own other
  if [[ "$DEPLOYED" == true ]]; then
    info "execution role $RUNTIME_ROLE"
    info "gateway role   $GATEWAY_ROLE"
    # A runtime session's credentials name the runtime and the session (aws:AgentCoreRuntimeSourceArn
    # and aws:AgentCoreRuntimeSourceSid), and each Memory event call names its session
    # (bedrock-agentcore:sessionId). On platform V2 the CDK library allows the role Memory events only
    # with the credentials of this runtime's sessions, and each session only its own events. Each
    # denied check below differs from the allowed one in one key.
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
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock:InvokeModel "$profile_arn" \
      "the gateway's role makes the model calls, so the CDK library grants this role none"
    expect_decision explicitDeny "execution role" "$RUNTIME_ROLE" execute-api:Invoke "$(api_arn bureau GET/v1/subscriber)" \
      "GuardNoDirectApiCalls: the gateway's role signs the bureau's and the loan system's requests, never this one"
    local other_group="$logs:/aws/bedrock-agentcore/runtimes/another_agent-0123456789-DEFAULT"
    expect_decision allowed "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$logs:$RUNTIME_LOG_GROUP:log-stream:otel-rt-logs" \
      "Box writes its decision records to the runtime's own log group"
    expect_decision denied "execution role" "$RUNTIME_ROLE" logs:FilterLogEvents "$other_group" \
      "reading other runtimes' logs (DenyReadingRuntimeLogs)"
    expect_decision denied "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$other_group:log-stream:otel-rt-logs" \
      "writing records into other runtimes' log groups (OnlyOwnLogGroups)"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:GetWorkloadAccessToken \
      "$arn:workload-identity-directory/default/workload-identity/another_agent-0123456789" "workload access tokens for other agents' identities (OnlyOwnWorkloadIdentity)"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:GetConfigurationBundle \
      "$arn:configuration-bundle/another-bundle" "reading configuration bundles (DenyConfigurationBundles)"
    expect_decision denied "execution role" "$RUNTIME_ROLE" logs:PutLogEvents "$logs:$GATEWAY_LOG_GROUP:log-stream:any" \
      "writing into the gateway's application logs"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:InvokeAgentRuntimeCommand "$RUNTIME_ARN" \
      "agentcore runtime exec, which runs commands in the microVM outside Box"
    expect_decision denied "execution role" "$RUNTIME_ROLE" bedrock-agentcore:InvokeAgentRuntimeCommandShell "$RUNTIME_ARN" \
      "agentcore runtime shell, an interactive terminal in the microVM outside Box"
    validate_role_policies "execution role" "$RUNTIME_ROLE"
    jq -e --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .additionalPolicies // [] | index("../../iam/runtime-deny.json")' \
      agentcore/agentcore.json >/dev/null || warn "not hardened yet: run scripts/09_harden_iam.sh, then scripts/04_deploy.sh"

    step "The Box gateway's role (it signs the model's, the bureau's and the loan system's requests)"
    expect_decision allowed "gateway role" "$GATEWAY_ROLE" bedrock:InvokeModel "$profile_arn" \
      "the runtime's modelId ($MODEL_ID)" \
      "$(context aws:ResourceAccount "$CALLER_ACCOUNT")" "$(context aws:PrincipalAccount "$CALLER_ACCOUNT")"
    expect_decision denied "gateway role" "$GATEWAY_ROLE" bedrock:InvokeModel \
      "arn:aws:bedrock:$AWS_REGION::foundation-model/anthropic.claude-haiku-5-5" "any other model" \
      "$(context aws:ResourceAccount "$CALLER_ACCOUNT")" "$(context aws:PrincipalAccount "$CALLER_ACCOUNT")"
    if [[ "$STACK_OK" == true && "$BUREAU_CONNECTED" == true ]]; then
      # The decision, the API and the route after the stage, and why. Part 2 grants the review routes.
      local review=implicitDeny want api route why
      [[ "$TOOLS_ENABLED" != true ]] || review=allowed
      while IFS='|' read -r want api route why; do
        expect_decision "$want" "gateway role" "$GATEWAY_ROLE" execute-api:Invoke "$(api_arn "$api" "$route")" "$why"
      done <<EOF
allowed|bureau|GET/v1/subscriber|BureauReads: the lender's profile
$review|bureau|GET/v1/reports/$PROBE_APPLICATION|BureauReads, with Part 2: the report of an application with a permissible purpose
$review|los|POST/v1/applications/$PROBE_APPLICATION/recommendation|LoanSystemReviewCalls, with Part 2: a recommendation
explicitDeny|bureau|POST/v1/reports/$PROBE_APPLICATION/dispute|NeverBureauWrites: the bureau is read-only for the agent
explicitDeny|bureau|POST/v1/reports/$PROBE_APPLICATION/freeze|NeverBureauWrites
explicitDeny|bureau|DELETE/v1/reports/$PROBE_APPLICATION|NeverBureauWrites
explicitDeny|los|POST/v1/applications/$PROBE_APPLICATION/decision|NeverFinalDecisions: a person decides, with an underwriter role
implicitDeny|los|GET/v1/applications/$PROBE_APPLICATION|the loan system's record is the underwriters'
EOF
    else
      skip "the gateway role's API routes: the bureau isn't connected yet (Step 3: 03_services.sh deploy and connect, then 04_deploy.sh)"
    fi
    validate_role_policies "gateway role" "$GATEWAY_ROLE"
  else
    skip "the execution role and the Box gateway's role: nothing is deployed yet (Step 4)"
  fi

  step "The services stack's roles (Step 3)"
  if [[ "$STACK_OK" == true ]]; then
    local desk senior none function
    desk="$(role_of DeskUnderwriterRole)" senior="$(role_of SeniorUnderwriterRole)" none="$(role_of NoPermissionRole)"
    info "deployer (DeployerPrincipalArn) $DEPLOYER_ARN"
    check_trust DeskUnderwriterRole "$desk" true
    check_trust SeniorUnderwriterRole "$senior" true
    check_trust NoPermissionRole "$none" false
    if [[ -n "$none" ]] && [[ "$(aws iam list-role-policies --role-name "${none##*/}" --query 'length(PolicyNames)' --output text 2>/dev/null)" == 0 ]] &&
      [[ "$(aws iam list-attached-role-policies --role-name "${none##*/}" --query 'length(AttachedPolicies)' --output text 2>/dev/null)" == 0 ]]; then
      pass "NoPermissionRole has no policy, inline or attached: the gate check signs with an identity that may do nothing"
    else
      fail "NoPermissionRole has a policy, or couldn't be read"
    fi
    for role in "$desk" "$senior"; do
      [[ -n "$role" ]] || continue
      expect_decision allowed "${role##*/}" "$role" execute-api:Invoke "$(api_arn los "POST/v1/applications/$PROBE_APPLICATION/decision")" \
        "UnderwriterInvokePolicy: a person's decision"
      expect_decision implicitDeny "${role##*/}" "$role" execute-api:Invoke "$(api_arn los "POST/v1/applications/$PROBE_APPLICATION/recommendation")" \
        "the agent's route"
    done
    for function in BureauFunctionRole LoanSystemFunctionRole; do
      role="$(role_of "$function")"
      expect_decision implicitDeny "$function" "${role:-(none)}" execute-api:Invoke "$(api_arn los "POST/v1/applications/$PROBE_APPLICATION/decision")" \
        "a function calls no API"
      validate_role_policies "$function" "${role:-(none)}"
    done
    expect_decision implicitDeny BureauFunctionRole "$(role_of BureauFunctionRole)" dynamodb:GetItem \
      "arn:aws:dynamodb:$AWS_REGION:$CALLER_ACCOUNT:table/$(stack_resource LoanSystemTable)" "the bureau reads only its own table"
    expect_decision implicitDeny LoanSystemFunctionRole "$(role_of LoanSystemFunctionRole)" dynamodb:PutItem \
      "arn:aws:dynamodb:$AWS_REGION:$CALLER_ACCOUNT:table/$(stack_resource BureauTable)" "the loan system only reads the bureau's table"
    validate_resource_policies
  else
    skip "the services stack's roles and resource policies: no stack $SERVICES_STACK yet (Step 3: scripts/03_services.sh deploy)"
  fi

  step "IAM Access Analyzer on the sample's IAM files (IDENTITY_POLICY)"
  for file in "$SAMPLE_DIR/iam/runtime-deny.json" iam/runtime-own-resources.json agentcore/credit-apis-policy.json; do
    [[ -f "$file" ]] || {
      [[ "$file" == "$SAMPLE_DIR"/* ]] && fail "$file is missing"
      continue
    }
    if found="$(validate_policy_file "$file")"; then
      pass "${file#"$SAMPLE_DIR"/}: no error or security warning" "$found"
    else
      fail "${file#"$SAMPLE_DIR"/}: an error or a security warning, or the call failed" "$found"
    fi
  done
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

# function_log_lines <start ms> <end ms>: the services stack's function log groups, each with how many
# lines it got in that window. Counts only.
function_log_lines() {
  local group count
  for group in $(aws cloudformation list-stack-resources --stack-name "$SERVICES_STACK" --output json 2>/dev/null </dev/null |
    jq -r '.StackResourceSummaries[]? | select(.ResourceType == "AWS::Logs::LogGroup") | .PhysicalResourceId // empty'); do
    count="$(aws logs filter-log-events --log-group-name "$group" --start-time "$1" --end-time "$2" --output json 2>/dev/null </dev/null |
      jq '.events | length' || echo '?')"
    printf '%s: %s lines; ' "$group" "$count"
  done
}

verify_practices() {
  load_deployment
  load_services
  DEPLOYED=true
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

  step "P1. Keep every role least-privilege (the iam checks)"
  before_pass="$PASSED" before_fail="$FAILED"
  iam_checks
  note "P1: iam, $((PASSED - before_pass)) passed, $((FAILED - before_fail)) failed: the execution role signs no API request (GuardNoDirectApiCalls), and the gateway's role may call its exact routes only"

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
  note "P3.1: each permit beyond the default deny, in the policy that box loads from your profile" \
    "$(policy_permits | head -n 40)"
  if compgen -G "$(run_file 'verify-')*/*.decisions.tsv" >/dev/null || compgen -G "$(run_file 'tools-')*/*.decisions.tsv" >/dev/null; then
    note "P3.2: Box's refusals in the saved probe runs of 05_verify.sh, by the kind of rule" \
      "$(cat "$(run_file '')"{verify,tools}-*/*.decisions.tsv 2>/dev/null | awk -F'\t' '$1 == "deny" {print ($5 == "<default-deny>" ? "by the default deny" : "by a forbid rule")}' |
        sort | uniq -c | awk '{n = $1; $1 = ""; printf "%s%s%s", sep, n, $0; sep = ", "} END {if (!NR) printf "no refusals"}')"
  else
    skip "P3.2: no saved probe run (05_verify.sh local or cloud)"
  fi

  step "P4. Know what still holds if the agent escapes"
  check_build_log
  check_targets
  # The agent's own environment (the self-test, when the probes are on) and the runtime's variables.
  local env_scan agent_keys="not checked (SAMPLE_PROBES is off)" providers scan
  env_scan="$(gateway_log_counts <(jq '.environmentVariables // {}' <<<"$RUNTIME_DESC"))"
  if [[ "$probes_on" == true ]]; then
    SELFTEST="$dir/selftest.json"
    read -r _ _ rc <<<"$(invoke_runtime "$session" '{"selftest": "environment"}' "$SELFTEST")"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc: $(head -c 300 "$SELFTEST.invoke.err")"
    agent_keys="$(jq -r '.selftest.environment.secrets | to_entries | map("\(.key): \(.value)") | join(", ")' "$SELFTEST" 2>/dev/null || echo '?')"
  fi
  scan="runtime variables: $(jq -r '"\(.items) values; named like a credential: \(.named | join(", ") | if . == "" then "none" else . end)"' <<<"$env_scan")"
  if jq -e '.named == []' <<<"$env_scan" >/dev/null && [[ "$agent_keys" != *"set ("* ]]; then
    pass "P4.2: no credential in the runtime's variables or the agent's environment" "the agent's AWS keys: $agent_keys; $scan"
  else
    fail "P4.2: a credential may be in the runtime" "the agent's AWS keys: $agent_keys; $scan"
  fi
  providers="$( {
    aws bedrock-agentcore-control list-api-key-credential-providers --output json 2>/dev/null </dev/null || echo '{}'
    aws bedrock-agentcore-control list-oauth2-credential-providers --output json 2>/dev/null </dev/null || echo '{}'
  } | jq -rs --arg prefix "${PROJECT_NAME}_${DEPLOY_TARGET}_" '[.[] | (.credentialProviders // [])[] | .name | select(startswith($prefix))] | join(", ")')"
  if [[ -z "$providers" ]]; then
    pass "P4.3: no AgentCore Identity credential provider for this project: the bureau and the loan system take IAM signatures, so no key or token exists to leak"
  else
    fail "P4.3: AgentCore Identity holds credential providers of this project" "$providers"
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
    # The self-test (the refusals that the deny query looks for), then the bureau's B-probes.
    out="$dir/probe.json"
    read -r start _ rc <<<"$(invoke_runtime "$session" '{"selftest": "all"}' "$dir/probe-selftest.json")"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc: $(head -c 300 "$dir/probe-selftest.json.invoke.err")"
    read -r _ end rc <<<"$(invoke_runtime "$session" '{"probe": "selftest"}' "$out")"
    [[ "$rc" == 0 ]] || warn "invoke-agent-runtime exited $rc: $(head -c 300 "$out.invoke.err")"
    info "P6.1: the probe session (${session:0:8}...), then the verdict query and the deny query on its window"
    check_queries "$start"
    check_gateway_logs "$start" "/sample/v1/reports/$PROBE_APPLICATION/dispute"
    if [[ "$STACK_OK" == true ]]; then
      note "P6.2: the functions' lines in the probe window, counts only (one line per request that reaches a function; none for a request that Box, IAM or a resource policy refused)" \
        "$(function_log_lines "$start" "$((end + 60000))")"
    fi
  fi
  local detector status
  detector="$(aws guardduty list-detectors --query 'DetectorIds[0]' --output text 2>/dev/null || true)"
  if [[ -z "$detector" || "$detector" == None ]]; then
    note "P6.3: no GuardDuty detector in $AWS_REGION, so GuardDuty AI Protection is off"
  else
    status="$(aws guardduty get-detector --detector-id "$detector" --query "Features[?Name=='AI_PROTECTION'].Status | [0]" --output text 2>/dev/null || echo '?')"
    note "P6.3: GuardDuty AI Protection is $status in $AWS_REGION" "in its findings, look for the gateway's role, ${GATEWAY_ROLE##*/}: it makes the model and API calls"
  fi
  if [[ "$mode" == VPC ]]; then
    report_matches < <(vpc_checks "$dir" | grep -E '^(PASS|FAIL).P6\.')
  else
    note "P6.4: no VPC, so no VPC flow logs"
  fi
  note "P6.5: the loan system is the record of recommendations and decisions; this sample has no API access logs, so a request that IAM, a resource policy, a validator or throttling refuses leaves no record"
  note "If something looks wrong, cut access first: docs/how-box-decides.md, \"Cut access first\""
  info "descriptions read for these checks: $dir"
}

# --- Part 2's modes ------------------------------------------------------------------------------
# tools local|cloud: the mode's suites of expectations.tsv, after 03_services.sh reset: Part 1's, files,
# commands, requests and tools in one Box; each review suite and new_box in a new Box (02_dev.sh restart,
# or a new Runtime session); same_box in another session of review_limit's Box. Then the services' own
# records (08_decide.sh's los_effects). --suite runs only those suites, in the running dev Box; --keep
# skips new_box, so dev keeps review_injection's Box. decide: 08_decide.sh's checks of README Step 8's
# layer 3 and of the trail, then layer 2 with the IAM policy simulator.
NEW_BOX_SUITES=" review_limit review_decline review_approve review_injection new_box "
# tools_box <local|cloud> <folder> <session> <Box number> [suite...]: the end of one Box: on Runtime, runs
# its suites in that session; under dev, saves the Box's records for 08_decide.sh show --trail.
tools_box() {
  if [[ "$1" == cloud && $# -gt 4 ]]; then
    run_cloud_suites "$3" "$2" "${@:5}"
  elif [[ "$1" == local ]] && "$SAMPLE_DIR/scripts/02_dev.sh" decisions >/dev/null 2>&1; then
    cp "$(run_file dev-records.jsonl)" "$2/box$4.records.jsonl"
  fi
}
verify_tools() {
  local where="${1:-}" place keep=false suite session out since review="" box=1 usage="usage: 05_verify.sh tools local|cloud [--keep] [--suite <suite>...]"
  local -a only=() batch=()
  [[ "$where" == local || "$where" == cloud ]] || die "$usage"
  place="${where/local/dev}" # expectations.tsv's place: dev or cloud
  shift
  while (($# > 0)); do
    case "$1" in
      --keep) keep=true ;;
      --suite) [[ $# -ge 2 && "$where" == local ]] || die "$usage (--suite runs in the running dev Box)"; only+=("$2"); shift ;;
      *) die "$usage" ;;
    esac
    shift
  done
  tools_enabled || die "Part 2 isn't in the project: run scripts/06_add_tools.sh, then 02_dev.sh restart or 04_deploy.sh"
  # shellcheck source=08_decide.sh
  source "$SAMPLE_DIR/scripts/08_decide.sh"
  out="$(run_file "tools-$where")" YOUR_ROLE="$(caller_name)"
  mkdir -p "$out"
  if [[ "$where" == cloud ]]; then
    load_deployment
    RESOLVED_PROFILE="$RUNTIME_PROFILE"
    step "Part 2 in what build generated for AgentCore Runtime (R0)"
    check_runtime_profile "R0: the Runtime profile"
  else
    [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:$DEV_PORT/ping" || true)" == 200 ]] ||
      die "the dev agent doesn't answer on port $DEV_PORT: run scripts/02_dev.sh up"
    step "The profile you own (S1, S2)"
    script_checks_local
  fi
  EXPECTATIONS="$(render_expectations "$place")"
  check_expected_rules "$place"
  for suite in ${only[@]+"${only[@]}"}; do # the reader's loop, in the running Box, which keeps its history
    tsv_suites dev | grep -qxF "$suite" || die "no suite '$suite' in expectations.tsv: use one of $(tsv_suites dev | tr '\n' ' ')"
    run_local_suite "$suite" "$(new_session_id)" "$out"
  done
  ((${#only[@]} == 0)) || return 0
  los_reset_before_tools
  since="$(date +%s)" session="$(new_session_id)"
  [[ "$where" == cloud ]] || "$SAMPLE_DIR/scripts/02_dev.sh" restart
  for suite in $(tsv_suites "$place"); do
    if [[ "$NEW_BOX_SUITES" == *" $suite "* ]]; then
      if [[ "$suite" == new_box && "$keep" == true ]]; then
        skip "new_box: --keep keeps review_injection's Box, so there's no new Box to try" && continue
      fi
      tools_box "$where" "$out" "$session" "$box" ${batch[@]+"${batch[@]}"}
      batch=() session="$(new_session_id)" box=$((box + 1))
      [[ "$where" == cloud ]] || "$SAMPLE_DIR/scripts/02_dev.sh" restart
    fi
    [[ "$suite" != review_limit ]] || review="$session"
    if [[ "$where" == cloud ]]; then
      batch+=("$suite")
    else
      run_local_suite "$suite" "$([[ "$suite" == same_box ]] && new_session_id || echo "$session")" "$out"
    fi
  done
  tools_box "$where" "$out" "$session" "$box" ${batch[@]+"${batch[@]}"}
  los_effects "$place" "$since" "$review" "$([[ "$where" == cloud ]] && echo "$GATEWAY_ROLE_NAME" || echo "$YOUR_ROLE")"
  info "responses, decisions and each Box's records: $out"
}
verify_decide() {
  local route
  tools_enabled || die "Part 2 isn't in the project: run scripts/06_add_tools.sh first"
  require_aws
  # shellcheck source=08_decide.sh
  source "$SAMPLE_DIR/scripts/08_decide.sh"
  decide_checks
  step "Layer 2: the Box gateway's role may not call the decision route (IAM policy simulator)"
  if ! aws cloudformation describe-stacks --stack-name "$STACK_NAME" >/dev/null 2>&1 </dev/null; then
    skip "layer 2: nothing is deployed yet (Step 4). Under dev your identity signs, and layer 3's resource policy refuses it"
    return
  fi
  load_deployment
  load_services
  local -a names=()
  local p has_review=false
  read -r -a names <<<"$(aws iam list-role-policies --role-name "${GATEWAY_ROLE##*/}" --query PolicyNames --output text </dev/null || true)"
  for p in ${names[@]+"${names[@]}"}; do
    if aws iam get-role-policy --role-name "${GATEWAY_ROLE##*/}" --policy-name "$p" --query PolicyDocument --output json </dev/null |
      jq -e 'any(.Statement[]?; .Sid == "LoanSystemReviewCalls")' >/dev/null; then
      has_review=true
      break
    fi
  done
  for route in decision:explicitDeny recommendation:allowed; do
    if [[ "$route" == recommendation:* && "$has_review" != true ]]; then
      skip "gateway role: LoanSystemReviewCalls isn't deployed yet: scripts/04_deploy.sh attaches Part 2's grant"; continue
    fi
    expect_decision "${route#*:}" "gateway role" "$GATEWAY_ROLE" execute-api:Invoke "$(api_arn los "POST/v1/applications/APP-1002/${route%%:*}")" \
      "NeverFinalDecisions denies the decision route (Box refuses the request first, so it doesn't show live); LoanSystemReviewCalls allows recommendations"
  done
}

case "$MODE" in
  local) verify_local ;;
  cloud) verify_cloud ;;
  iam) verify_iam ;;
  practices) verify_practices ;;
  tools) verify_tools "${@:2}" ;;
  decide) verify_decide ;;
  *) die "usage: 05_verify.sh local|services|cloud|iam|practices (Part 2: tools local|cloud [--keep] [--suite <suite>...], decide)" ;;
esac
summary
