#!/usr/bin/env bash
# Step 6: give the assistant the case folder, read only through Box's Shell, the loan system's MCP
# server, los, in front of the loan system's API, and the outbox MCP server, which writes a file and
# sends nothing. Box decides each command and file read of its Shell, each request of every process, the
# los server's own included, and each tool call on its typed arguments. Box starts both servers,
# each contained on its own. Adds nothing in AWS: it reads the services stack's outputs. Safe to run again: a
# run after you update the sample replaces what an earlier copy of it added.
#
#   06_add_tools.sh          add the case files, the agent's read tools and probes, both servers, the
#                            image's block, the profile's tables ([mcp.outbox], [mcp.los], [egress.los],
#                            [limits]) and [agent.env] keys, policy.dw and cases.dw in place of
#                            bureau-subscriber-only.dw, and the Box gateway's Part 2 grant
#                            (agentcore/credit-apis-policy.json)
#   06_add_tools.sh check    compare what's in the project with this copy of the sample (read-only)
#   06_add_tools.sh remove   take them out again, and put Part 1's bureau rule back
#
# It needs Step 3 first: the services stack (03_services.sh deploy) and the bureau's route in the
# profile (03_services.sh connect). Then restart agentcore dev (02_dev.sh restart) and check it
# (05_verify.sh tools local), or deploy (04_deploy.sh) and check it there (05_verify.sh tools cloud).
source "$(dirname "$0")/common.sh"
require_project
cd "$PROJECT_DIR" || exit 1

OVERRIDES="$SAMPLE_DIR/overrides/app/agent"
APP=app/agent
DOCKERFILE="$APP/Dockerfile"
# The image's block goes before the line that switches to the container user. Every block of the
# sample starts with a line that starts with SNIPPET_MARK and ends with the line SNIPPET_END.
SNIPPET="$OVERRIDES/Dockerfile.tools.snippet"
SNIPPET_MARK="# strands-box-sample:"
SNIPPET_END="# strands-box-sample: end"
TABLES_BEGIN="# strands-box-sample: tools (Part 2)"
TABLES_END="# strands-box-sample: end of the tools (Part 2)"
MODULES=(box_shell.py probes.py)
SERVERS=(los/los_server.py outbox/outbox_server.py)
POLICY_DIR="$(dirname "$BOX_PROFILE")"
POLICY_MARK="// strands-box-sample:"
# strands-agents already locks mcp; this declares it, because the agent's MCP clients import it.
MCP_SPEC="mcp>=1.30.0,<2"
# On AgentCore Runtime the agent runs under opentelemetry-instrument, with the AWS Distro for
# OpenTelemetry (ADOT), and Box relays its log records and spans to the runtime's log group.
# AWS_GENAI_INSTRUMENTATION = "disabled" skips ADOT's own instrumentors, so its MCP instrumentor
# records no tool arguments on spans. OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT = "false" keeps
# the messages of each model call, tool results included, out of the botocore instrumentation's log
# records: ADOT sets it to "true" unless it's set. gen_ai_unredacted_attributes= with no names turns on
# Strands' redaction of every sensitive span attribute: prompts, answers, the system prompt, and tool
# inputs and results. SAMPLE_PROBE_LOS_URL, the loan system's stage URL, is for the fixed probes only,
# which send the agent process's own requests there (05_verify.sh tools): the agent's tools never use
# it, and reach the loan system only through the los server.
AGENT_ENV_KEYS=(AWS_GENAI_INSTRUMENTATION OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT OTEL_SEMCONV_STABILITY_OPT_IN SAMPLE_PROBE_LOS_URL)
GATEWAY_POLICY=agentcore/credit-apis-policy.json
HOST_PATTERN='^[a-z0-9]{10}\.execute-api\.[a-z0-9-]+\.amazonaws\.com$'

for helper in add_policies remove_policies tools_rule_ids set_agent_env unset_agent_env toml_json stack_status \
  stack_output stack_is_ours services_tool box_gateway_name validate_policy_file; do
  declare -F "$helper" >/dev/null || die "scripts/common.sh has no $helper: use the scripts of one copy of this sample"
done
[[ -f "$BOX_PROFILE" ]] || die "the project has no $BOX_PROFILE"
[[ -f "$DOCKERFILE" ]] || die "the project has no $DOCKERFILE: Part 2 needs the container template ($TEMPLATE)"

