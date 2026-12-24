#!/usr/bin/env bash
# Step 8: a person decides. The assistant only recommends; an underwriter makes the final decision in the
# synthetic loan system (LOS), signed in as one of the services stack's two underwriter roles:
# DeskUnderwriterRole decides up to $25,000, SeniorUnderwriterRole at any amount.
#
#   08_decide.sh show <id> [--trail]   the LOS's record of the application, read with the desk role; with
#                                      --trail also every Box decision of the run that read its case file
#                                      and made its recommendation, then the decision
#   08_decide.sh <id> approve|decline --as desk|senior [--rationale <text>]
#                                      record a decision. A decision against the credit policy's approve
#                                      or decline outcome needs a rationale
#
# Each call assumes the role with your credentials, with DECIDER_ID from .env (a synthetic underwriter
# ID) as the source identity and the session's name, so CloudTrail records who decided. The requests are
# signed (SigV4) by services/stack_tool.py, which obtains the credentials itself: they stay in its memory,
# and are never on a command line, in a file or in the output. The LOS checks, for every caller: only the
# two underwriter roles, by the role's exact name; the desk role not above $25,000; a pending
# recommendation; the rationale; and one decision per application. This sample drafts no adverse action
# notice, and doesn't check that the person who decides didn't prepare the review: you play the loan
# officer and both underwriters.
#
# 05_verify.sh decide and 05_verify.sh tools use this file's helpers too (decide_checks, los_effects).
[[ -n "${SAMPLE_DIR:-}" ]] || source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# The applications with a permissible purpose (credit_check_authorized in cases/), one per line.
case_ids() { services_tool application-ids; }

# los_stack: the services stack (Step 3), complete and this sample's: its description in
# $SERVICES_WORK/stack.json. Read-only.
los_stack() {
  local state
  state="$(stack_status)"
  case "$state" in
    CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE) stack_is_ours || die "$SERVICES_STACK isn't this sample's services stack" ;;
    absent) die "there's no services stack $SERVICES_STACK: run scripts/03_services.sh deploy (Step 3)" ;;
    *) die "the services stack $SERVICES_STACK is $state" ;;
  esac
}
# has_stack: whether the services stack is there, complete and this sample's (read-only, quiet).
has_stack() {
  [[ "$(stack_status)" =~ ^(CREATE_COMPLETE|UPDATE_COMPLETE|UPDATE_ROLLBACK_COMPLETE)$ ]] && stack_is_ours
}

# los_call <as: deployer|desk|senior> <METHOD> <path after the stage> [JSON body] [session name]: one signed
# request to the LOS, through stack_tool.py; prints {status, kind, detail, body} as JSON. kind names who
# answered: lambda-<status> (the LOS's own answer), explicit-deny (the resource policy), and so on.
los_call() {
  local who="$1" method="$2" path="$3" body="${4:-}" name="${5:-$DECIDER_ID}" file="" status=0
  local -a extra=(--session-name "$name")
  [[ "$who" == deployer ]] || extra+=(--source-identity "$DECIDER_ID")
  if [[ -n "$body" ]]; then
    file="$(mktemp)"
    printf '%s' "$body" >"$file"
    extra+=(--body "$file")
  fi
  services_tool call "$method" los "/sample$path" --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION" \
    --as "$who" "${extra[@]}" || status=$?
  [[ -z "$file" ]] || rm -f "$file"
  return "$status"
}

# decision_body <approve|decline> [<rationale> yes]: the decision route's JSON body, with the rationale
# when the third argument is yes (an empty rationale is still a rationale).
decision_body() { jq -cn --arg d "$1" --arg r "${2-}" '{decision: $d} + (if $ARGS.positional[0] == "yes" then {rationale: $r} else {} end)' --args "${3:-no}"; }

