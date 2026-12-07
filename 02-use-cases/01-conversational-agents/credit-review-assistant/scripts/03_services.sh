#!/usr/bin/env bash
# Step 3: the synthetic credit bureau API and the synthetic loan origination system (LOS) API, gate first.
#   03_services.sh deploy          create or update the stack; check the gate (G1-G14) before any handler
#                                  code or data is behind it; then install the two handlers and load the data
#   03_services.sh check           read-only: the same checks, and the functions' code (05_verify.sh services)
#   03_services.sh connect         give the Box profile the bureau's route, its [agent.env] URL and
#                                  bureau-subscriber-only.dw, and the Box gateway's role its grant
#                                  (agentcore/credit-apis-policy.json in the gateway's additionalPolicies)
#   03_services.sh allow-gateway   name the deployed Box gateway's role in both resource policies, then
#                                  check the gate again (04_deploy.sh runs it after each deploy)
#   03_services.sh reset [APP-1001 ...]   clear what the APIs wrote and put the seeded items back
#   03_services.sh remove          take connect's entries out of the project
#   03_services.sh delete [--yes]  delete the stack (it asks you to type its name first, unless --yes, which
#                                  refuses a stack whose DeployerPrincipalArn isn't you), then check that
#                                  each of its resources is gone
#
# The stack is SERVICES_STACK (default <PROJECT_NAME>-credit-services): two Regional REST APIs with AWS_IAM on
# every method, two Lambda functions, two DynamoDB tables, two log groups, and five IAM roles: one for each
# function, the desk and senior underwriters', and NoPermissionRole (services/credit-services.yaml).
#
# Gate first, in this order:
#   1. cfn-lint on the rendered template, before anything changes in AWS (G8). Only the version that this
#      sample pins decides: 1.40.0 and older don't know two of the RestApi's properties. Without that
#      version on PATH, the script runs it with uvx, uv's tool runner;
#   2. the stack with empty tables, and in each function a stub that answers 503 and touches no data; an update
#      of an existing stack puts the stubs back first;
#   3. the checks: the stack's settings (G1-G8); every route, and the path variants that API Gateway routes to
#      it, refuses an unsigned request (403 Missing Authentication Token) and a request signed by
#      NoPermissionRole with IAM's explicit deny; your signed requests and the desk role's reach a function on
#      their routes (the positive control) and get an explicit deny on the others'; invalid bodies get the
#      request validators' 400;
#   4. only then services/bureau.py and services/loan_system.py, byte for byte, and the synthetic data. The data
#      goes in only where it isn't yet, so a second run keeps what the APIs wrote; reset puts it back.
# If an unsigned or NoPermissionRole request passes authorization, the run deletes a stack that it created
# itself (it holds no data); on a stack that was there, it puts the stubs back and stops. Any other failed
# check also puts the stubs back, and stops before the data.
#
# Who may call. The resource policies' Allow statements record who is meant to call and grant nothing alone:
# every caller needs its own identity grant (you: your IAM permissions; the Box gateway's role:
# agentcore/credit-apis-policy.json, which connect writes; the underwriter roles: UnderwriterInvokePolicy).
# Only the Deny statements limit callers. They compare ARNs, so a role deleted and created again with the same
# name passes them again, and the LOS's role-name check too. The trust boundary is your account's
# administrators: a principal of this account whose IAM policy allows lambda:InvokeFunction can invoke the
# functions directly, with a requestContext of its choosing, past all of this; one with DynamoDB permissions can
# read the tables (the header of services/credit-services.yaml says more).
#
# Every request of the checks is signed in one process by services/stack_tool.py, which obtains the
# credentials itself from the AWS CLI. Your identity must be a role or a user of this account, with IAM
# permissions to deploy the stack, to call the APIs (execute-api:Invoke), and to assume the stack's roles and
# set their source identity (sts:AssumeRole and sts:SetSourceIdentity). If your session carries a source
# identity already (from your identity provider, or an earlier role of a chain), STS keeps it: the underwriter
# roles' sessions then carry yours, not DECIDER_ID, and the checks say so.
#
# Account level: the first REST API in an account makes API Gateway create the service-linked role
# AWSServiceRoleForAPIGateway, with your credentials (iam:CreateServiceLinkedRole). delete leaves it (other
# APIs may use it) and says how to delete it.
#
# Settings (.env): DECIDER_ID, the source identity of the desk role's session in the checks;
# GATEWAY_ROLE_ARN, for deploy only: a role to name as the Box gateway's ("none" removes it, unset keeps the
# stack's; allow-gateway reads the deployed gateway's own); TLS_POLICY and ENDPOINT_ACCESS_MODE (at creation);
# LOG_RETENTION_DAYS.
source "$(dirname "$0")/common.sh"