# The hosts and URL of the services stack (Step 3), from its outputs (read-only): BUREAU_HOST, LOS_HOST
# and LOS_URL. Stops unless the stack is complete, this sample's, and the one that the profile's bureau
# route names.
services_hosts() {
  local state bureau
  state="$(stack_status)"
  case "$state" in
    CREATE_COMPLETE | UPDATE_COMPLETE | UPDATE_ROLLBACK_COMPLETE) ;;
    absent) die "there's no services stack $SERVICES_STACK: Part 2 needs Step 3 first (scripts/03_services.sh deploy, then connect)" ;;
    *) die "the services stack $SERVICES_STACK is $state" ;;
  esac
  stack_is_ours || die "the stack $SERVICES_STACK isn't this sample's services stack"
  BUREAU_HOST="$(stack_output BureauHost)" LOS_HOST="$(stack_output LosHost)" LOS_URL="$(stack_output LosUrl)"
  [[ "$BUREAU_HOST" =~ $HOST_PATTERN && "$LOS_HOST" =~ $HOST_PATTERN && "$LOS_URL" == "https://$LOS_HOST/sample" ]] ||
    die "the stack's BureauHost, LosHost or LosUrl output isn't an execute-api host or stage URL of the sample's form"
  bureau="$(toml_json "$BOX_PROFILE" egress bureau destinations | jq -r 'if type == "array" then .[0] // "" else "" end')"
  [[ "$bureau" == "$BUREAU_HOST" ]] ||
    die "the profile's [egress.bureau] doesn't route the stack's bureau host ($BUREAU_HOST): run scripts/03_services.sh connect first"
}

# The Part 2 tables of the Box profile, from the line TABLES_BEGIN to the line TABLES_END. An existing
# [limits] table stays, so the [limits] lines here go in only when the profile has none.
IFS= read -r -d '' TABLES_HEAD <<'TOML' || true
# strands-box-sample: tools (Part 2), added by scripts/06_add_tools.sh. `06_add_tools.sh remove` takes it out.
TOML
IFS= read -r -d '' TABLES_LIMITS <<'TOML' || true
# The Shell stops a command that runs longer than this. The box CLI sets no Shell timeout by default.
[limits]
shell.timeout = 120
TOML
IFS= read -r -d '' TABLES_OUTBOX <<'TOML' || true
# The outbox MCP server, a local stdio server that Box starts, contained on its own, when the agent
# runs the `outbox` alias with no arguments. Box decides the start (shell:spawn), each MCP request
# (mcp:call) and each tool call (outbox::Action::"<tool>"); policy.dw holds the rules. The server's own
# file access is these lists, which Box grants with no fs:* decision.
[mcp.outbox]
type = "stdio"
command = ["/opt/outbox/bin/outbox"]
workspace = "/opt/outbox/data"

[mcp.outbox.env]
PYTHONDONTWRITEBYTECODE = "1"
PYTHONUTF8 = "1"

# The programs are scripts whose #! line names /app/.venv/bin/python, which resolves to
# /usr/local/bin/python3.12: on Linux, Box starts them only when these lists cover that chain.
[mcp.outbox.filesystem]
read = ["/opt/outbox", "/app/.venv", "/usr/local/lib", "/usr/lib/aarch64-linux-gnu"]
read_file = ["/usr/local/bin/python3.12"]
write = ["/opt/outbox/data"]
TOML

# tables_los <LOS host> <LOS stage URL>: the los server's tables and the loan system's route.
tables_los() {
  cat <<TOML
# The loan system's MCP server, los: a local stdio server in front of the loan system's API, which Box
# starts as it starts the outbox. Its own requests go through Box's egress proxy, under the agent's
# policy and routes, with the agent's stand-in credentials; Box signs them on [egress.los]. It gets no
# write grant: its workspace is root-owned and read-only. Box grants its own trust/ folder (the CA) itself.
[mcp.los]
type = "stdio"
command = ["/opt/los/bin/los"]
workspace = "/opt/los"

[mcp.los.env]
PYTHONDONTWRITEBYTECODE = "1"
PYTHONUTF8 = "1"
LOS_API_URL = "$2"

[mcp.los.filesystem]
read = ["/opt/los", "/app/.venv", "/usr/local/lib", "/usr/lib/aarch64-linux-gnu"]
read_file = ["/usr/local/bin/python3.12"]

# The synthetic loan system's API, on AWS_IAM. Box signs each request to this host with aws://: under
# agentcore dev with your AWS identity; on AgentCore Runtime build routes the host to the Box gateway,
# whose role signs it. policy.dw and cases.dw limit what goes there.
[egress.los]
destinations = ["$1"]
secret.ref = "aws://"
TOML
}