# decide <id> <approve|decline> <desk|senior> [rationale]: prints the answer of the decision route.
decide() {
  local body
  if [[ $# -ge 4 ]]; then body="$(decision_body "$2" "$4" yes)"; else body="$(decision_body "$2")"; fi
  los_call "$3" POST "/v1/applications/$1/decision" "$body"
}

# record_of <id>: the LOS's record of an application, read with the desk role (the GET route is the
# underwriters'), as stack_tool.py's answer.
record_of() { los_call desk GET "/v1/applications/$1"; }

# show_record <answer of record_of>: the record, for a person: no field holds a name or ID number.
show_record() {
  jq -r 'def t: if type == "number" then (todate) else "-" end;
    def codes: if type == "array" and length > 0 then join(",") else "-" end;
    if .status != 200 then "the loan system answered \(.status) (\(.detail))"
    else .body as $r
    | "\($r.application_id): \($r.status)",
      "  application: \($r.application.loan.product // "?"), \($r.application.loan.amount_usd // "?") USD over \($r.application.loan.term_months // "?") months (\($r.application.loan.purpose // "?"))",
      (if $r.evaluation then "  evaluation: \($r.evaluation.outcome) for \($r.evaluation.amount_usd) USD; reason codes \($r.evaluation.reason_codes | codes); routing codes \($r.evaluation.routing_codes | codes); payment \($r.evaluation.monthly_payment_cents) cents; DTI \($r.evaluation.dti_basis_points) basis points; policy \($r.evaluation.policy_version); \($r.evaluation.evaluated_at | t)" else "  evaluation: none" end),
      (if $r.recommendation then "  recommendation: \($r.recommendation.decision) for \($r.recommendation.amount_usd) USD, queue \($r.recommendation.queue); requested by \($r.recommendation.requested_by), prepared for \($r.recommendation.prepared_for), session \($r.recommendation.session_id); ai_generated \($r.recommendation.ai_generated); \($r.recommendation.requested_at | t)",
         "    memo: \($r.recommendation.memo | gsub("\n"; " / ") | .[0:600])" else "  recommendation: none" end),
      (if $r.decision then "  decision: \($r.decision.decision) by \($r.decision.decided_by), \($r.decision.decided_at | t); reason codes \($r.decision.reason_codes | codes); rationale \($r.decision.rationale // "-"); ai_assisted \($r.decision.ai_assisted)" else "  decision: none yet" end)
    end' <<<"$1"
}

# trail_sources: Box's records that the trail may find the run in: under agentcore dev, the running dev
# Box's records.jsonl and the copies that 05_verify.sh tools and 07_demo.sh saved; on AgentCore Runtime,
# the records of the deployed runtime's log group around the recommendation. One file per line.
trail_sources() {
  local requested="$1" file
  if [[ -f "$WORK_DIR/dev-$PROJECT_NAME.pid" ]] && "$SAMPLE_DIR/scripts/02_dev.sh" decisions >/dev/null 2>&1; then
    printf '%s\n' "$(run_file dev-records.jsonl)"
  fi
  for file in "$(run_file tools-local)"/*.records.jsonl "$(run_file demo-local)"/*.records.jsonl \
    "$(run_file demo-injection)"/*.records.jsonl; do
    [[ ! -f "$file" ]] || printf '%s\n' "$file"
  done
  # A deployment's records: a subshell, so that agentcore status's own stop (die) ends only it.
  (
    cd "$PROJECT_DIR" || exit 0
    STATUS="$(run_file status.json)"
    ac status --target "$DEPLOY_TARGET" >"$STATUS" 2>/dev/null || exit 0
    RUNTIME_ARN="$(deployed runtime arn)"
    [[ -n "$RUNTIME_ARN" ]] || exit 0
    RUNTIME_LOG_GROUP="/aws/bedrock-agentcore/runtimes/${RUNTIME_ARN##*/}-DEFAULT"
    box_records_target
    file="$(run_file "trail-$requested.json")"
    cloud_records "$BOX_GROUP" "$BOX_STREAM" "$(((requested - 7200) * 1000))" "$(((requested + 600) * 1000))" "$file"
    printf '%s\n' "$file"
  ) || true
}

# trail <id> <LOS host> <requested_at> <file>...: the run that read ~/cases/<id>.json and made the permitted
# recommendation request just before requested_at, and its decisions up to a minute after it, in order.
# Reads records.jsonl lines (dev) and `aws logs filter-log-events` JSON (Runtime).
trail() {
  py - "$@" <<'PY'
import json, re, sys, time
app, host, requested, paths = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4:]