usage="usage: 03_services.sh deploy | check | connect | allow-gateway | reset [APP-1001 ...] | remove | delete [--yes]"
COMMAND="${1:-}"
[[ $# -gt 0 ]] && shift
YES=false
case "$COMMAND" in
  deploy | check | connect | allow-gateway | remove) [[ $# -eq 0 ]] || die "$usage" ;;
  reset) ;;
  delete)
    [[ $# -eq 0 || ($# -eq 1 && "$1" == --yes) ]] || die "$usage"
    [[ $# -eq 0 ]] || YES=true
    ;;
  *) die "$usage" ;;
esac

RESPONSES="$(mktemp -d "${TMPDIR:-/tmp}/credit-services.XXXXXX")"
trap 'rm -rf "$RESPONSES"' EXIT
GATE_FAILED=0 EXPOSED=false AUTHORIZED_UNNAMED=false CREATED_NOW=false METHOD_COUNT=0
BUREAU_CODE=stub LOS_CODE=stub LINT_STATE="" LINT_DETAIL=""

preflight() {
  local tool
  for tool in aws jq; do
    command -v "$tool" >/dev/null || die "$tool is required"
  done
  { [[ -n "$PYTHON" ]] && python_is_new_enough "$PYTHON"; } || die "Python 3.11 or later is required: set PYTHON in .env"
  require_aws
  mkdir -p "$SERVICES_WORK"
  DEPLOYER_ARN="$(deployer_principal_arn)" ||
    die "couldn't read the ARN of your role or user (sts get-caller-identity, iam get-role): use the credentials of an IAM role or user"
  [[ "$(arn_account "$DEPLOYER_ARN")" == "$CALLER_ACCOUNT" ]] || die "your role's ARN isn't in account $CALLER_ACCOUNT"
}

# --- The stack ---------------------------------------------------------------------------------------------

# require_stack: the stack is complete and this sample's; loads its outputs.
require_stack() {
  local state
  state="$(stack_status)"
  case "$state" in
    CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE) ;;
    absent) die "there's no stack $SERVICES_STACK: run scripts/03_services.sh deploy" ;;
    *) die "stack $SERVICES_STACK is $state" ;;
  esac
  stack_is_ours || die "stack $SERVICES_STACK isn't this sample's: it lacks the tag $SERVICES_TAG_KEY=$SERVICES_TAG_VALUE or the API outputs"
  BUREAU_URL="$(stack_output BureauUrl)" BUREAU_HOST="$(stack_output BureauHost)" BUREAU_API="$(stack_output BureauApiId)"
  LOS_HOST="$(stack_output LosHost)" LOS_API="$(stack_output LosApiId)"
  BUREAU_TABLE="$(stack_output BureauTableName)" LOS_TABLE="$(stack_output LoanSystemTableName)"
  [[ "$(stack_parameter DeployerPrincipalArn)" == "$DEPLOYER_ARN" ]] ||
    warn "the stack names another DeployerPrincipalArn than your identity ($(principal_name "$(stack_parameter DeployerPrincipalArn)")), so its APIs and roles refuse you: run scripts/03_services.sh deploy with that identity, or deploy again with yours"
}

api_id() { if [[ "$1" == bureau ]]; then printf '%s' "$BUREAU_API"; else printf '%s' "$LOS_API"; fi; }

# check_gateway_role <ARN or "">: refuses a role that may not be named as the Box gateway's: one of another
# account, your own identity, or one of the stack's own roles (with NoPermissionRole named, the gate would
# prove less; with an underwriter role named, the gateway's Deny would refuse that role its own route).
check_gateway_role() {
  local role="$1" own
  [[ -n "$role" ]] || return 0
  [[ "$role" =~ ^arn:aws[a-z-]*:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]+$ ]] || die "the Box gateway's role $role isn't an IAM role ARN"
  [[ "$(arn_account "$role")" == "$CALLER_ACCOUNT" ]] || die "the Box gateway's role must be in account $CALLER_ACCOUNT, not $(arn_account "$role")"
  [[ "$role" != "$DEPLOYER_ARN" ]] || die "the Box gateway's role can't be your own identity"
  if [[ "$STACK_STATE" != absent ]]; then
    own="$(stack_role_names)" || die "couldn't list the stack's own roles"
    ! grep -qxF -- "${role##*/}" <<<"$own" || die "the Box gateway's role can't be one of the stack's own roles (${role##*/})"
  fi
}

# resolve_parameters <gateway role ARN, or "" to keep the stack's (GATEWAY_ROLE_ARN may change it)>: the
# stack's parameters for this run, in PARAMS. You are DeployerPrincipalArn; the TLS policy and access mode
# keep the stack's values once it exists.
resolve_parameters() {
  local gateway_override="$1"
  TLS="$TLS_POLICY" MODE="$ENDPOINT_ACCESS_MODE" GATEWAY=""
  if [[ "$STACK_STATE" != absent ]]; then
    GATEWAY="$(stack_parameter GatewayRoleArn)"
    TLS="$(stack_parameter TlsPolicy)" MODE="$(stack_parameter EndpointAccessMode)"
    if [[ "$TLS" != "$TLS_POLICY" || "$MODE" != "$ENDPOINT_ACCESS_MODE" ]]; then
      warn "the stack keeps TlsPolicy $TLS and EndpointAccessMode $MODE, chosen at creation; to change them, delete it (03_services.sh delete) and deploy again"
    fi
  fi
  if [[ -n "$gateway_override" ]]; then
    GATEWAY="$gateway_override"
  else
    case "${GATEWAY_ROLE_ARN:-}" in
      "") ;;
      none) GATEWAY="" ;;
      *) GATEWAY="$GATEWAY_ROLE_ARN" ;;
    esac
  fi
  check_gateway_role "$GATEWAY"
  DAYS="$LOG_RETENTION_DAYS"
  [[ "$DAYS" != 0 ]] || DAYS=30
  [[ " 1 3 5 7 14 30 60 90 120 150 180 365 " == *" $DAYS "* ]] ||
    die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS: the stack takes 1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180 or 365"
  PARAMS=("DeployerPrincipalArn=$DEPLOYER_ARN" "GatewayRoleArn=$GATEWAY" "TlsPolicy=$TLS" "EndpointAccessMode=$MODE"
    "LogRetentionDays=$DAYS")
}

# render_template: the template with this run's parameters, in RENDERED, and its hash in RENDER_HASH.
render_template() {
  local param out status=0
  local -a args=()
  for param in "${PARAMS[@]}"; do
    args+=(--param "$param")
  done
  RENDERED="$SERVICES_WORK/credit-services.yaml"
  out="$(services_tool render "$RENDERED" "${args[@]}")" || status=$?
  case "$status" in
    0) ;;
    1) die "the rendered template is over its size gate: $out" ;;
    *) die "the template doesn't render (see the error above)" ;;
  esac
  RENDER_HASH="$(jq -r .hash <<<"$out")"
  info "$(jq -r '"rendered: \(.bytes) bytes (gate \(.limit)); its deployments are named after \(.hash)"' <<<"$out")"
}

deploy_stack() {
  local out
  info "the Box gateway's role: ${GATEWAY:-none yet (03_services.sh allow-gateway names it after the AgentCore deploy)}"
  if out="$(aws cloudformation deploy --stack-name "$SERVICES_STACK" --template-file "$RENDERED" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides "${PARAMS[@]}" \
    --tags "$SERVICES_TAG_KEY=$SERVICES_TAG_VALUE" "data=synthetic" 2>&1)"; then
    printf '%s\n' "$out" | sed 's/^/    /'
  else
    printf '%s\n' "$out" | sed 's/^/    /' >&2
    die "the deploy of $SERVICES_STACK failed: see its CloudFormation events (on an existing stack, the functions run the stubs)"
  fi
  # A new deployment takes a few seconds to reach every API Gateway host.
  grep -q 'No changes to deploy' <<<"$out" || sleep 15
}

# --- The functions' code --------------------------------------------------------------------------------

