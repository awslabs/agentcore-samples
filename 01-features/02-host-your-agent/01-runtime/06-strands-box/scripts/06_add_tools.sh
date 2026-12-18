#!/usr/bin/env bash
# Step 6: give the agent Box's Shell over a project folder, and a local MCP server, outbox, with
# send_email. Box decides each command that its Shell runs, each file operation of the Shell, each
# request, and each call to the outbox server, which Box starts in a sandbox of its own. The outbox
# sends nothing: it writes a file. Adds nothing in AWS. Safe to run again: a run after you update the
# sample replaces what an earlier copy of it added.
#
#   06_add_tools.sh          add the project folder, the agent's shell tool and probes, the outbox
#                            server, the image's block, the profile's tables and [agent.env] keys,
#                            and policy/policy.dw
#   06_add_tools.sh check    compare what's in the project with this copy of the sample (read-only)
#   06_add_tools.sh remove   take all of them out again
#
# Then restart agentcore dev (02_dev.sh restart) and check it (05_verify.sh tools local), or deploy
# (04_deploy.sh) and check it there (05_verify.sh tools cloud).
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
SERVER=outbox/outbox_server.py
POLICY_DIR="$(dirname "$BOX_PROFILE")"
POLICY_MARK="// strands-box-sample:"
# strands-agents already locks mcp; this declares it, because the agent's outbox client imports it.
MCP_SPEC="mcp>=1.30.0,<2"
# On AgentCore Runtime the agent runs under opentelemetry-instrument, with the AWS Distro for
# OpenTelemetry (ADOT), and Box relays its log records and spans to the runtime's log group.
# AWS_GENAI_INSTRUMENTATION = "disabled" skips ADOT's own instrumentors, so its MCP instrumentor
# neither adds to the MCP frames nor records send_email's arguments on spans; Strands' MCP client
# still adds trace context to each tool call's params._meta there, which it doesn't under dev.
# OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT = "false" keeps the messages of each model call,
# tool results included, out of the log records of the botocore instrumentation: ADOT sets it to
# "true" unless it's set. gen_ai_unredacted_attributes= with no names turns on Strands' redaction of
# every sensitive span attribute: prompts, answers, the system prompt, and tool inputs and results.
# Remove a key, or name the attributes to keep, to see them in the logs and traces.
AGENT_ENV_KEYS=(AWS_GENAI_INSTRUMENTATION OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT OTEL_SEMCONV_STABILITY_OPT_IN)
AGENT_ENV_VALUES=(disabled false "gen_ai_unredacted_attributes=")

for helper in add_policies remove_policies tools_rule_ids set_agent_env unset_agent_env toml_json; do
  declare -F "$helper" >/dev/null || die "scripts/common.sh has no $helper: use the scripts of one copy of this sample"
done
[[ -f "$BOX_PROFILE" ]] || die "the project has no $BOX_PROFILE"
[[ -f "$DOCKERFILE" ]] || die "the project has no $DOCKERFILE: Part 2 needs the container template ($TEMPLATE)"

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
IFS= read -r -d '' TABLES_TOOLS <<'TOML' || true
# The outbox MCP server, a local stdio server that Box starts in a sandbox of its own when the
# agent runs the `outbox` alias with no arguments. Box decides the start (shell:spawn), each MCP
# request (mcp:call) and each tool call (outbox::Action::"<tool>"); policy.dw holds the rules. The
# server's own file access is these lists, which Box grants with no fs:* decision. Its network
# requests go through Box's egress proxy under the agent's policy, and it gets the placeholder of
# each credential route, so it keeps no HTTP client.
[mcp.outbox]
type = "stdio"
command = ["/opt/outbox/bin/outbox"]
workspace = "/opt/outbox/data"

[mcp.outbox.env]
PYTHONDONTWRITEBYTECODE = "1"
PYTHONUTF8 = "1"

# The program is a script whose #! line names /app/.venv/bin/python, which resolves to
# /usr/local/bin/python3.12: on Linux, Box starts it only when these lists cover that chain.
[mcp.outbox.filesystem]
read = ["/opt/outbox", "/app/.venv", "/usr/local/lib", "/usr/lib/aarch64-linux-gnu"]
read_file = ["/usr/local/bin/python3.12"]
write = ["/opt/outbox/data"]
# strands-box-sample: end of the tools (Part 2)
TOML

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

# policy/policy.dw with the runtime's model ID in place of __MODEL_ID__, on standard output.
policy_text() { sed "s/__MODEL_ID__/$1/g" "$SAMPLE_DIR/policy/policy.dw"; }

# --- add ---------------------------------------------------------------------------------------------

add_project() {
  step "Copy the project folder into $APP/project"
  # The image moves it to the container user's home, and writes its .env (Dockerfile.tools.snippet).
  rm -rf "$APP/project"
  cp -R "$SAMPLE_DIR/project" "$APP/project"
  find "$APP/project" -name __pycache__ -prune -exec rm -rf {} +
  find "$APP/project" \( -name .env -o -name '.env.*' \) -exec rm -f {} +
  info "$(cd "$APP/project" && find . -type f | sed 's|^\./||' | sort | tr '\n' ' ')"
}