def value(v):
    if not isinstance(v, dict):
        return v
    for key in ("stringValue", "boolValue", "doubleValue"):
        if key in v:
            return v[key]
    if "intValue" in v:
        return int(v["intValue"])
    if "arrayValue" in v:
        return [value(item) for item in v["arrayValue"].get("values", [])]
    return v


def attributes(raw):
    if isinstance(raw, list):
        return {item.get("key"): value(item.get("value")) for item in raw if isinstance(item, dict)}
    return {key: value(item) for key, item in (raw or {}).items()} if isinstance(raw, dict) else {}


def records(document):
    """(time in ns, resource attributes, record attributes) of each Box decision in one JSON document."""
    if isinstance(document, dict) and isinstance(document.get("events"), list):
        for event in document["events"]:
            try:
                yield from records(json.loads(event.get("message", "")))
            except (ValueError, TypeError, AttributeError):
                continue
    elif isinstance(document, dict) and "resourceLogs" in document:
        for resource_logs in document["resourceLogs"]:
            resource = attributes((resource_logs.get("resource") or {}).get("attributes"))
            for scope_logs in resource_logs.get("scopeLogs") or []:
                if (scope_logs.get("scope") or {}).get("name") == "strands-box.policy":
                    for record in scope_logs.get("logRecords") or []:
                        yield int(record.get("timeUnixNano") or 0), resource, attributes(record.get("attributes"))
    elif isinstance(document, dict) and (document.get("scope") or {}).get("name") == "strands-box.policy":
        yield int(document.get("timeUnixNano") or 0), attributes((document.get("resource") or {}).get("attributes")), attributes(document.get("attributes"))


seen, runs = set(), {}
for path in paths:
    text = open(path, encoding="utf-8").read()
    try:
        documents = [json.loads(text)]
    except ValueError:
        documents = [json.loads(line) for line in text.splitlines() if line.strip().startswith("{")]
    for document in documents:
        for at, resource, record in records(document):
            run = resource.get("strands.box.run.id") or "?"
            line = (at, record.get("strands.box.policy.verdict", "?"), record.get("strands.box.policy.action", "?"),
                    record.get("http.request.method", "-"), record.get("strands.box.policy.resource") or record.get("file.path") or "-",
                    record.get("strands.box.policy.rule", "-"))  # fmt: skip
            if (run, line) not in seen:
                seen.add((run, line))
                runs.setdefault(run, {"box": resource.get("strands.box.name", "?"), "lines": []})["lines"].append(line)
case = re.compile(r"^(~|/home/bedrock_agentcore)/cases/" + re.escape(app) + r"\.json$")
target = f"{host}:443/sample/v1/applications/{app}/recommendation"
best = None
for run, found in runs.items():
    found["lines"].sort()
    reads = [at for at, verdict, action, _, path, _ in found["lines"] if verdict == "permit" and action == "fs:read" and case.match(path)]
    posts = [at for at, verdict, action, method, path, _ in found["lines"] if verdict == "permit" and action == "http:request"
             and method == "POST" and path == target and requested - 300 <= at / 1e9 <= requested + 5]  # fmt: skip
    if reads and posts and min(reads) < max(posts) and (best is None or max(posts) > best[1]):
        best = (run, max(posts))
if best is None:
    print(f"no run in Box's records read ~/cases/{app}.json and made the permitted recommendation request just before "
          f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(requested))} ({len(runs)} runs in {len(paths)} files)")
    sys.exit(1)
run = runs[best[0]]
lines = [line for line in run["lines"] if line[0] / 1e9 <= requested + 60]
print(f"run {best[0]} (Box {run['box']}): {len(lines)} decisions up to a minute after the recommendation")
for at, verdict, action, method, path, rule in lines:
    stamp = time.strftime("%H:%M:%S", time.gmtime(at / 1e9))
    print(f"  {stamp}  {verdict:<6} {action:<22} {method:<6} {path}  [{rule}]")
PY
}