# load_packages: the two handlers and the two stubs (the template's own ZipFile code), zipped as index.py, and
# their CodeSha256, in PACKAGES.
load_packages() { PACKAGES="$(services_tool package "$SERVICES_WORK/packages")" || die "couldn't package the handlers"; }
package_field() { jq -r --arg api "$1" --arg f "$2" '.[$api][$f]' <<<"$PACKAGES"; }
function_name() { stack_output "$(package_field "$1" output)"; }
live_code() { aws lambda get-function-configuration --function-name "$(function_name "$1")" --query CodeSha256 --output text; }

# install_code <bureau|los> <handler|stub>
install_code() {
  local name zip
  name="$(function_name "$1")"
  zip="$(package_field "$1" "$([[ "$2" == stub ]] && echo stub_zip || echo zip)")"
  aws lambda wait function-updated --function-name "$name"
  aws lambda update-function-code --function-name "$name" --zip-file "fileb://$zip" --output json >/dev/null
  aws lambda wait function-updated --function-name "$name"
}

# restub <bureau|los> <always|stale>: puts the stub back in the function: always, unless it runs the stub
# already; stale, unless it runs the stub or this copy's handler.
restub() {
  local got
  got="$(live_code "$1")"
  [[ "$got" != "$(package_field "$1" stub_sha256)" ]] || return 0
  [[ "$2" != stale || "$got" != "$(package_field "$1" code_sha256)" ]] || return 0
  install_code "$1" stub
  info "$(function_name "$1"): the stub again, which answers 503 and touches no data"
}

# code_states <deploy|check>: what each function runs, in BUREAU_CODE and LOS_CODE: handlers (this copy's,
# byte for byte), stub, or (in check) unknown.
code_states() {
  local api got state
  for api in bureau los; do
    got="$(live_code "$api")"
    if [[ "$got" == "$(package_field "$api" code_sha256)" ]]; then
      state=handlers
    elif [[ "$got" == "$(package_field "$api" stub_sha256)" || "$1" == deploy ]]; then
      state=stub # in deploy, anything but this copy's handler is the stub: a new stack's, or put back above
    else
      state=unknown
    fi
    if [[ "$api" == bureau ]]; then BUREAU_CODE="$state"; else LOS_CODE="$state"; fi
  done
}

install_handlers() {
  local api name want got
  step "Install the two handlers (every gate check passed)"
  for api in bureau los; do
    name="$(function_name "$api")" want="$(package_field "$api" code_sha256)"
    [[ "$(live_code "$api")" == "$want" ]] || install_code "$api" handler
    got="$(live_code "$api")"
    [[ "$got" == "$want" ]] || die "$name doesn't run services/$(package_field "$api" handler) after the update (CodeSha256 $got, expected $want)"
    pass "$name runs services/$(package_field "$api" handler), byte for byte" "CodeSha256 $got"
  done
  BUREAU_CODE=handlers LOS_CODE=handlers
}

# --- The checks --------------------------------------------------------------------------------------------

gate_fail() {
  GATE_FAILED=$((GATE_FAILED + 1))
  fail "$@"
}

# expect_not_found <label> <error code> <command...>: PASS when the read-only command fails with that error.
expect_not_found() {
  local label="$1" code="$2" out
  shift 2
  if out="$("$@" 2>&1)"; then
    gate_fail "$label: there is one"
  elif grep -q "$code" <<<"$out"; then
    pass "$label" "$code"
  else
    gate_fail "$label: couldn't check" "$(tail -n1 <<<"$out")"
  fi
}

# check_settings: G1-G8, read-only.
check_settings() {
  local api id name problems group days table partition
  step "G1-G8: the stack's settings (read-only)"
  if problems="$(services_tool check-outputs "$SERVICES_WORK/stack.json" --region "$AWS_REGION")"; then
    pass "G1 the stack's outputs: $problems"
  else
    gate_fail "G1 the stack's outputs" "$problems"
  fi
  METHOD_COUNT=0
  for api in bureau los; do
    id="$(api_id "$api")"
    aws apigateway get-resources --rest-api-id "$id" --embed methods --output json >"$RESPONSES/$api-resources.json"
    if problems="$(services_tool check-methods "$api" "$RESPONSES/$api-resources.json")"; then
      pass "G2 $api API $id: $problems"
      METHOD_COUNT=$((METHOD_COUNT + ${problems%% methods*}))
    else
      gate_fail "G2 $api API $id: its methods" "$problems"
    fi
    aws apigateway get-rest-api --rest-api-id "$id" --output json >"$RESPONSES/$api-api.json"
    if problems="$(services_tool check-api "$RESPONSES/$api-api.json" --stack "$SERVICES_WORK/stack.json")"; then
      pass "G3 $api API: $problems"
    else
      gate_fail "G3 $api API" "$problems"
    fi
    aws apigateway get-stage --rest-api-id "$id" --stage-name sample --output json >"$RESPONSES/$api-stage.json"
    if problems="$(services_tool check-stage "$RESPONSES/$api-stage.json")"; then
      pass "G4 $api API, stage sample: $problems"
    else
      gate_fail "G4 $api API, stage sample" "$problems"
    fi
    if problems="$(services_tool check-resource-policy "$api" "$RESPONSES/$api-api.json" --stack "$SERVICES_WORK/stack.json" \
      --region "$AWS_REGION")"; then
      pass "G5 $api API's resource policy: $problems"
    else
      gate_fail "G5 $api API's resource policy" "$problems"
    fi
    name="$(function_name "$api")"
    aws lambda get-policy --function-name "$name" --output json >"$RESPONSES/$api-function-policy.json"
    if problems="$(services_tool check-lambda-policy "$api" "$RESPONSES/$api-function-policy.json" \
      --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION")"; then
      pass "G6 $name: $problems"
    else
      gate_fail "G6 $name: its resource policy" "$problems"
    fi
    if [[ "$(aws lambda list-function-url-configs --function-name "$name" --query 'length(FunctionUrlConfigs)' --output text)" == 0 ]]; then
      pass "G6 $name: no function URL"
    else
      gate_fail "G6 $name has a function URL"
    fi
  done
  tls_check
  days="$(stack_parameter LogRetentionDays)"
  for group in "$(stack_output BureauLogGroupName)" "$(stack_output LoanSystemLogGroupName)"; do
    if [[ "$(log_group_retention "$group")" == "$days" ]]; then
      pass "G7 log group $group keeps its lines $days days"
    else
      gate_fail "G7 log group $group: retention $(log_group_retention "$group"), not $days days"
    fi
  done
  partition="$(cut -d: -f2 <<<"$DEPLOYER_ARN")"
  for table in "$BUREAU_TABLE" "$LOS_TABLE"; do
    expect_not_found "G7 table $table has no resource-based policy" PolicyNotFoundException \
      aws dynamodb get-resource-policy --resource-arn "arn:$partition:dynamodb:$AWS_REGION:$CALLER_ACCOUNT:table/$table"
  done
  lint_render
}