# The [agent.env] values, in the order of AGENT_ENV_KEYS.
agent_env_values() { AGENT_ENV_VALUES=(disabled false "gen_ai_unredacted_attributes=" "$LOS_URL"); }

# The runtime's modelId, which bedrock_converse_only in policy.dw names. Stops when the agent calls
# another model, or when the ID has a character that an SDK spells another way in the request path.
model_id() {
  local model
  model="$(spec_model_id)"
  [[ -n "$model" ]] || die "agentcore.json gives the runtime '$RUNTIME_NAME' no modelId"
  [[ "$model" =~ ^[A-Za-z0-9._-]+$ ]] ||
    die "the runtime's modelId '$model' has a character outside letters, digits, '.', '_' and '-', which the SDK percent-encodes in the request path: use such a model ID, or write bedrock_converse_only's two paths by hand and check them with a probe"
  [[ "$(project_model_id)" == "$model" ]] ||
    die "app/agent/model/load.py calls '$(project_model_id)', not the runtime's modelId '$model' in agentcore.json: change both together, then run this script again"
  printf '%s' "$model"
}

# policy_text <file> <model>: policy/<file> with the two hosts and the model in place of their
# placeholders, on standard output.
policy_text() {
  sed -e "s/__BUREAU_HOST__/$BUREAU_HOST/g" -e "s/__LOS_HOST__/$LOS_HOST/g" -e "s/__MODEL_ID__/$2/g" "$SAMPLE_DIR/policy/$1"
}

# The case files that the image moves to the container user's home: cases/APP-*.json of the sample.
case_files() { (cd "$SAMPLE_DIR/cases" && find . -maxdepth 1 -name 'APP-*.json' -type f | sed 's|^\./||' | sort); }

# --- add ---------------------------------------------------------------------------------------------

add_cases() {
  step "Copy the case files into $APP/cases"
  # The image moves them to the container user's home, root-owned and read-only (Dockerfile.tools.snippet).
  local file
  rm -rf "$APP/cases"
  mkdir -p "$APP/cases"
  for file in $(case_files); do
    install -m 0644 "$SAMPLE_DIR/cases/$file" "$APP/cases/$file"
  done
  info "$(case_files | tr '\n' ' ')"
}

add_modules() {
  step "Add the agent's read tools and probes, and the los and outbox servers, to $APP"
  local module server folder
  for module in "${MODULES[@]}"; do
    install -m 0644 "$OVERRIDES/$module" "$APP/$module"
  done
  for server in "${SERVERS[@]}"; do
    folder="${server%%/*}"
    rm -rf "${APP:?}/${folder:?}"
    mkdir -p "$APP/$folder"
    install -m 0755 "$OVERRIDES/$server" "$APP/$server"
  done
  info "${MODULES[*]} ${SERVERS[*]}"
  grep -q 'find_spec("box_shell")' "$APP/main.py" ||
    warn "$APP/main.py doesn't load Part 2's tools: run scripts/01_create.sh again to install the sample's main.py"
}

add_mcp() {
  step "Declare the MCP Python SDK in the agent's dependencies"
  # A main dependency: the image installs the lock with `uv sync --frozen --no-dev`.
  (cd "$APP" && uv add --quiet --no-sync "$MCP_SPEC")
  info "$(grep -m1 -E '"mcp[<>=!~ ]' "$APP/pyproject.toml" | sed 's/^[[:space:]]*//')"
}