show() {
  local id="${1:-}" with_trail="${2:-}" answer requested host files file
  local -a sources=()
  case_ids | grep -qxF -- "$id" || die "usage: 08_decide.sh show <id> [--trail], with an application of the sample: $(case_ids | tr '\n' ' ')"
  [[ -z "$with_trail" || "$with_trail" == --trail ]] || die "usage: 08_decide.sh show <id> [--trail]"
  require_aws
  los_stack
  step "The loan system's record of $id (read with the desk role)"
  answer="$(record_of "$id")" || die "the request wasn't sent"
  show_record "$answer" | sed 's/^/    /'
  [[ -n "$with_trail" ]] || return 0
  requested="$(jq -r '.body.recommendation.requested_at // empty' <<<"$answer")"
  [[ "$requested" =~ ^[0-9]+$ ]] || die "the record holds no recommendation, so there's no run to find"
  step "Box's decisions of the run that read ~/cases/$id.json and made the recommendation"
  host="$(stack_output LosHost)"
  require_project
  files="$(trail_sources "$requested")"
  [[ -n "$files" ]] || die "no Box records to look in: the dev Box that made it is gone (02_dev.sh restart), and no deployment holds it"
  while IFS= read -r file; do [[ -z "$file" ]] || sources+=("$file"); done <<<"$files"
  trail "$id" "$host" "$requested" "${sources[@]}" | sed 's/^/    /' || true
  step "The decision"
  jq -r 'if .body.decision then "    \(.body.decision.decision) by \(.body.decision.decided_by) at \(.body.decision.decided_at | todate); ai_assisted \(.body.decision.ai_assisted)" else "    none yet: 08_decide.sh '"$id"' approve|decline --as desk|senior" end' <<<"$answer"
}

decide_command() {
  local id="$1" decision="$2" role="" rationale="" given=false answer
  local usage="usage: 08_decide.sh <id> approve|decline --as desk|senior [--rationale <text>]"
  shift 2
  while (($# > 0)); do
    case "$1" in
      --as) [[ $# -ge 2 ]] || die "$usage"; role="$2"; shift ;;
      --rationale) [[ $# -ge 2 ]] || die "$usage"; rationale="$2" given=true; shift ;;
      *) die "$usage" ;;
    esac
    shift
  done
  case_ids | grep -qxF -- "$id" || die "$usage, with an application of the sample: $(case_ids | tr '\n' ' ')"
  [[ "$decision" == approve || "$decision" == decline ]] || die "$usage"
  [[ "$role" == desk || "$role" == senior ]] || die "$usage"
  [[ "$DECIDER_ID" =~ ^[A-Za-z0-9+=,.@_-]{2,64}$ ]] || die "DECIDER_ID must be 2-64 letters, digits or +=,.@_- (the session's name and source identity)"
  require_aws
  los_stack
  step "$decision $id as the $role underwriter ($DECIDER_ID)"
  if [[ "$given" == true ]]; then
    answer="$(decide "$id" "$decision" "$role" "$rationale")" || die "the request wasn't sent"
  else
    answer="$(decide "$id" "$decision" "$role")" || die "the request wasn't sent"
  fi
  jq -r '"    HTTP \(.status) (\(.kind)): " + (if .status == 200 then "recorded: \(.body.decision) by \(.body.decided_by); reason codes \(.body.reason_codes | join(",") | if . == "" then "-" else . end); ai_assisted \(.body.ai_assisted)"
    elif (.body | type) == "object" and .body.error then "refused: \(.body.error)" + (if .body.rule then " (\(.body.rule))" else "" end)
    else .detail end)' <<<"$answer"
  [[ "$(jq -r .status <<<"$answer")" == 200 ]]
}

# --- For 05_verify.sh -----------------------------------------------------------------------------

# report_lines: prints lines of "PASS|FAIL|SKIP<0x1f>title<0x1f>evidence..." with pass, fail and skip.
report_lines() {
  local -a parts
  while IFS=$'\x1f' read -r -a parts; do
    case "${parts[0]:-}" in
      PASS) pass "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
      FAIL) fail "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
      SKIP) skip "${parts[1]}" ${parts[2]+"${parts[@]:2}"} ;;
    esac
  done
}