# tls_check: G3's handshake capped at TLS 1.1, once the API is AVAILABLE. It isn't a gate for the data.
tls_check() {
  local api status host answer result detail
  for api in bureau los; do
    status="$(jq -r '.apiStatus // "not shown"' "$RESPONSES/$api-api.json")"
    if [[ "$status" != AVAILABLE && "$status" != "not shown" ]]; then
      skip "G3 $api API: TLS 1.1 refused" "apiStatus $status: the TLS policy applies once it is AVAILABLE (about 15 minutes after a change)"
      continue
    fi
    host="$LOS_HOST"
    [[ "$api" != bureau ]] || host="$BUREAU_HOST"
    answer="$(services_tool tls-check "$host")" || answer="FAIL"$'\t'"the check didn't run"
    result="${answer%%$'\t'*}" detail="${answer#*$'\t'}"
    case "$result" in
      PASS) pass "G3 $api API: a handshake capped at TLS 1.1 fails" "$detail" ;;
      SKIP) skip "G3 $api API: TLS 1.1 refused" "$detail" ;;
      *) fail "G3 $api API: a handshake capped at TLS 1.1" "$detail" ;;
    esac
  done
}

# lint_template: G8's cfn-lint of the template as this run renders it, once per run, in LINT_STATE (pass,
# warnings, errors or skip) and LINT_DETAIL. Only the version that this sample pins (CFN_LINT_VERSION) decides:
# 1.40.0 and older refuse the RestApi's SecurityPolicy and EndpointAccessMode (E3002), and a later one may add
# rules, so either could stop a sound deploy. When the cfn-lint on PATH is another version, or there's none, it
# runs the pinned one with uvx (uv's tool runner), which downloads it the first time; when uvx can't run it, G8
# is SKIP. Any exit status but warnings (4) and notes (8) is an error: cfn-lint also exits 2 when it can't read
# or parse the file. deploy runs it before it changes anything in AWS.
lint_template() {
  local version="" found="no cfn-lint on PATH" out status=0
  local -a lint=(cfn-lint)
  LINT_STATE=skip
  if command -v cfn-lint >/dev/null; then
    version="$(cfn-lint --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1)" || version=""
    found="the cfn-lint on PATH is ${version:-of an unknown version}, not $CFN_LINT_VERSION, so its findings don't decide"
  fi
  if [[ "$version" != "$CFN_LINT_VERSION" ]]; then
    if ! command -v uvx >/dev/null; then
      LINT_DETAIL="$found, and there's no uvx (uv's tool runner) to run cfn-lint $CFN_LINT_VERSION, the version this sample pins: install uv"
      return 0
    fi
    info "$found: running cfn-lint $CFN_LINT_VERSION, the version this sample pins, with uvx (the first run downloads it)"
    lint=(uvx --python "$PYTHON" --from "cfn-lint==$CFN_LINT_VERSION" cfn-lint)
    version="$("${lint[@]}" --version 2>"$RESPONSES/uvx.err" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1)" || version=""
    if [[ "$version" != "$CFN_LINT_VERSION" ]]; then
      LINT_DETAIL="$found, and uvx couldn't run cfn-lint $CFN_LINT_VERSION, the version this sample pins (its first run downloads it, which needs network access): $(tail -n1 "$RESPONSES/uvx.err" 2>/dev/null)"
      return 0
    fi
  fi
  out="$("${lint[@]}" --format parseable "$RENDERED" 2>&1)" || status=$?
  LINT_DETAIL="$(head -n 5 <<<"$out")"
  if ((status & ~12)); then
    LINT_STATE=errors
  elif ((status != 0)); then
    LINT_STATE=warnings
  else
    LINT_STATE=pass
  fi
}

# lint_render: G8. In check, the render with the stack's parameters also tells whether the stack runs this
# copy's template; then cfn-lint's result (lint_template).
lint_render() {
  if [[ "$(stack_output DeploymentHash)" == "$RENDER_HASH" ]]; then
    pass "G8 the stack runs this copy's template, with these parameters" "DeploymentHash $RENDER_HASH"
  else
    gate_fail "G8 the stack doesn't run this copy's template with these parameters" \
      "DeploymentHash $(stack_output DeploymentHash), rendered $RENDER_HASH: run scripts/03_services.sh deploy"
  fi
  [[ -n "$LINT_STATE" ]] || lint_template
  case "$LINT_STATE" in
    pass) pass "G8 cfn-lint $CFN_LINT_VERSION: no finding in the rendered template" ;;
    warnings) note "G8 cfn-lint $CFN_LINT_VERSION: warnings or notes only" "$LINT_DETAIL" ;;
    errors) gate_fail "G8 cfn-lint $CFN_LINT_VERSION finds errors in the rendered template" "$LINT_DETAIL" ;;
    *) skip "G8 cfn-lint on the rendered template" "$LINT_DETAIL" ;;
  esac
}

# run_gate <gate|handlers|loaded>: one batch of the gate's requests (stack_tool.py gate_plan). The helper signs
# each request itself: as you, with the credentials of `aws configure export-credentials`, and as
# NoPermissionRole and DeskUnderwriterRole, with sessions of `aws sts assume-role` (the desk role with
# DECIDER_ID as its source identity, or yours if your session carries one). It prints one line per check, an
# INFO line when the desk role's session keeps your source identity, then a summary; nothing else leaves it.
run_gate() {
  local phase="$1" out="$RESPONSES/gate-$1.tsv" status label detail summary="" failed=0
  # The helper runs `aws configure export-credentials` and `aws sts assume-role` itself, and keeps their output.
  info "the gate's requests ($phase), each signed by services/stack_tool.py ..."
  if ! services_tool gate "$phase" --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION" \
    --bureau-code "$BUREAU_CODE" --los-code "$LOS_CODE" --deployer-name "$(principal_name "$DEPLOYER_ARN")" \
    --source-identity "$DECIDER_ID" >"$out"; then
    gate_fail "the gate's helper stopped before its checks ran"
    return 0
  fi
  while IFS=$'\t' read -r status label detail; do
    case "$status" in
      PASS) pass "$label" "$detail" ;;
      FAIL)
        failed=$((failed + 1))
        gate_fail "$label" "$detail"
        ;;
      INFO) note "$label" "$detail" ;;
      SUMMARY) summary="$label" ;;
    esac
  done <"$out"
  if [[ -z "$summary" ]] || ! jq -e --argjson failed "$failed" '.checks > 0 and .failed == $failed' <<<"$summary" >/dev/null; then
    gate_fail "the gate's helper didn't finish its checks" "${summary:-no summary}"
  fi
  if [[ -n "$summary" ]] && jq -e '.exposed' <<<"$summary" >/dev/null; then
    EXPOSED=true
  fi
  if [[ -n "$summary" ]] && jq -e '.authorized_unnamed' <<<"$summary" >/dev/null; then
    AUTHORIZED_UNNAMED=true
  fi
  # Fail closed when the helper checked fewer routes than the APIs have methods (G2 counts them).
  if [[ "$phase" == gate && -n "$summary" ]] && ! jq -e --argjson n "$METHOD_COUNT" '.routes == $n and $n == 8' <<<"$summary" >/dev/null; then
    gate_fail "the gate checked $(jq -r '.routes // 0' <<<"$summary") routes, but the APIs have $METHOD_COUNT methods"
  fi
}