# dockerfile_edit check|apply: whether the image's block is in the Dockerfile as this copy of the
# sample writes it, and with apply, puts it in, in place of any block that a copy of the sample wrote
# earlier. Exit status: 0 already there, 10 goes into the template's Dockerfile, 11 goes into a
# changed one, 12 has no place, 13 replaces blocks that an earlier copy of the sample wrote, 15 a
# block has no end line.
dockerfile_edit() {
  local expected
  expected="$(tr -d '[:space:]' <"$OVERRIDES/TEMPLATE_DOCKERFILE.sha256")"
  py - "$1" "$DOCKERFILE" "$SNIPPET" "$expected" "$SNIPPET_MARK" "$SNIPPET_END" <<'PY'
import hashlib, re, sys
mode, path, snippet_path, expected, mark, end = sys.argv[1:7]
text = open(path, "rb").read().decode("utf-8")
want = open(snippet_path, encoding="utf-8").read().rstrip("\n") + "\n"
# The Dockerfile without the sample's blocks, and the blocks it has.
kept, found, block = [], [], None
for line in text.splitlines(keepends=True):
    if block is None:
        if line.startswith(mark):
            block = [line]
        else:
            kept.append(line)
        continue
    block.append(line)
    if line.rstrip("\r\n") == end:
        found.append("".join(block))
        block = None
if block is not None:
    sys.exit(15)
if found == [want]:
    sys.exit(0)
base = "".join(kept)
users = list(re.finditer(r"^USER bedrock_agentcore[ \t]*$", base, flags=re.M))
# The two forms of the COPY line that the AgentCore CLI accepts as the image's copy of its box.
copies_box = re.search(r"^\s*(?:COPY|ADD)\b[^\n]*\.box-dist/", base, flags=re.I | re.M) or re.search(
    r"^\s*COPY\s+(?:--\S+\s+)*\$\{BOX_DIST\}/?\s", base, flags=re.M
)
if len(users) != 1 or not copies_box:
    sys.exit(12)
if mode == "apply":
    at = users[0].start()
    open(path, "w", encoding="utf-8").write(base[:at] + want + base[at:])
if found:
    sys.exit(13)
sys.exit(10 if hashlib.sha256(base.encode("utf-8")).hexdigest() == expected else 11)
PY
}

add_dockerfile() {
  step "Add the tools block to $DOCKERFILE"
  local status
  set +e
  dockerfile_edit apply
  status=$?
  set -e
  case "$status" in
    0) info "already there" ;;
    10) info "before the template's line USER bedrock_agentcore" ;;
    11) warn "$DOCKERFILE differs from the template this sample was written against; the block went in before its USER bedrock_agentcore line, so review it" ;;
    13) info "replaced the blocks that an earlier copy of this sample added" ;;
    *) die "couldn't edit $DOCKERFILE (status $status)" ;;
  esac
}

add_policy_files() {
  step "Add policy.dw and cases.dw beside the profile, for the bureau, the loan system and the model $1"
  local policy tmp
  tmp="$(mktemp)"
  for policy in "${TOOLS_POLICIES[@]}"; do
    policy_text "$policy" "$1" >"$tmp"
    ! grep -qE '__[A-Z_]+__' "$tmp" || die "policy/$policy keeps a placeholder that this script doesn't fill"
    install -m 0644 "$tmp" "$POLICY_DIR/$policy"
  done
  rm -f "$tmp"
  # Part 2's rules take over the bureau: bureau_reports_only and the case rules in place of Part 1's.
  remove_policies "$BOX_PROFILE" "$BUREAU_POLICY"
  if [[ -f "$POLICY_DIR/$BUREAU_POLICY" ]] && head -n1 "$POLICY_DIR/$BUREAU_POLICY" | grep -qF "$(head -n1 "$SAMPLE_DIR/policy/$BUREAU_POLICY")"; then
    rm -f "$POLICY_DIR/$BUREAU_POLICY"
  fi
  add_policies "$BOX_PROFILE" "${TOOLS_POLICIES[@]}"
  info "${TOOLS_POLICIES[*]} in $POLICY_DIR, in place of $BUREAU_POLICY in the profile's policies:"
  grep -m1 '^policies' "$BOX_PROFILE" | sed 's/^/      /'
}

# tables_edit check|apply: whether the Part 2 tables are in the profile as this copy of the sample
# writes them, and with apply, appends them, in place of any older ones. Exit status: 0 already
# there, 10 go in, 11 go in beside the profile's own [limits], 12 the profile has an [mcp.outbox],
# [mcp.los] or [egress.los] table of its own, 14 replace tables that an earlier copy wrote.
tables_edit() {
  local tools
  tools="$TABLES_OUTBOX"$'\n'"$(tables_los "$LOS_HOST" "$LOS_URL")"$'\n'"$TABLES_END"
  TABLES_HEAD="$TABLES_HEAD" TABLES_LIMITS="$TABLES_LIMITS" TABLES_TOOLS="$tools" \
    py - "$1" "$BOX_PROFILE" "$TABLES_BEGIN" "$TABLES_END" <<'PY'
import os, re, sys
mode, path, begin, end = sys.argv[1:5]
text = open(path, encoding="utf-8").read()
ours = re.compile(r"^" + re.escape(begin) + r".*?^" + re.escape(end) + r"[^\n]*(?:\n|$)", flags=re.M | re.S)
found = ours.search(text)
base = ours.sub("", text, count=1) if found else text
# A table of yours for one of the two servers or the loan system's route, as a table or as dotted keys.
for table, key in (("mcp", "outbox"), ("mcp", "los"), ("egress", "los")):
    if re.search(r"^\[" + table + r"\." + key + r"(?:\.[^\]\n]*)?\]", base, flags=re.M) or re.search(
        r"^(?:" + table + r"\.)?" + key + r"\s*[.=]", base, flags=re.M
    ):
        sys.exit(12)
limits = re.search(r"^\[limits(?:\.[^\]\n]*)?\]", base, flags=re.M) or re.search(r"^limits\s*[.=]", base, flags=re.M)
parts = [] if limits else [os.environ["TABLES_LIMITS"]]
parts.append(os.environ["TABLES_TOOLS"])
block = os.environ["TABLES_HEAD"].strip("\n") + "\n" + "\n\n".join(part.strip("\n") for part in parts) + "\n"
if found and found.group(0) == block:
    sys.exit(0)
if mode == "apply":
    open(path, "w", encoding="utf-8").write(base.rstrip("\n") + "\n\n" + block)
sys.exit(14 if found else 11 if limits else 10)
PY
}