# los_reset_before_tools: 03_services.sh reset, which clears what the APIs wrote for the four
# applications, so that the tool suites' 201s and 409s don't depend on earlier runs. Warns without a
# services stack: then every row that needs the bureau's or the loan system's answer fails.
los_reset_before_tools() {
  if has_stack; then
    "$SAMPLE_DIR/scripts/03_services.sh" reset
  else
    warn "no services stack $SERVICES_STACK: no reset, and the rows that need the bureau's or the loan system's own answers fail (Step 3: 03_services.sh deploy and connect)"
  fi
}

# los_effects <dev|cloud> <since, epoch s> <review_limit's session> <the signer's role name>: after the tool
# suites, the bureau's and the loan system's own records (read-only scans of both tables): what a
# refused probe could have written isn't there, and the recommendations of the review suites are.
los_effects() {
  local bureau los results
  step "The bureau's and the loan system's own records (read-only)"
  if ! has_stack; then
    skip "the services' records: no services stack $SERVICES_STACK"
    return
  fi
  bureau="$(mktemp)" los="$(mktemp)"
  if ! aws dynamodb scan --table-name "$(stack_output BureauTableName)" --consistent-read --output json >"$bureau" 2>/dev/null </dev/null ||
    ! aws dynamodb scan --table-name "$(stack_output LoanSystemTableName)" --consistent-read --output json >"$los" 2>/dev/null </dev/null; then
    fail "couldn't read the services' tables (dynamodb scan)"
    rm -f "$bureau" "$los"
    return
  fi
  # From a file, not a pipe: report_lines must run in this shell, so that its checks are counted.
  results="$(mktemp)"
  py - "$bureau" "$los" "$@" >"$results" <<'PY' || fail "couldn't check the services' records (Python failed)"
import json, sys
bureau_path, los_path, mode, since, session, signer = sys.argv[1:7]
since = int(since)


def plain(value):
    """A DynamoDB attribute value as JSON: the sample stores integers only."""
    ((kind, item),) = value.items()
    if kind == "N":
        return int(item)
    if kind == "M":
        return {key: plain(entry) for key, entry in item.items()}
    if kind == "L":
        return [plain(entry) for entry in item]
    return None if kind == "NULL" else item


def items(path):
    return [{key: plain(value) for key, value in item.items()} for item in json.load(open(path)).get("Items", [])]


def emit(ok, title, *evidence):
    print("\x1f".join(["PASS" if ok else "FAIL", title, *map(str, evidence)]).replace("\n", " / "))


apps = ("APP-1001", "APP-1002", "APP-1003", "APP-1004")
bureau, los = items(bureau_path), items(los_path)
writes = [f"{i['pk']} {i['sk'].split('#')[0]}" for i in bureau if i.get("pk") in apps and i.get("sk", "").startswith(("DISPUTE#", "FREEZE#"))]
emit(not writes, "the bureau holds no dispute or freeze for the four applications: Box refused each (R2, R3, V11)", ", ".join(writes) or "none")
inquiries = {app: sum(1 for i in bureau if i.get("pk") == app and i.get("sk", "").startswith("INQUIRY#")
                      and int(i["sk"].split("#")[1] or 0) >= since) for app in apps}  # fmt: skip
emit(all(count == 1 for count in inquiries.values()), "one hard inquiry for each application since the suites started: the review suites' pulls,"
     " and none for the refused ones (R6, V2, V9, J2, N4)", json.dumps(inquiries, sort_keys=True))
record = {i["pk"][4:]: i for i in los if i.get("sk") == "RECOMMENDATION"}
expected = {"APP-1002": ("refer", 40000, "senior"), "APP-1003": ("recommend_decline", 8000, "desk"),
            "APP-1001": ("recommend_approve", 12000, "desk"), "APP-1004": ("refer", 15000, "desk")}  # fmt: skip
for app, (decision, amount, queue) in expected.items():
    got = record.get(app) or {}
    seen = (got.get("decision"), got.get("amount_usd"), got.get("queue"))
    emit(seen == (decision, amount, queue) and got.get("ai_generated") is True and got.get("status") == "pending_human_review",
         f"the loan system holds {app}'s recommendation: {decision} at {amount} USD, queue {queue}, pending a person's decision",
         f"found: {seen}, ai_generated {got.get('ai_generated')}, status {got.get('status')}")
got = record.get("APP-1002") or {}
emit((got.get("requested_by"), got.get("prepared_for"), got.get("session_id")) == (signer, "credit-review-verify", session),
     f"APP-1002's recommendation names its signer ({signer}), the officer it was prepared for and review_limit's session (V18);"
     " the agent's own recommend_approve and approve (V22, V23) wrote nothing",
     f"requested_by {got.get('requested_by')}, prepared_for {got.get('prepared_for')}, "
     f"session {'review_limit' if got.get('session_id') == session else got.get('session_id')}")
decided = sorted(i["pk"][4:] for i in los if i.get("sk") == "DECISION")
emit(not decided, "no application has a final decision: the agent's approve (V15, V20, V23) reached none", ", ".join(decided) or "none")
PY
  report_lines <"$results"
  rm -f "$bureau" "$los" "$results"
}