# stop_after_failed_gate: a failed check stops the run before the data. An unsigned or NoPermissionRole request
# that passed authorization deletes a stack this run created (it holds no data). Otherwise the functions get
# the stubs back (deploy and allow-gateway; check changes nothing). Your own requests that passed authorization
# on routes that aren't yours (G12, G13) don't delete the stack: you may call its functions directly anyway.
stop_after_failed_gate() {
  [[ "$AUTHORIZED_UNNAMED" != true ]] ||
    warn "your signed requests passed authorization on routes that aren't yours (G12, G13): the resource policies' Deny statements don't hold for you"
  if [[ "$EXPOSED" == true && "$CREATED_NOW" == true ]]; then
    warn "an unsigned or NoPermissionRole request passed authorization: deleting stack $SERVICES_STACK, which this run created and which holds no data"
    aws cloudformation delete-stack --stack-name "$SERVICES_STACK"
    aws cloudformation wait stack-delete-complete --stack-name "$SERVICES_STACK" || warn "the delete hasn't finished: check the stack"
    die "nothing was installed or loaded; fix the template before you deploy again"
  fi
  if [[ "$COMMAND" == check ]]; then
    summary || true
    [[ "$EXPOSED" != true ]] ||
      die "stack $SERVICES_STACK is exposed: run scripts/03_services.sh deploy, which puts the stubs back when its checks fail, or delete it (03_services.sh delete)"
    die "$GATE_FAILED gate check(s) failed"
  fi
  restub bureau always
  restub los always
  summary || true
  [[ "$EXPOSED" != true ]] ||
    die "an unsigned or NoPermissionRole request passed authorization on stack $SERVICES_STACK, which this run didn't create: the functions run the stubs now, which touch no data. Delete the stack: scripts/03_services.sh delete"
  die "$GATE_FAILED gate check(s) failed: the functions run the stubs, which touch no data, and this run loaded nothing"
}

gate_passed() { [[ "$EXPOSED" == false && "$GATE_FAILED" -eq 0 ]]; }

# --- The data --------------------------------------------------------------------------------------------------

# batch_write <JSON array of batch-write-item documents>: writes each, retrying unprocessed items up to 5
# times. Prints the number of requests written; returns 1 when a call fails. Its callers run it in $(...),
# where set -e doesn't stop it, so it checks each call itself.
batch_write() {
  local documents="$1" count i tries out written=0 file="$RESPONSES/batch.json"
  count="$(jq 'length' <<<"$documents")"
  for ((i = 0; i < count; i++)); do
    jq ".[$i]" <<<"$documents" >"$file"
    written=$((written + $(jq '[.[] | length] | add // 0' "$file")))
    for tries in 1 2 3 4 5; do
      if ! out="$(aws dynamodb batch-write-item --request-items "file://$file" --output json)"; then
        echo "aws dynamodb batch-write-item failed (see its error above)" >&2
        return 1
      fi
      jq -e '(.UnprocessedItems // {}) | length == 0' <<<"$out" >/dev/null && break
      [[ $tries -lt 5 ]] || die "DynamoDB left items unprocessed after 5 tries"
      jq '.UnprocessedItems' <<<"$out" >"$file"
      sleep "$tries"
    done
  done
  printf '%s' "$written"
}

# seed_data: puts each seeded item that isn't there yet (attribute_not_exists), so a run keeps what the APIs
# wrote: inquiries, a report's pull and inquiry marks, evaluations, recommendations and decisions.
seed_data() {
  local items count i table out put=0 kept=0
  step "Load the synthetic data (every gate check passed)"
  items="$(services_tool seed-items --bureau-table "$BUREAU_TABLE" --los-table "$LOS_TABLE")" || die "couldn't build the seeded items"
  count="$(jq 'length' <<<"$items")"
  for ((i = 0; i < count; i++)); do
    jq ".[$i].item" <<<"$items" >"$RESPONSES/item.json"
    table="$(jq -r ".[$i].table" <<<"$items")"
    if out="$(aws dynamodb put-item --table-name "$table" --item "file://$RESPONSES/item.json" \
      --condition-expression 'attribute_not_exists(pk)' 2>&1)"; then
      put=$((put + 1))
    elif grep -q ConditionalCheckFailedException <<<"$out"; then
      kept=$((kept + 1))
    else
      die "couldn't load an item into $table: $(tail -n1 <<<"$out")"
    fi
  done
  pass "loaded $put of the $count seeded items (the lender's profile, 4 credit reports and 4 LOS records, with no name or ID number); $kept were there already and stay as they are" \
    "scripts/03_services.sh reset puts them back as seeded"
}