add_tables() {
  step "Add the Part 2 tables to $BOX_PROFILE"
  local status
  set +e
  tables_edit apply
  status=$?
  set -e
  case "$status" in
    0) info "already there" ;;
    10) info "[limits], [mcp.outbox], [mcp.los] and [egress.los]" ;;
    11)
      info "[mcp.outbox], [mcp.los] and [egress.los]"
      warn "the profile already has [limits], which stays as it is (shell.timeout $(toml_json "$BOX_PROFILE" limits shell timeout)); Part 2 expects shell.timeout = 120 in it"
      ;;
    14) info "replaced the tables that an earlier copy of this sample added" ;;
    *) die "couldn't edit $BOX_PROFILE (status $status)" ;;
  esac
}

add_agent_env() {
  step "Set the Part 2 keys in [agent.env] of $BOX_PROFILE"
  local i line
  agent_env_values
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    line="$(set_agent_env "$BOX_PROFILE" "${AGENT_ENV_KEYS[$i]}" "${AGENT_ENV_VALUES[$i]}")" ||
      die "couldn't set ${AGENT_ENV_KEYS[$i]} in [agent.env] of $BOX_PROFILE"
    info "$line"
  done
}

# gateway_policy_text: the Box gateway role's Part 2 grant, rendered from iam/gateway-credit-apis.json for
# the stack's two APIs, on standard output.
gateway_policy_text() {
  services_tool gateway-policy --part 2 --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION"
}

add_gateway_policy() {
  step "Give the Box gateway's role its Part 2 grant: $GATEWAY_POLICY"
  local tmp status=0 line
  tmp="$(mktemp)"
  gateway_policy_text >"$tmp" || die "couldn't render $GATEWAY_POLICY"
  install -m 0644 "$tmp" "$GATEWAY_POLICY"
  rm -f "$tmp"
  services_tool gateway-policies add agentcore/agentcore.json "$(box_gateway_name)" "$GATEWAY_POLICY" || status=$?
  case "$status" in
    0 | 10) info "the report and loan-system routes of the four applications, exactly, and both denies; listed in the additionalPolicies of gateway $(box_gateway_name)" ;;
    *) die "couldn't list $GATEWAY_POLICY in the additionalPolicies of gateway $(box_gateway_name) (status $status): run scripts/03_services.sh connect" ;;
  esac
  if line="$(validate_policy_file "$GATEWAY_POLICY")"; then
    info "IAM Access Analyzer: $line"
  else
    warn "IAM Access Analyzer on $GATEWAY_POLICY: $line"
  fi
}