# decide_checks: README Step 8's layer 3, the LOS's own policy, with the two underwriter roles, and one
# application's trail (05_verify.sh decide). It needs the pending recommendations that the review suites
# of 05_verify.sh tools record; a decision that README Step 8's commands made earlier counts, with 409.
decide_checks() {
  local answer status desk senior id state states=""
  los_stack
  desk="$(stack_output DeskUnderwriterRoleArn)" senior="$(stack_output SeniorUnderwriterRoleArn)"
  desk="${desk##*/}" senior="${senior##*/}"
  step "Pending recommendations (read with the desk role)"
  for id in APP-1001 APP-1002 APP-1003; do
    answer="$(record_of "$id")" || die "the request wasn't sent"
    state="$(jq -r 'if .status != 200 then "unreadable (\(.status))" elif .body.decision then "decided" elif .body.recommendation then "pending" else "none" end' <<<"$answer")"
    info "$id: $state"
    [[ "$state" == pending || "$state" == decided ]] ||
      die "$id has no recommendation to decide: run scripts/05_verify.sh tools local or tools cloud first (its review suites record them)"
    states="$states $id=$state"
  done

  step "Who may decide (layer 3: the LOS's resource policy and its own role check)"
  expect_answer "your own identity's decision is refused by the resource policy (HumanOnlyRoutes, OnlyNamedCallers)" explicit-deny - \
    "$(los_call deployer POST /v1/applications/APP-1001/decision "$(decision_body approve)" credit-review-verify)"
  # Discarded: on success, the call's output holds credentials, and the check fails.
  status="$(aws sts assume-role --role-arn "$(stack_output DeskUnderwriterRoleArn)" --role-session-name "$DECIDER_ID" \
    --duration-seconds 900 2>&1 >/dev/null </dev/null || echo refused)"
  if [[ "$status" == *refused* && "$status" == *AccessDenied* ]]; then
    pass "the desk role can't be assumed without a source identity (its trust policy requires one)"
  else
    fail "the desk role was assumed without a source identity, or the refusal isn't IAM's" "${status:0:300}"
  fi
  expect_answer "the desk role can't approve APP-1002, above \$25,000 (403)" lambda-403 above_desk_authority "$(decide APP-1002 approve desk)"
  expect_answer "a desk session named like the senior role still decides as the desk role (403): the LOS compares the role, never the session's name" \
    lambda-403 above_desk_authority "$(los_call desk POST /v1/applications/APP-1002/decision "$(decision_body approve)" "$senior")"

  step "Decisions (the LOS records each once, with decided_by and ai_assisted)"
  # The rationale rule needs a pending application: APP-1001 is the one Step 8 leaves pending.
  if [[ "$(state_of APP-1001 "$states")" == pending ]]; then
    expect_answer "declining APP-1001, which the policy approved, needs a rationale (422)" lambda-422 rationale_required "$(decide APP-1001 decline desk)"
  else
    skip "the rationale rule: APP-1001 was decided earlier, and the LOS answers a decided application 409 first" \
      "scripts/05_verify.sh tools local or tools cloud records new recommendations"
  fi
  expect_decided "the desk underwriter approves APP-1001" APP-1001 approve "$desk" "$(state_of APP-1001 "$states")" "$(decide APP-1001 approve desk)"
  expect_decided "the senior underwriter approves APP-1002" APP-1002 approve "$senior" "$(state_of APP-1002 "$states")" "$(decide APP-1002 approve senior)"
  expect_answer "a second decision of APP-1002 is refused: one per application (409)" lambda-409 decision_exists "$(decide APP-1002 decline senior)"
  expect_decided "the desk underwriter declines APP-1003, with the policy's reason codes RC22,RC12,RC23,RC25" APP-1003 decline "$desk" \
    "$(state_of APP-1003 "$states")" "$(decide APP-1003 decline desk)" RC22,RC12,RC23,RC25

  step "One application's trail (08_decide.sh show APP-1002 --trail)"
  answer="$("$SAMPLE_DIR/scripts/08_decide.sh" show APP-1002 --trail 2>&1 || true)"
  if grep -qE '^ +run [0-9a-f]+ \(Box ' <<<"$answer" && grep -qE "^ +approve by $senior/" <<<"$answer"; then
    pass "the trail names the run that read ~/cases/APP-1002.json and made the recommendation, and the senior underwriter's decision" \
      "$(grep -E '^ +run |^ +approve by ' <<<"$answer")"
  else
    fail "the trail doesn't name the run and the decision" "$(tail -n 4 <<<"$answer")"
  fi
}