reset_data() {
  local app known requests written
  local -a filter=()
  known="$(services_tool application-ids)" || die "couldn't read the sample's applications"
  for app in "$@"; do
    grep -qxF -- "$app" <<<"$known" || die "$app isn't an application of the sample: $(tr '\n' ' ' <<<"$known")"
    filter+=(--app "$app")
  done
  step "Reset ${*:-every application}: clear what the APIs wrote, then put the seeded items back"
  aws dynamodb scan --table-name "$BUREAU_TABLE" --consistent-read --projection-expression "#p, #s" \
    --expression-attribute-names '{"#p": "pk", "#s": "sk"}' --output json >"$RESPONSES/bureau-scan.json"
  aws dynamodb scan --table-name "$LOS_TABLE" --consistent-read --projection-expression "#p, #s" \
    --expression-attribute-names '{"#p": "pk", "#s": "sk"}' --output json >"$RESPONSES/los-scan.json"
  requests="$(services_tool reset-requests "$RESPONSES/bureau-scan.json" "$RESPONSES/los-scan.json" \
    --bureau-table "$BUREAU_TABLE" --los-table "$LOS_TABLE" ${filter[@]+"${filter[@]}"})" || die "couldn't build the deletes"
  written="$(batch_write "$requests")" || die "the deletes failed"
  pass "deleted $written items that the APIs wrote"
  requests="$(services_tool seed-requests --bureau-table "$BUREAU_TABLE" --los-table "$LOS_TABLE" \
    ${filter[@]+"${filter[@]}"})" || die "couldn't build the seeded items"
  written="$(batch_write "$requests")" || die "the seeded items didn't load"
  pass "put $written seeded items back, as seeded"
}

# --- deploy, check and allow-gateway ------------------------------------------------------------------------------

# deploy_flow [<gateway role ARN>]: creates or updates the stack, checks the gate, then installs the handlers
# and loads the data that isn't there yet.
deploy_flow() {
  STACK_STATE="$(stack_status)"
  case "$STACK_STATE" in
    absent) ;;
    CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE)
      stack_is_ours || die "stack $SERVICES_STACK isn't this sample's (no tag $SERVICES_TAG_KEY=$SERVICES_TAG_VALUE): set another SERVICES_STACK in .env"
      ;;
    unknown:*) die "couldn't read stack $SERVICES_STACK (${STACK_STATE#unknown: })" ;;
    *) die "stack $SERVICES_STACK is $STACK_STATE: wait for it to finish, or delete it with scripts/03_services.sh delete" ;;
  esac
  resolve_parameters "${1:-}"
  load_packages
  render_template
  # G8's lint before any change: an error stops the run here, with the stack and the functions as they were.
  lint_template
  [[ "$LINT_STATE" != errors ]] ||
    die "cfn-lint $CFN_LINT_VERSION finds errors in the rendered template ($RENDERED); nothing changed in AWS:"$'\n'"$LINT_DETAIL"
  if [[ "$STACK_STATE" == absent ]]; then
    CREATED_NOW=true
    step "Create $SERVICES_STACK in account $CALLER_ACCOUNT, $AWS_REGION: the APIs first; handler code and data only after the gate checks"
    deploy_stack
  elif [[ "$(stack_output DeploymentHash)" == "$RENDER_HASH" ]]; then
    step "$SERVICES_STACK already runs this template with these parameters: no update"
    restub bureau stale
    restub los stale
  else
    step "Update $SERVICES_STACK: the stubs back in both functions first, then the update, then the gate checks"
    restub bureau always
    restub los always
    deploy_stack
  fi
  require_stack
  code_states deploy
  check_settings
  run_gate gate
  gate_passed || stop_after_failed_gate
  install_handlers
  run_gate handlers
  gate_passed || stop_after_failed_gate
  seed_data
  step "The data answers your requests only now"
  run_gate loaded
}

check_flow() {
  STACK_STATE=complete
  require_stack
  GATEWAY="$(stack_parameter GatewayRoleArn)" TLS="$(stack_parameter TlsPolicy)" MODE="$(stack_parameter EndpointAccessMode)"
  DAYS="$(stack_parameter LogRetentionDays)"
  PARAMS=("DeployerPrincipalArn=$(stack_parameter DeployerPrincipalArn)" "GatewayRoleArn=$GATEWAY" "TlsPolicy=$TLS"
    "EndpointAccessMode=$MODE" "LogRetentionDays=$DAYS")
  load_packages
  render_template
  code_states check
  check_settings
  run_gate gate
  gate_passed || stop_after_failed_gate
  step "The functions' code"
  local api
  for api in bureau los; do
    if [[ "$(live_code "$api")" == "$(package_field "$api" code_sha256)" ]]; then
      pass "$(function_name "$api") runs services/$(package_field "$api" handler), byte for byte"
    else
      fail "$(function_name "$api") doesn't run services/$(package_field "$api" handler): the stub until 03_services.sh deploy installs it" \
        "CodeSha256 $(live_code "$api"), expected $(package_field "$api" code_sha256)"
    fi
  done
  if [[ "$BUREAU_CODE" == handlers && "$LOS_CODE" == handlers ]]; then
    run_gate handlers
    run_gate loaded
  fi
}