# Stops before any change when the Dockerfile, the profile or the runtime's model has no place for
# Part 2.
preflight() {
  step "Check that the project has room for Part 2"
  local file status i value policy
  for file in cases "${SERVERS[@]/#/overrides/app/agent/}" overrides/app/agent/Dockerfile.tools.snippet \
    overrides/app/agent/TEMPLATE_DOCKERFILE.sha256 "${MODULES[@]/#/overrides/app/agent/}" "${TOOLS_POLICIES[@]/#/policy/}"; do
    [[ -e "$SAMPLE_DIR/$file" ]] || die "the sample has no $file"
  done
  [[ -n "$(case_files)" ]] || die "the sample's cases/ has no APP-*.json"
  set +e
  dockerfile_edit check
  status=$?
  set -e
  case "$status" in
    0 | 10 | 11 | 13) ;;
    12) die "$DOCKERFILE has no single 'USER bedrock_agentcore' line, or no COPY of the box dist folder, so the tools block has no place to go; add overrides/app/agent/Dockerfile.tools.snippet by hand, before the line that switches to the container user" ;;
    15) die "a strands-box-sample block in $DOCKERFILE has no end line: fix it by hand, then run this script again" ;;
    *) die "couldn't read $DOCKERFILE (status $status)" ;;
  esac
  set +e
  tables_edit check
  status=$?
  set -e
  case "$status" in
    12) die "the profile already has an [mcp.outbox], [mcp.los] or [egress.los] table that this script didn't add; remove it, then run this script again" ;;
    0 | 10 | 11 | 14) ;;
    *) die "couldn't read $BOX_PROFILE (status $status)" ;;
  esac
  for policy in "${TOOLS_POLICIES[@]}"; do
    if [[ -f "$POLICY_DIR/$policy" ]] && ! head -n1 "$POLICY_DIR/$policy" | grep -qF "$POLICY_MARK"; then
      die "$POLICY_DIR/$policy is a file of yours, not the sample's: rename it (and its entry in the profile's policies), then run this script again"
    fi
  done
  agent_env_values
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    value="$(toml_json "$BOX_PROFILE" agent env "${AGENT_ENV_KEYS[$i]}")"
    [[ "$value" == null || "$value" == "$(jq -cn --arg v "${AGENT_ENV_VALUES[$i]}" '$v')" ]] ||
      [[ "${AGENT_ENV_KEYS[$i]}" == SAMPLE_PROBE_LOS_URL ]] ||
      die "[agent.env] already sets ${AGENT_ENV_KEYS[$i]} to another value: remove it, or set it to \"${AGENT_ENV_VALUES[$i]}\", then run this script again"
  done
  info "it does"
}

# Box reads the whole profile here, as build and dev do, and refuses a policy that doesn't load or
# that reuses an ID that box writes itself, such as project_read.
validate() {
  step "Check that box loads the profile and every Part 2 rule"
  command -v box >/dev/null || die "the box CLI is not on PATH (set BOX_PATH in .env)"
  local shown errors ids id count problems=0 server
  shown="$(mktemp)"
  errors="$(mktemp)"
  if ! (cd "$APP" && box profile show "../../$BOX_PROFILE" --format json --full) >"$shown" 2>"$errors"; then
    sed 's/^/      /' "$errors" >&2
    rm -f "$shown" "$errors"
    die "box refused the profile"
  fi
  ids="$(tools_rule_ids)"
  for id in $ids; do
    count="$(jq -r .policy "$shown" | grep -c "@id(\"$id\")" || true)"
    if [[ "$count" != 1 ]]; then
      warn "rule $id appears $count times in the policy that box loads"
      problems=$((problems + 1))
    fi
  done
  if jq -r .policy "$shown" | grep -qE '@id\("bureau_subscriber_only"\)|__[A-Z_]+__'; then
    warn "the policy that box loads keeps bureau_subscriber_only or a placeholder"
    problems=$((problems + 1))
  fi
  for server in outbox los; do
    if ! jq -e --arg s "$server" '.box_toml.mcp[$s].command == ["/opt/\($s)/bin/\($s)"]' "$shown" >/dev/null; then
      warn "box doesn't declare [mcp.$server] as this sample writes it"
      problems=$((problems + 1))
    fi
  done
  jq -e '.box_toml.limits.shell.timeout == 120' "$shown" >/dev/null ||
    warn "box reads [limits] shell.timeout as $(jq -c '.box_toml.limits.shell.timeout' "$shown"), not 120"
  if jq -e '.mcp.unstarted[]? | select(.server == "outbox" or .server == "los")' "$shown" >/dev/null; then
    note "on this machine $(jq -r '[.mcp.unstarted[] | select(.server == "outbox" or .server == "los") | .reason] | first' "$shown")" \
      "Box starts the servers, and writes their permits mcp_outbox_spawn and mcp_los_spawn, only inside the image, where the programs are."
  fi
  rm -f "$shown" "$errors"
  ((problems == 0)) || die "the policy or profile that box loads isn't the one this sample ships; see the warnings above"
  info "box loads each of the $(wc -w <<<"$ids" | tr -d ' ') rules of policy.dw and cases.dw once, [mcp.outbox] and [mcp.los]"
}

add() {
  local model
  model="$(model_id)"
  services_hosts
  preflight
  add_cases
  add_modules
  add_mcp
  add_dockerfile
  add_policy_files "$model"
  add_tables
  add_agent_env
  add_gateway_policy
  validate
  step "Done"
  info "Next: scripts/02_dev.sh restart, then scripts/05_verify.sh tools local"
  info "On AgentCore Runtime: scripts/04_deploy.sh, then scripts/05_verify.sh tools cloud"
}