add_modules() {
  step "Add the agent's shell tool and probes, and the outbox server, to $APP"
  local module
  for module in "${MODULES[@]}"; do
    install -m 0644 "$OVERRIDES/$module" "$APP/$module"
  done
  rm -rf "$APP/outbox"
  mkdir -p "$APP/outbox"
  install -m 0755 "$OVERRIDES/$SERVER" "$APP/$SERVER"
  info "${MODULES[*]} $SERVER"
  grep -q 'find_spec("box_shell")' "$APP/main.py" ||
    warn "$APP/main.py doesn't load the shell tool and the outbox: run scripts/01_create.sh again to install the sample's main.py"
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

add_policy_file() {
  step "Add policy/policy.dw beside the profile, for the runtime's model $1"
  local tmp
  tmp="$(mktemp)"
  policy_text "$1" >"$tmp"
  install -m 0644 "$tmp" "$POLICY_DIR/policy.dw"
  rm -f "$tmp"
  add_policies "$BOX_PROFILE" "${TOOLS_POLICIES[@]}"
  info "policy.dw in $POLICY_DIR, listed in the profile's policies after the Part 1 files:"
  grep -m1 '^policies' "$BOX_PROFILE" | sed 's/^/      /'
}

# tables_edit check|apply: whether the Part 2 tables are in the profile as this copy of the sample
# writes them, and with apply, appends them, in place of any older ones. Exit status: 0 already
# there, 10 go in, 11 go in beside the profile's own [limits], 12 the profile has an [mcp.outbox]
# table of its own, 14 replace tables that an earlier copy wrote.
tables_edit() {
  TABLES_HEAD="$TABLES_HEAD" TABLES_LIMITS="$TABLES_LIMITS" TABLES_TOOLS="$TABLES_TOOLS" \
    py - "$1" "$BOX_PROFILE" "$TABLES_BEGIN" "$TABLES_END" <<'PY'
import os, re, sys
mode, path, begin, end = sys.argv[1:5]
text = open(path, encoding="utf-8").read()
ours = re.compile(r"^" + re.escape(begin) + r".*?^" + re.escape(end) + r"[^\n]*(?:\n|$)", flags=re.M | re.S)
found = ours.search(text)
base = ours.sub("", text, count=1) if found else text
if re.search(r"^\[mcp\.outbox(?:\.[^\]\n]*)?\]", base, flags=re.M) or re.search(r"^(?:mcp\.)?outbox\s*[.=]", base, flags=re.M):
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
    10) info "[limits] and [mcp.outbox]" ;;
    11)
      info "[mcp.outbox]"
      warn "the profile already has [limits], which stays as it is (shell.timeout $(toml_json "$BOX_PROFILE" limits shell timeout)); Part 2 expects shell.timeout = 120 in it"
      ;;
    14) info "replaced the tables that an earlier copy of this sample added" ;;
    *) die "couldn't edit $BOX_PROFILE (status $status)" ;;
  esac
}

add_agent_env() {
  step "Set the Part 2 keys in [agent.env] of $BOX_PROFILE"
  local i line
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    line="$(set_agent_env "$BOX_PROFILE" "${AGENT_ENV_KEYS[$i]}" "${AGENT_ENV_VALUES[$i]}")" ||
      die "couldn't set ${AGENT_ENV_KEYS[$i]} in [agent.env] of $BOX_PROFILE"
    info "$line"
  done
}

# Stops before any change when the Dockerfile, the profile or the runtime's model has no place for
# Part 2.
preflight() {
  step "Check that the project has room for Part 2"
  local file status i value
  for file in project "overrides/app/agent/${SERVER}" overrides/app/agent/Dockerfile.tools.snippet \
    overrides/app/agent/TEMPLATE_DOCKERFILE.sha256 "${MODULES[@]/#/overrides/app/agent/}" policy/policy.dw; do
    [[ -e "$SAMPLE_DIR/$file" ]] || die "the sample has no $file"
  done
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
    12) die "the profile already has an [mcp.outbox] table that this script didn't add; remove it, then run this script again" ;;
    0 | 10 | 11 | 14) ;;
    *) die "couldn't read $BOX_PROFILE (status $status)" ;;
  esac
  if [[ -f "$POLICY_DIR/policy.dw" ]] && ! head -n1 "$POLICY_DIR/policy.dw" | grep -qF "$POLICY_MARK"; then
    die "$POLICY_DIR/policy.dw is a file of yours, not the sample's: rename it (and its entry in the profile's policies), then run this script again"
  fi
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    value="$(toml_json "$BOX_PROFILE" agent env "${AGENT_ENV_KEYS[$i]}")"
    [[ "$value" == null || "$value" == "\"${AGENT_ENV_VALUES[$i]}\"" ]] ||
      die "[agent.env] already sets ${AGENT_ENV_KEYS[$i]} to another value: remove it, or set it to \"${AGENT_ENV_VALUES[$i]}\", then run this script again"
  done
  grep -q '^\[egress\.github\]' "$BOX_PROFILE" ||
    warn "the profile has no [egress.github] (scripts/03_add_github.sh), so Part 2's GitHub probes skip"
  info "it does"
}