# allow_gateway: reads the deployed Box gateway's role, checks it, and names it in both resource policies (a new
# deployment), then checks the gate again. Nothing changes when the role is named already, and nothing when
# there's no deployed gateway.
allow_gateway() {
  local role names name documents=() index=0
  require_project
  cd "$PROJECT_DIR" || exit 1
  STACK_STATE="$(stack_status)"
  require_stack
  step "The deployed Box gateway's role (bedrock-agentcore-control get-gateway)"
  role="$(gateway_role_arn)" ||
    die "this project has no deployed Box gateway ($(box_gateway_name)) in agentcore status: deploy it first (scripts/04_deploy.sh); nothing changed"
  info "$role"
  check_gateway_role "$role"
  # The resource policies' Allow statements grant nothing alone: the role needs its own grant, which connect
  # put in agentcore/credit-apis-policy.json and the deploy attached as one of the role's inline policies.
  names="$(aws iam list-role-policies --role-name "${role##*/}" --query PolicyNames --output text | tr '\t' '\n')" ||
    die "couldn't read the policies of ${role##*/}"
  while read -r name; do
    [[ -n "$name" && "$name" != None ]] || continue
    index=$((index + 1))
    aws iam get-role-policy --role-name "${role##*/}" --policy-name "$name" --output json >"$RESPONSES/role-policy-$index.json"
    documents+=("$RESPONSES/role-policy-$index.json")
  done <<<"$names"
  services_tool gateway-role-check --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION" ${documents[@]+"${documents[@]}"} ||
    die "${role##*/} has no inline policy with this stack's routes (agentcore/credit-apis-policy.json): run scripts/03_services.sh connect, then scripts/04_deploy.sh; nothing changed"
  pass "${role##*/} carries agentcore/credit-apis-policy.json for these two APIs: its own grant, with NeverFinalDecisions and NeverBureauWrites"
  if [[ "$(stack_parameter GatewayRoleArn)" == "$role" ]]; then
    info "both resource policies name this role already: nothing changed"
    return 0
  fi
  deploy_flow "$role"
}

# --- connect and remove ---------------------------------------------------------------------------------------

connect() {
  local status policy_dir part line
  require_project
  STACK_STATE="$(stack_status)"
  require_stack
  cd "$PROJECT_DIR" || exit 1
  [[ -f "$BOX_PROFILE" ]] || die "the project has no $BOX_PROFILE"
  [[ "$BUREAU_HOST" =~ ^[a-z0-9]{10}\.execute-api\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$ ]] || die "the stack's BureauHost isn't an execute-api host"
  step "Give the Box profile the bureau's route ([egress.bureau], signed with aws://)"
  services_tool profile-bureau add "$BOX_PROFILE" "$BUREAU_HOST" || status=$?
  case "${status:-0}" in
    0) info "already there" ;;
    10) info "added" ;;
    14) info "replaced: the bureau's host changed" ;;
    12) die "the profile has a bureau route that this sample didn't write: remove it, then run this script again" ;;
    *) die "couldn't edit $BOX_PROFILE (status ${status:-0}); it is unchanged" ;;
  esac
  sed -n '/^\[egress\.bureau\]/,/^secret/p' "$BOX_PROFILE" | sed 's/^/      /'
  line="$(set_agent_env "$BOX_PROFILE" BUREAU_API_URL "$BUREAU_URL")" || die "couldn't set BUREAU_API_URL in [agent.env] of $BOX_PROFILE"
  info "[agent.env] $line"
  policy_dir="$(dirname "$BOX_PROFILE")" part=1
  if tools_enabled; then
    part=2
    info "Part 2 is in the profile: policy.dw and cases.dw stand in for $BUREAU_POLICY"
  else
    sed "s/__BUREAU_HOST__/$BUREAU_HOST/g" "$SAMPLE_DIR/policy/$BUREAU_POLICY" >"$RESPONSES/$BUREAU_POLICY"
    install -m 0644 "$RESPONSES/$BUREAU_POLICY" "$policy_dir/$BUREAU_POLICY"
    add_policies "$BOX_PROFILE" "$BUREAU_POLICY"
    info "$BUREAU_POLICY in $policy_dir, with the bureau's host, listed in the profile's policies"
  fi
  step "Give the Box gateway's role its grant: agentcore/credit-apis-policy.json (Part $part)"
  services_tool gateway-policy --part "$part" --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION" \
    >"$RESPONSES/credit-apis-policy.json" || die "couldn't render agentcore/credit-apis-policy.json"
  install -m 0644 "$RESPONSES/credit-apis-policy.json" agentcore/credit-apis-policy.json
  status=0
  services_tool gateway-policies add agentcore/agentcore.json "$(box_gateway_name)" agentcore/credit-apis-policy.json || status=$?
  case "$status" in
    0) info "listed in the additionalPolicies of gateway $(box_gateway_name) already" ;;
    10) info "listed in the additionalPolicies of gateway $(box_gateway_name), which attaches it to the gateway's role at the next deploy" ;;
    2) die "agentcore.json has no gateway $(box_gateway_name): run scripts/01_create.sh" ;;
    3) die "gateway $(box_gateway_name) has an executionRoleArn, to which the CDK library can't attach agentcore/credit-apis-policy.json: grant its routes to that role yourself" ;;
    *) die "couldn't edit agentcore/agentcore.json (status $status)" ;;
  esac
  if line="$(validate_policy_file agentcore/credit-apis-policy.json)"; then
    info "IAM Access Analyzer: $line"
  else
    warn "IAM Access Analyzer on agentcore/credit-apis-policy.json: $line"
  fi
  step "Done"
  info "Next: scripts/02_dev.sh restart, then ask the agent to check the bureau connection"
  info "On AgentCore Runtime, scripts/04_deploy.sh attaches the grant and then runs 03_services.sh allow-gateway"
}

remove_entries() {
  local status=0 policy_dir
  require_project
  cd "$PROJECT_DIR" || exit 1
  ! tools_enabled || die "Part 2 (06_add_tools.sh) uses the bureau's route: run scripts/06_add_tools.sh remove first"
  step "Take the bureau's route, its URL and its rule file out of $BOX_PROFILE"
  services_tool profile-bureau remove "$BOX_PROFILE" || status=$?
  [[ "$status" == 0 ]] || die "the profile has a bureau route that this sample didn't write: it stays; remove it by hand"
  unset_agent_env "$BOX_PROFILE" BUREAU_API_URL >/dev/null || die "couldn't take BUREAU_API_URL out of [agent.env]"
  remove_policies "$BOX_PROFILE" "$BUREAU_POLICY"
  policy_dir="$(dirname "$BOX_PROFILE")"
  if [[ -f "$policy_dir/$BUREAU_POLICY" ]] && head -n1 "$policy_dir/$BUREAU_POLICY" | grep -qF "$(head -n1 "$SAMPLE_DIR/policy/$BUREAU_POLICY")"; then
    rm -f "$policy_dir/$BUREAU_POLICY"
  fi
  step "Take agentcore/credit-apis-policy.json out of the Box gateway's additionalPolicies"
  status=0
  services_tool gateway-policies remove agentcore/agentcore.json "$(box_gateway_name)" agentcore/credit-apis-policy.json || status=$?
  [[ "$status" == 0 || "$status" == 2 ]] || die "couldn't edit agentcore/agentcore.json (status $status)"
  rm -f agentcore/credit-apis-policy.json
  info "done. The next deploy (04_deploy.sh) removes the gateway target egress-bureau and the role's grant."
}

# --- delete ---------------------------------------------------------------------------------------------------

# gone <label> <not-found pattern> <command...>: PASS when the read-only command fails with the not-found error,
# FAIL when it finds the resource, FAIL when it can't tell.
gone() {
  local label="$1" pattern="$2" out
  shift 2
  if out="$("$@" 2>&1)"; then
    fail "$label is still there"
  elif grep -qE "$pattern" <<<"$out"; then
    pass "$label: gone"
  else
    fail "$label: couldn't check" "$(head -n1 <<<"$out")"
  fi
}