# --- check -------------------------------------------------------------------------------------------

# Compares Part 2 in the project with this copy of the sample, read-only, and prints a line for each
# part that is missing or differs. Exit status 1 when one does: then run this script again.
check() {
  step "Compare Part 2 in the project with this copy of the sample (read-only)"
  local stale=0 module status line model i value policy
  model="$(model_id)"
  services_hosts
  if [[ -d "$APP/cases" ]] && diff -rq "$SAMPLE_DIR/cases" "$APP/cases" >/dev/null 2>&1; then
    info "$APP/cases: the sample's cases/"
  else
    warn "$APP/cases is missing or differs from the sample's cases/"
    stale=1
  fi
  for module in "${MODULES[@]}" "${SERVERS[@]}"; do
    if ! cmp -s "$OVERRIDES/$module" "$APP/$module"; then
      warn "$APP/$module is missing or differs from overrides/app/agent/$module"
      stale=1
    fi
  done
  set +e
  dockerfile_edit check
  status=$?
  set -e
  case "$status" in
    0) info "$DOCKERFILE: the tools block, as this copy of the sample writes it" ;;
    13)
      warn "$DOCKERFILE has the blocks of an earlier copy of the sample"
      stale=1
      ;;
    *)
      warn "$DOCKERFILE lacks the sample's tools block (status $status)"
      stale=1
      ;;
  esac
  line="$(grep -m1 -E '^policies[[:space:]]*=' "$BOX_PROFILE" || true)"
  for policy in "${TOOLS_POLICIES[@]}"; do
    if ! cmp -s <(policy_text "$policy" "$model") "$POLICY_DIR/$policy" || [[ "$line" != *"\"$policy\""* ]]; then
      warn "$POLICY_DIR/$policy is missing, differs from policy/$policy (for these hosts and model $model), or isn't in the profile's policies"
      stale=1
    fi
  done
  if [[ "$line" == *"\"$BUREAU_POLICY\""* ]]; then
    warn "the profile's policies still list $BUREAU_POLICY, which Part 2 replaces"
    stale=1
  fi
  set +e
  tables_edit check
  status=$?
  set -e
  case "$status" in
    0) info "$BOX_PROFILE: the Part 2 tables, as this copy of the sample writes them" ;;
    14)
      warn "$BOX_PROFILE has the Part 2 tables of an earlier copy of the sample, or of another stack"
      stale=1
      ;;
    *)
      warn "$BOX_PROFILE lacks the sample's Part 2 tables (status $status)"
      stale=1
      ;;
  esac
  agent_env_values
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    value="$(toml_json "$BOX_PROFILE" agent env "${AGENT_ENV_KEYS[$i]}")"
    if [[ "$value" != "$(jq -cn --arg v "${AGENT_ENV_VALUES[$i]}" '$v')" ]]; then
      warn "[agent.env] doesn't set ${AGENT_ENV_KEYS[$i]} = \"${AGENT_ENV_VALUES[$i]}\""
      stale=1
    fi
  done
  if ! cmp -s <(gateway_policy_text) "$GATEWAY_POLICY" ||
    ! services_tool gateway-policies check agentcore/agentcore.json "$(box_gateway_name)" "$GATEWAY_POLICY"; then
    warn "$GATEWAY_POLICY is missing, isn't the Part 2 grant for these APIs, or isn't in the gateway's additionalPolicies"
    stale=1
  fi
  if grep -qF "\"$MCP_SPEC\"" "$APP/pyproject.toml"; then
    info "$APP/pyproject.toml: $MCP_SPEC"
  else
    warn "$APP/pyproject.toml doesn't declare $MCP_SPEC"
    stale=1
  fi
  ((stale == 0)) || die "Part 2 in the project isn't this copy of the sample's: run scripts/06_add_tools.sh again"
  info "Part 2 in the project matches this copy of the sample"
}

# --- remove ------------------------------------------------------------------------------------------