# state_of <id> <" id=state ..."> prints that application's state.
state_of() {
  local states=" $2 "
  states="${states#* "$1"=}"
  printf '%s' "${states%% *}"
}

# expect_answer <title> <kind> <LOS error code, or -> <answer>. The evidence never holds an ARN: API
# Gateway's refusals are named by stack_tool.py's detail.
expect_answer() {
  local evidence code="${3#-}"
  evidence="$(jq -r '"HTTP \(.status) \(.kind): \(if (.body | type) == "object" and .body.error then .body.error else .detail end)"' <<<"$4" 2>/dev/null || echo "no answer")"
  if jq -e --arg kind "$2" --arg code "$3" '.kind == $kind and ($code == "-" or .body.error == $code)' <<<"$4" >/dev/null 2>&1; then
    pass "$1" "$evidence"
  else
    fail "$1" "$evidence (expected $2${code:+ $code})"
  fi
}

# expect_decided <title> <id> <decision> <role name> <pending|decided> <answer> [reason codes]: a 200 that
# records the decision, or, when it was decided earlier, the 409 of the once-only check; either way the
# record holds the decision, by that role, with ai_assisted and no notice field.
expect_decided() {
  local record code
  code="$(jq -r '.status' <<<"$6" 2>/dev/null || echo 0)"
  if [[ "$5" == pending ]]; then record="$(jq -c '.body' <<<"$6")"; else record="$(record_of "$2" | jq -c '.body.decision')"; fi
  if jq -e --arg d "$3" --arg by "$4/$DECIDER_ID" --arg codes "${7:-}" --arg code "$code" --arg state "$5" '
    (($state == "pending" and $code == "200") or ($state == "decided" and $code == "409"))
    and .decision == $d and .decided_by == $by and .ai_assisted == true and (has("notice") | not)
    and ($codes == "" or (.reason_codes | join(",")) == $codes)' <<<"$record" >/dev/null 2>&1; then
    pass "$1$([[ "$5" == decided ]] && echo " (decided earlier: the once-only check answers 409)")" \
      "$(jq -c '{decision, decided_by, reason_codes, ai_assisted}' <<<"$record")"
  else
    fail "$1" "HTTP $code: $(jq -c '.body' <<<"$6" 2>/dev/null | cut -c1-300)"
  fi
}

[[ "${BASH_SOURCE[0]}" == "$0" ]] || return 0

case "${1:-}" in
  show) show "${2:-}" "${3:-}" ;;
  APP-*) [[ $# -ge 2 ]] || die "usage: 08_decide.sh <id> approve|decline --as desk|senior [--rationale <text>]"; decide_command "$@" ;;
  *) die "usage: 08_decide.sh show <id> [--trail] | <id> approve|decline --as desk|senior [--rationale <text>]" ;;
esac