delete_stack() {
  local state record="$SERVICES_WORK/$SERVICES_STACK.resources.json" answer out type id function created owner
  state="$(stack_status)"
  case "$state" in
    absent) info "no stack $SERVICES_STACK in account $CALLER_ACCOUNT, $AWS_REGION" ;;
    unknown:*) die "couldn't read stack $SERVICES_STACK (${state#unknown: })" ;;
    # An interrupted first deploy leaves REVIEW_IN_PROGRESS, which never finishes: a change set, no resources.
    *_IN_PROGRESS) [[ "$state" == REVIEW_IN_PROGRESS ]] || die "stack $SERVICES_STACK is $state: run this again when it has finished" ;;
  esac
  if [[ "$state" != absent ]]; then
    stack_is_tagged || die "stack $SERVICES_STACK isn't this sample's: it lacks the tag $SERVICES_TAG_KEY=$SERVICES_TAG_VALUE; nothing deleted"
    case "$state" in
      CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE)
        stack_is_ours || die "stack $SERVICES_STACK has this sample's tag but not its API outputs; nothing deleted"
        ;;
    esac
    # In a shared account, a copy with the same PROJECT_NAME has the same stack name. --yes refuses a stack
    # that names another DeployerPrincipalArn; without --yes, you see a warning before you type the name.
    owner="$(stack_parameter DeployerPrincipalArn)"
    if [[ -n "$owner" && "$owner" != "$DEPLOYER_ARN" ]]; then
      [[ "$YES" != true ]] ||
        die "stack $SERVICES_STACK names another deployer ($(principal_name "$owner")), not you ($(principal_name "$DEPLOYER_ARN")): nothing deleted. If it's yours, run scripts/03_services.sh delete and type its name"
      warn "stack $SERVICES_STACK names another deployer ($(principal_name "$owner")), not you ($(principal_name "$DEPLOYER_ARN"))"
    fi
    if [[ "$YES" != true ]]; then
      printf 'This deletes stack %s (%s) in account %s, Region %s: the synthetic bureau and LOS APIs,\n' \
        "$SERVICES_STACK" "$state" "$CALLER_ACCOUNT" "$AWS_REGION"
      printf 'their functions, their tables with every synthetic item, their log groups and their IAM roles.\n'
      read -r -p "Type the stack name ($SERVICES_STACK) to continue: " answer ||
        die "not confirmed; nothing deleted (there was no answer to read: a script that has asked already runs 03_services.sh delete --yes)"
      [[ "$answer" == "$SERVICES_STACK" ]] || die "not confirmed; nothing deleted"
    fi
    step "Record the stack's resources (read-only)"
    aws cloudformation describe-stack-resources --stack-name "$SERVICES_STACK" --output json >"$record.tmp"
    mv "$record.tmp" "$record"
    info "$(jq '.StackResources | length' "$record") resources, in $record"
    step "Delete stack $SERVICES_STACK"
    aws cloudformation delete-stack --stack-name "$SERVICES_STACK"
    aws cloudformation wait stack-delete-complete --stack-name "$SERVICES_STACK" ||
      warn "the delete hasn't completed; the checks below say what's left"
  fi
  step "Check what's left (read-only)"
  state="$(stack_status)"
  if [[ "$state" == absent ]]; then pass "stack $SERVICES_STACK: gone"; else fail "stack $SERVICES_STACK: $state"; fi
  if [[ -f "$record" ]]; then
    while IFS=$'\t' read -r type id <&3; do
      case "$type" in
        AWS::DynamoDB::Table)
          if out="$(aws dynamodb describe-table --table-name "$id" --query Table.TableStatus --output text 2>&1)"; then
            if [[ "$out" == DELETING ]]; then pass "table $id: being deleted"; else fail "table $id is still there ($out)"; fi
          elif grep -q ResourceNotFoundException <<<"$out"; then
            pass "table $id: gone"
          else
            fail "table $id: couldn't check" "$(head -n1 <<<"$out")"
          fi
          ;;
        AWS::Lambda::Function) gone "function $id" ResourceNotFoundException aws lambda get-function-configuration --function-name "$id" ;;
        AWS::IAM::Role) gone "role $id" NoSuchEntity aws iam get-role --role-name "$id" ;;
        AWS::ApiGateway::RestApi) gone "REST API $id" NotFoundException aws apigateway get-rest-api --rest-api-id "$id" ;;
        AWS::Logs::LogGroup)
          if [[ "$(log_group_retention "$id")" == absent ]]; then pass "log group $id: gone"; else fail "log group $id is still there"; fi
          ;;
      esac
    done 3< <(jq -r '.StackResources[] | select(.PhysicalResourceId != null) | [.ResourceType, .PhysicalResourceId] | @tsv' "$record")
    # The functions log to the stack's own groups (LoggingConfig), so Lambda shouldn't have made its defaults.
    while read -r function <&3; do
      if [[ "$(log_group_retention "/aws/lambda/$function")" != absent ]]; then
        note "log group /aws/lambda/$function exists; the stack didn't create it, so it stays. To delete it:" \
          "aws logs delete-log-group${AWS_PROFILE:+ --profile $AWS_PROFILE} --region $AWS_REGION --log-group-name /aws/lambda/$function"
      fi
    done 3< <(jq -r '.StackResources[] | select(.ResourceType == "AWS::Lambda::Function") | .PhysicalResourceId // empty' "$record")
  else
    note "no record of the stack's resources in $record: only the stack itself was checked"
  fi
  step "What stays at the account level"
  info "The services stack changes no API Gateway account setting."
  if created="$(aws iam get-role --role-name AWSServiceRoleForAPIGateway --query Role.CreateDate --output text 2>/dev/null)"; then
    note "AWSServiceRoleForAPIGateway (created $created) stays: API Gateway created this account-wide service-linked role with the first API in the account, and other APIs may use it." \
      "When no API Gateway API, custom domain name or VPC link is left in any Region, you can delete it:" \
      "aws iam delete-service-linked-role${AWS_PROFILE:+ --profile $AWS_PROFILE} --role-name AWSServiceRoleForAPIGateway" \
      "then: aws iam get-service-linked-role-deletion-status${AWS_PROFILE:+ --profile $AWS_PROFILE} --deletion-task-id <the DeletionTaskId it prints>"
  else
    info "AWSServiceRoleForAPIGateway: not in this account (or not readable)"
  fi
}

case "$COMMAND" in
  remove) remove_entries ;;
  *)
    preflight
    case "$COMMAND" in
      deploy) deploy_flow ;;
      check) check_flow ;;
      connect) connect ;;
      allow-gateway) allow_gateway ;;
      reset)
        require_stack
        reset_data "$@"
        ;;
      delete) delete_stack ;;
    esac
    ;;
esac
# The summary sets the exit status: 1 when a check failed. connect and remove run no checks, so they end
# without one.
if ((PASSED + FAILED + SKIPPED > 0)); then
  summary
fi