# Box reads the whole profile here, as build and dev do, and refuses a policy that doesn't load or
# that reuses an ID that box writes itself, such as project_read.
validate() {
  step "Check that box loads the profile and every Part 2 rule"
  command -v box >/dev/null || die "the box CLI is not on PATH (set BOX_PATH in .env)"
  local shown errors ids id count problems=0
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
  if ! jq -e '.box_toml.mcp.outbox.command == ["/opt/outbox/bin/outbox"]' "$shown" >/dev/null; then
    warn "box doesn't declare [mcp.outbox] as this sample writes it"
    problems=$((problems + 1))
  fi
  jq -e '.box_toml.limits.shell.timeout == 120' "$shown" >/dev/null ||
    warn "box reads [limits] shell.timeout as $(jq -c '.box_toml.limits.shell.timeout' "$shown"), not 120"
  if jq -e '.mcp.unstarted[]? | select(.server == "outbox")' "$shown" >/dev/null; then
    note "on this machine $(jq -r '[.mcp.unstarted[] | select(.server == "outbox") | .reason] | first' "$shown")" \
      "Box starts the server, and writes its permit mcp_outbox_spawn, only inside the image, where the program is."
  fi
  rm -f "$shown" "$errors"
  ((problems == 0)) || die "the policy or profile that box loads isn't the one this sample ships; see the warnings above"
  info "box loads each of the $(wc -w <<<"$ids" | tr -d ' ') rules of policy.dw once, and [mcp.outbox]"
}

add() {
  local model
  model="$(model_id)"
  preflight
  add_project
  add_modules
  add_mcp
  add_dockerfile
  add_policy_file "$model"
  add_tables
  add_agent_env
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
  local stale=0 module status line model i value
  model="$(model_id)"
  if [[ -d "$APP/project" ]] &&
    diff -rq -x __pycache__ -x .env -x '.env.*' "$SAMPLE_DIR/project" "$APP/project" >/dev/null 2>&1; then
    info "$APP/project: the sample's project/"
  else
    warn "$APP/project is missing or differs from the sample's project/"
    stale=1
  fi
  for module in "${MODULES[@]}" "$SERVER"; do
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
  if ! cmp -s <(policy_text "$model") "$POLICY_DIR/policy.dw" || [[ "$line" != *'"policy.dw"'* ]]; then
    warn "$POLICY_DIR/policy.dw is missing, differs from policy/policy.dw (for model $model), or isn't in the profile's policies"
    stale=1
  fi
  set +e
  tables_edit check
  status=$?
  set -e
  case "$status" in
    0) info "$BOX_PROFILE: the Part 2 tables, as this copy of the sample writes them" ;;
    14)
      warn "$BOX_PROFILE has the Part 2 tables of an earlier copy of the sample"
      stale=1
      ;;
    *)
      warn "$BOX_PROFILE lacks the sample's Part 2 tables (status $status)"
      stale=1
      ;;
  esac
  for i in "${!AGENT_ENV_KEYS[@]}"; do
    value="$(toml_json "$BOX_PROFILE" agent env "${AGENT_ENV_KEYS[$i]}")"
    if [[ "$value" != "\"${AGENT_ENV_VALUES[$i]}\"" ]]; then
      warn "[agent.env] doesn't set ${AGENT_ENV_KEYS[$i]} = \"${AGENT_ENV_VALUES[$i]}\""
      stale=1
    fi
  done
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
if count:
    print("    removed the tables")
else:
    # No markers: drop [mcp.outbox] and its sub-tables, each up to the next table, and leave [limits].
    new, count = re.subn(r"\n*^\[mcp\.outbox(?:\.[^\]\n]*)?\]\n(?:(?!\[).*\n?)*", "\n", text, flags=re.M)
    print("    the profile had no Part 2 markers; removed [mcp.outbox] and left any [limits]" if count else "    no tables")
open(path, "w", encoding="utf-8").write(new.rstrip("\n") + "\n")
PY
  local key line
  for key in "${AGENT_ENV_KEYS[@]}"; do
    line="$(unset_agent_env "$BOX_PROFILE" "$key")" || die "couldn't remove $key from [agent.env] of $BOX_PROFILE"
    info "$line"
  done

  step "Remove policy.dw"
  remove_policies "$BOX_PROFILE" "${TOOLS_POLICIES[@]}"
  if [[ -f "$POLICY_DIR/policy.dw" ]] && head -n1 "$POLICY_DIR/policy.dw" | grep -qF "$POLICY_MARK"; then
    rm -f "$POLICY_DIR/policy.dw"
  elif [[ -f "$POLICY_DIR/policy.dw" ]]; then
    warn "$POLICY_DIR/policy.dw isn't the sample's file, so it stays (it's no longer in the profile's policies)"
  fi
  grep -m1 '^policies' "$BOX_PROFILE" | sed 's/^/      /'

  step "Remove the shell tool, the probes, the outbox server and the project folder from $APP"
  local module
  for module in "${MODULES[@]}"; do
    rm -f "$APP/$module"
  done
  rm -rf "$APP/outbox" "$APP/project"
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