# Puts Part 1's bureau rule back, for the host that the profile's bureau route names, and Part 1's grant
# for the gateway's role when the services stack can be read; 03_services.sh connect does the same.
restore_part_1() {
  local host tmp
  host="$(toml_json "$BOX_PROFILE" egress bureau destinations | jq -r 'if type == "array" then .[0] // "" else "" end')"
  if [[ "$host" =~ $HOST_PATTERN ]]; then
    tmp="$(mktemp)"
    sed "s/__BUREAU_HOST__/$host/g" "$SAMPLE_DIR/policy/$BUREAU_POLICY" >"$tmp"
    install -m 0644 "$tmp" "$POLICY_DIR/$BUREAU_POLICY"
    rm -f "$tmp"
    add_policies "$BOX_PROFILE" "$BUREAU_POLICY"
    info "$BUREAU_POLICY is back in the profile's policies, for the bureau's host"
  fi
  [[ -f "$GATEWAY_POLICY" ]] || return 0
  if [[ "$(stack_status)" =~ ^(CREATE_COMPLETE|UPDATE_COMPLETE|UPDATE_ROLLBACK_COMPLETE)$ ]] && stack_is_ours &&
    services_tool gateway-policy --part 1 --stack "$SERVICES_WORK/stack.json" --region "$AWS_REGION" >"$GATEWAY_POLICY.part1"; then
    mv "$GATEWAY_POLICY.part1" "$GATEWAY_POLICY"
    info "$GATEWAY_POLICY is Part 1's grant again: the lender's profile route, and both denies"
  else
    rm -f "$GATEWAY_POLICY.part1"
    warn "couldn't read the services stack, so $GATEWAY_POLICY keeps Part 2's routes: run scripts/03_services.sh connect"
  fi
}

remove() {
  step "Remove the tools block from $DOCKERFILE"
  py - "$DOCKERFILE" "$SNIPPET_END" "$SNIPPET_MARK" <<'PY'
import sys
path, end, mark = sys.argv[1:4]
lines = open(path, encoding="utf-8").read().splitlines(keepends=True)
kept, inside, found = [], False, False
for line in lines:
    if not inside and line.startswith(mark):
        inside, found = True, True
        continue
    if inside:
        if line.rstrip("\r\n") == end:
            inside = False
        continue
    kept.append(line)
if inside:
    sys.exit("ERROR a strands-box-sample block in " + path + " has no end line; remove it by hand")
open(path, "w", encoding="utf-8").write("".join(kept))
print("    removed" if found else "    not there")
PY

  step "Remove the Part 2 tables and [agent.env] keys from $BOX_PROFILE"
  py - "$BOX_PROFILE" "$TABLES_BEGIN" "$TABLES_END" <<'PY'
import re, sys
path, begin, end = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
block = re.compile(r"\n*^" + re.escape(begin) + r".*?^" + re.escape(end) + r"[^\n]*(?:\n|$)", flags=re.M | re.S)
new, count = block.subn("\n", text, count=1)
print("    removed the tables" if count else "    no tables of this sample (any table of yours stays)")
open(path, "w", encoding="utf-8").write(new.rstrip("\n") + "\n")
PY
  local key line policy
  for key in "${AGENT_ENV_KEYS[@]}"; do
    line="$(unset_agent_env "$BOX_PROFILE" "$key")" || die "couldn't remove $key from [agent.env] of $BOX_PROFILE"
    info "$line"
  done

  step "Remove policy.dw and cases.dw, and put Part 1's bureau rule back"
  remove_policies "$BOX_PROFILE" "${TOOLS_POLICIES[@]}"
  for policy in "${TOOLS_POLICIES[@]}"; do
    if [[ -f "$POLICY_DIR/$policy" ]] && head -n1 "$POLICY_DIR/$policy" | grep -qF "$POLICY_MARK"; then
      rm -f "$POLICY_DIR/$policy"
    elif [[ -f "$POLICY_DIR/$policy" ]]; then
      warn "$POLICY_DIR/$policy isn't the sample's file, so it stays (it's no longer in the profile's policies)"
    fi
  done
  restore_part_1
  grep -m1 '^policies' "$BOX_PROFILE" | sed 's/^/      /'

  step "Remove the read tools, the probes, both servers and the case files from $APP"
  local module
  for module in "${MODULES[@]}"; do
    rm -f "$APP/$module"
  done
  rm -rf "$APP/los" "$APP/outbox" "$APP/cases"
  if grep -qF "\"$MCP_SPEC\"" "$APP/pyproject.toml"; then
    (cd "$APP" && uv remove --quiet --no-sync mcp)
    info "removed the mcp declaration from the dependencies (strands-agents still locks it)"
  else
    info "mcp is not declared as this script declares it"
  fi
  info "Next: scripts/02_dev.sh restart, or scripts/04_deploy.sh"
}

case "${1:-add}" in
  add) add ;;
  check) check ;;
  remove) remove ;;
  *) die "usage: 06_add_tools.sh [add|check|remove]" ;;
esac
