#!/usr/bin/env bash
# Shared settings and helpers for the sample's scripts. Source this file; don't run it.
# The settings, the output helpers, the AgentCore CLI, AWS, project, Box profile and deployment helpers
# come first; the services stack's helpers, for 03_services.sh, are at the end.

set -euo pipefail

SAMPLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

# Settings come from .env (gitignored), or the file that ENV_FILE names, then these defaults.
ENV_FILE="${ENV_FILE:-$SAMPLE_DIR/.env}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

: "${AWS_REGION:=us-west-2}"
: "${PROJECT_NAME:=creditReview}"
: "${DEPLOY_TARGET:=default}"
: "${CONTAINMENT:=private-vpc}"
: "${AGENTCORE:=agentcore}"
: "${EXPECTED_ACCOUNT_ID:=}"
# An inference profile ID: 01_create.sh writes it into agentcore.json and the agent's model/load.py.
: "${MODEL_ID:=us.anthropic.claude-sonnet-5-5}"
: "${DEV_PORT:=8080}"
: "${WORK_DIR:=$SAMPLE_DIR/.work}"
: "${BOX_PATH:=}"
# The box release that the scripts expect on your PATH (00_prereqs.sh checks it): BOX_VERSION when .env
# sets it, otherwise 0.3.3, the release that the AgentCore CLI pins and this sample was tested with.
: "${BOX_VERSION:=0.3.3}"
# 1 turns on the agent's fixed probe payloads ({"selftest"} and {"probe"}), which the checks need.
# 01_create.sh writes it into [agent.env] of the Box profile. Set it to 0 before real use.
: "${SAMPLE_PROBES:=1}"
# The synthetic loan officer (actorId of every model request, and prepared_for in the loan system),
# and the synthetic underwriter who decides (Part 2).
: "${ACTOR_ID:=loan-officer-0001}"
: "${DECIDER_ID:=underwriter-0001}"
# 1: 04_deploy.sh runs 09_harden_iam.sh before the first deploy; 0 skips it, with a warning.
: "${HARDEN_IAM:=1}"
# The services stack (Step 3) and its settings. TLS_POLICY and ENDPOINT_ACCESS_MODE apply when the stack
# is created; 03_services.sh keeps a stack's own values after that.
: "${SERVICES_STACK:=${PROJECT_NAME//_/-}-credit-services}"
: "${TLS_POLICY:=SecurityPolicy_TLS13_1_2_PFS_PQ_2025_09}"
: "${ENDPOINT_ACCESS_MODE:=STRICT}"
# Days that CloudWatch Logs keeps the deployment's log groups that have no retention yet (04_deploy.sh,
# 99_cleanup.sh), and the services stack's log groups. 0 leaves the deployment's groups as they are; the
# services stack's then keep 30.
: "${LOG_RETENTION_DAYS:=30}"
# 1 keeps agentcore dev's trace collector, which listens on all interfaces; it then also needs
# DEV_ALLOW_NON_LOOPBACK=1, which lets 02_dev.sh keep dev running with a listener that isn't on loopback.
: "${DEV_TRACES:=0}"
: "${DEV_ALLOW_NON_LOOPBACK:=0}"
WORK_DIR="${WORK_DIR/#\~/$HOME}"
case "$WORK_DIR" in /*) ;; *) WORK_DIR="$SAMPLE_DIR/$WORK_DIR" ;; esac
# Relative paths in .env are relative to the sample folder; the scripts change directory later.
absolute_path() {
  case "$1" in
    "" | /*) printf '%s' "$1" ;;
    *) printf '%s/%s' "$SAMPLE_DIR" "$1" ;;
  esac
}
BOX_PATH="$(absolute_path "${BOX_PATH/#\~/$HOME}")"
# Build, deploy and dev run the box CLI on your machine to read the profile.
if [[ -n "$BOX_PATH" ]]; then
  PATH="$BOX_PATH:$PATH"
  export PATH
fi
# AGENTCORE: the AgentCore CLI's command, agentcore on your PATH unless .env or your environment names
# another; a leading ~ is your home folder.
AGENTCORE="${AGENTCORE/#\~/$HOME}"

# The Python that runs the scripts' small helpers, which need Python 3.11 or later: PYTHON from .env when
# it's set, otherwise python3 when it's new enough, otherwise a Python 3.11 or later that uv finds.
: "${PYTHON:=}"
PYTHON="${PYTHON/#\~/$HOME}"
python_is_new_enough() { "$1" -I -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; }
if [[ -z "$PYTHON" ]]; then
  if command -v python3 >/dev/null && python_is_new_enough python3; then
    PYTHON=python3
  elif command -v uv >/dev/null; then
    PYTHON="$(cd / && uv python find --system '>=3.11' 2>/dev/null || true)"
  fi
fi
export PYTHON
# py <arguments>: runs that Python in isolated mode (-I), so it reads no PYTHON* variable and no module
# from the current folder.
py() { "${PYTHON:-python3}" -I "$@"; }

# shellcheck disable=SC2034 # used by the scripts that source this file
PROJECT_DIR="$WORK_DIR/$PROJECT_NAME"
# shellcheck disable=SC2034
TEMPLATE="agent-python-strands-box-container"
RUNTIME_NAME="agent"
# The Box profile you own (agentcore dev runs it); build and deploy generate .box/<agent>/aws/ from it.
# shellcheck disable=SC2034
BOX_PROFILE=".box/$RUNTIME_NAME/local/profile.toml"
# The sample's Part 1 Dogwood policy files (policy/), which 01_create.sh adds beside the profile.
# 03_services.sh connect adds policy/bureau-subscriber-only.dw with the bureau's route.
# shellcheck disable=SC2034
SAMPLE_POLICIES=(no-metadata.dw agentcore-memory-only.dw)
# shellcheck disable=SC2034
BUREAU_POLICY="bureau-subscriber-only.dw"
# Part 2's Dogwood files (policy/policy.dw and policy/cases.dw), which 06_add_tools.sh adds beside the
# profile in place of bureau-subscriber-only.dw.
TOOLS_POLICIES=(policy.dw cases.dw)
# shellcheck disable=SC2034
STACK_NAME="AgentCore-${PROJECT_NAME//_/-}-${DEPLOY_TARGET//_/-}"
# The release of the AgentCore CLI that this sample was tested with, and the @aws/agentcore-cdk
# version that its CDK app pins.
# shellcheck disable=SC2034
TESTED_CLI_VERSION="1.6.0"
# shellcheck disable=SC2034
TESTED_CDK_VERSION="1.6.0"

export AWS_REGION
export AWS_DEFAULT_REGION="$AWS_REGION"
if [[ -n "${AGENTCORE_CONTAINER_TOOL:-}" ]]; then
  export AGENTCORE_CONTAINER_TOOL
fi

# --- Output ----------------------------------------------------------------------------------------
if [[ -t 1 ]]; then
  BOLD=$'\e[1m' GREEN=$'\e[32m' RED=$'\e[31m' YELLOW=$'\e[33m' RESET=$'\e[0m'
else
  BOLD="" GREEN="" RED="" YELLOW="" RESET=""
fi
step() { printf '\n%s==> %s%s\n' "$BOLD" "$*" "$RESET"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '%sWARN%s  %s\n' "$YELLOW" "$RESET" "$*" >&2; }
die() {
  printf '%sERROR%s %s\n' "$RED" "$RESET" "$*" >&2
  exit 1
}

# --- Checks with a summary -------------------------------------------------------------------------
# Each check prints PASS, FAIL, SKIP or INFO, then its evidence, one line per line. INFO isn't counted.
PASSED=0 FAILED=0 SKIPPED=0
evidence() { [[ $# -eq 0 ]] || printf '%s\n' "$@" | sed 's/^/      /'; }
pass() {
  PASSED=$((PASSED + 1))
  printf '%sPASS%s  %s\n' "$GREEN" "$RESET" "$1"
  shift
  evidence "$@"
}
fail() {
  FAILED=$((FAILED + 1))
  printf '%sFAIL%s  %s\n' "$RED" "$RESET" "$1"
  shift
  evidence "$@"
}
skip() {
  SKIPPED=$((SKIPPED + 1))
  printf '%sSKIP%s  %s\n' "$YELLOW" "$RESET" "$1"
  shift
  evidence "$@"
}
note() {
  printf 'INFO  %s\n' "$1"
  shift
  evidence "$@"
}
summary() {
  printf '\n%s%d passed, %d failed, %d skipped%s\n' "$BOLD" "$PASSED" "$FAILED" "$SKIPPED" "$RESET"
  [[ $FAILED -eq 0 ]]
}

# --- AWS ---------------------------------------------------------------------------------------------
# The AWS CLI prefers exported keys over AWS_PROFILE, while the AgentCore CLI prefers AWS_PROFILE.
# Use the profile everywhere when both are set, so every tool acts as the same identity: under
# agentcore dev, Box signs the agent's AWS requests with the identity that dev resolves from here.
if [[ -n "${AWS_PROFILE:-}" ]]; then
  export AWS_PROFILE
  if [[ -n "${AWS_ACCESS_KEY_ID:-}" ]]; then
    warn "AWS_PROFILE and AWS_ACCESS_KEY_ID are both set; using the profile '$AWS_PROFILE'."
    unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
  fi
fi

# Sets CALLER_ACCOUNT, or AWS_PROBLEM and returns 1.
aws_identity() {
  AWS_PROBLEM=""
  if ! command -v aws >/dev/null; then
    AWS_PROBLEM="the AWS CLI is required"
    return 1
  fi
  if ! CALLER_ACCOUNT="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
    AWS_PROBLEM="no working AWS credentials: 'aws sts get-caller-identity' failed (check AWS_PROFILE)"
    return 1
  fi
  if [[ -n "$EXPECTED_ACCOUNT_ID" && "$CALLER_ACCOUNT" != "$EXPECTED_ACCOUNT_ID" ]]; then
    AWS_PROBLEM="the active AWS account is not EXPECTED_ACCOUNT_ID from .env"
    return 1
  fi
  export CALLER_ACCOUNT
}

require_aws() { aws_identity || die "$AWS_PROBLEM; stopping"; }

now_ms() { py -c 'import time; print(int(time.time() * 1000))'; }

# principal_name <ARN>: the name of the role or user that an ARN names: the role of an assumed-role
# session, or the last part of an IAM role or user ARN, without its path. The bureau and the loan system
# name their callers so (signed_by, requested_by). Nothing for any other ARN.
principal_name() {
  local rest
  case "$1" in
    arn:aws*:sts::*:assumed-role/*/*)
      rest="${1#*:assumed-role/}"
      printf '%s' "${rest%%/*}"
      ;;
    arn:aws*:iam::*:role/* | arn:aws*:iam::*:user/*) printf '%s' "${1##*/}" ;;
  esac
}
# caller_name: the name of the role or user of your credentials (read-only), or nothing without any.
caller_name() { principal_name "$(aws sts get-caller-identity --query Arn --output text 2>/dev/null || true)"; }

# validate_policy_file <IAM policy JSON file> [policy type]: IAM Access Analyzer's validate-policy
# (read-only, no charge) on an identity policy, or on a policy of the type given, such as
# RESOURCE_POLICY. Prints the finding types and their counts, and the issue codes of the warnings and
# suggestions, never the policy. Returns 1 when it finds an ERROR or a SECURITY_WARNING, and 2 when the
# call fails.
# Not counted: INVALID_GLOBAL_CONDITION_KEY for aws:AgentCoreRuntimeSourceArn and
# aws:AgentCoreRuntimeSourceSid. AgentCore Runtime adds both context keys to each session's
# credentials (AgentCore Developer Guide, "Use isolated sessions for agents"), and the CDK library
# scopes the role's Memory grants with them, but validate-policy doesn't know them yet. The summary
# says how many it left out.
AGENTCORE_CONTEXT_KEYS='def known: .findingType == "ERROR" and .issueCode == "INVALID_GLOBAL_CONDITION_KEY"
  and ((.findingDetails // "") | test("aws:AgentCoreRuntimeSource(Arn|Sid)"));'
validate_policy_file() {
  local out
  if ! out="$(aws accessanalyzer validate-policy --policy-type "${2:-IDENTITY_POLICY}" \
    --policy-document "file://$1" --output json 2>&1 </dev/null)"; then
    printf 'validate-policy failed: %s' "$(head -n1 <<<"$out")"
    return 2
  fi
  jq -j "$AGENTCORE_CONTEXT_KEYS"'
    [.findings[]? | select(known | not)] as $f
    | ([.findings[]? | select(known)] | length) as $known
    | [$f[] | .findingType] as $types
    | ([$f[] | select(.findingType == "WARNING" or .findingType == "SUGGESTION") | .issueCode] | unique) as $codes
    | (["ERROR", "SECURITY_WARNING", "WARNING", "SUGGESTION"] | map(. as $t | "\($t) \([$types[] | select(. == $t)] | length)") | join(", "))
      + (if ($codes | length) > 0 then "; issue codes: " + ($codes | join(", ")) else "" end)
      + (if $known > 0 then "; not counted: \($known) INVALID_GLOBAL_CONDITION_KEY for AgentCore Runtime context keys that validate-policy does not know yet" else "" end)' <<<"$out"
  jq -e "$AGENTCORE_CONTEXT_KEYS"'
    [.findings[]? | select(known | not) | select(.findingType == "ERROR" or .findingType == "SECURITY_WARNING")] | length == 0' \
    <<<"$out" >/dev/null || return 1
}

# gateway_log_counts <JSON file> [term...]: counts, never prints a message. The file holds the output
# of `aws logs filter-log-events --output json` (one or more documents with "events"), or a JSON
# object of variables, such as a runtime's environmentVariables. Prints one JSON object:
# {"items": n, "terms": {term: n}, "named": [variable names that look like a credential's]}. A term
# counts the items that contain it.
gateway_log_counts() {
  py - "$@" <<'PY'
import json, re, sys

path, terms = sys.argv[1], sys.argv[2:]
CREDENTIAL = re.compile(r"^AGENTCORE_CREDENTIAL_|TOKEN|SECRET|PASSWORD|API_KEY|PRIVATE_KEY", re.IGNORECASE)
with open(path, encoding="utf-8") as handle:
    text = handle.read()
docs, decoder, at = [], json.JSONDecoder(), 0
while True:
    while at < len(text) and text[at].isspace():
        at += 1
    if at >= len(text):
        break
    doc, at = decoder.raw_decode(text, at)
    docs.append(doc)
items, named = [], []
for doc in docs:
    if isinstance(doc, dict) and isinstance(doc.get("events"), list):
        items += [str(event.get("message", "")) for event in doc["events"] if isinstance(event, dict)]
    elif isinstance(doc, dict):
        items += [str(value) for value in doc.values()]
        named += [key for key in doc if CREDENTIAL.search(key)]
print(json.dumps({
    "items": len(items),
    "terms": {term: sum(term in item for item in items) for term in terms},
    "named": sorted(named),
}))
PY
}

# --- The AgentCore CLI ---------------------------------------------------------------------------
# ac <arguments>: runs the AgentCore CLI that AGENTCORE names, agentcore on your PATH by default.
ac() {
  local -a cli
  read -r -a cli <<<"$AGENTCORE"
  "${cli[@]}" "$@"
}

# The assistant's text, from the streamed events of agentcore invoke. The text of one content block
# arrives in pieces, which join as they are; the texts of separate blocks, such as one before a tool
# call and one after it, get a blank line between them.
answer_text() {
  sed -n 's/^data: //p' | jq --unbuffered -nRrj '
    foreach (inputs | fromjson? | .event? | objects) as $event ({text: "", seen: false, ended: false};
      ($event.contentBlockDelta.delta.text? // null) as $piece
      | if ($piece | type) == "string" then
          .text = (if .seen and .ended then "\n\n" else "" end) + $piece | .seen = true | .ended = false
        elif $event.contentBlockStop? then .text = "" | .ended = true
        else .text = ""
        end;
      .text)'
}
# answer_text_tty: answer_text for a terminal. It prints the text as it streams, an error event of the
# stream (an exception in the agent arrives as data: {"error": ...}, with HTTP 200), and any line that
# isn't an event, such as a probe's JSON or the agent's own refusal, as it came.
answer_text_tty() {
  jq --unbuffered -nRrj '
    foreach inputs as $line ({text: "", seen: false, ended: false};
      (if ($line | startswith("data: ")) then ($line | .[6:] | fromjson? // {}) else null end) as $data
      | (if ($data | type) == "object" then $data.event else null end) as $event
      | if $data == null then .text = (if $line == "" then "" else $line + "\n" end)
        elif ($data | type) == "object" and $data.error != null then .text = "\nERROR: \($data.error)\n"
        elif ($event | type) == "object" and ($event.contentBlockDelta.delta.text? | type) == "string" then
          .text = (if .seen and .ended then "\n\n" else "" end) + $event.contentBlockDelta.delta.text
          | .seen = true | .ended = false
        elif ($event | type) == "object" and $event.contentBlockStop != null then .text = "" | .ended = true
        else .text = ""
        end;
      .text)'
}

# cli_help <command>: the command's help text, with its line breaks and padding as spaces.
# 00_prereqs.sh and 01_create.sh read the help of create and dev for the features that the scripts use.
cli_help() {
  local text
  text="$(ac "$1" --help 2>&1 || true)"
  tr -s '[:space:]' ' ' <<<"$text"
}

# The create flags for CONTAINMENT: private-vpc (this sample's default) or contained, the two levels
# that the AgentCore CLI takes. Stops on any other value.
containment_args() {
  case "$CONTAINMENT" in
    contained | private-vpc) printf -- '--containment %s' "$CONTAINMENT" ;;
    *) die "CONTAINMENT must be private-vpc (this sample's default) or contained, not '$CONTAINMENT'" ;;
  esac
}

# --- Project -----------------------------------------------------------------------------------------
require_project() {
  [[ -f "$PROJECT_DIR/agentcore/agentcore.json" ]] ||
    die "no project at $PROJECT_DIR: run scripts/01_create.sh first"
}

sha256_of() {
  if command -v sha256sum >/dev/null; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# The Box gateway of the sample's runtime: the gateway that agentcore.json binds to it.
box_gateway_name() {
  local name=""
  if [[ -f "$PROJECT_DIR/agentcore/agentcore.json" ]]; then
    name="$(jq -r --arg rt "$RUNTIME_NAME" \
      'first(.agentCoreGateways[]? | select(.boundRuntime == $rt) | .name) // empty' \
      "$PROJECT_DIR/agentcore/agentcore.json")"
  fi
  printf '%s' "${name:-${RUNTIME_NAME//_/-}-box-egress}"
}

# Whether the project's CDK app has an @aws/agentcore-cdk build that can synthesize this Box project.
# This validates agentcore.json with the installed library's own project schema, as synthesis does.
# Prints the reason when it can't.
l3_accepts_project() {
  local cdk="$PROJECT_DIR/agentcore/cdk"
  if [[ ! -d "$cdk/node_modules/@aws/agentcore-cdk" ]]; then
    echo "agentcore/cdk has no @aws/agentcore-cdk installed"
    return 1
  fi
  # shellcheck disable=SC2016 # a JavaScript program
  (cd "$cdk" && node -e '
const { AgentCoreProjectSpecSchema: schema } = require("@aws/agentcore-cdk");
if (!schema) {
  console.log("this @aws/agentcore-cdk exports no project schema");
  process.exit(1);
}
const spec = JSON.parse(require("node:fs").readFileSync("../agentcore.json", "utf8"));
const result = schema.safeParse(spec);
if (!result.success) {
  const issues = result.error.issues.slice(0, 3).map((i) => `${i.path.join(".") || "agentcore.json"}: ${i.message}`);
  console.log(issues.join("; "));
  process.exit(1);
}')
}
# The version of @aws/agentcore-cdk in the project's CDK app, or nothing.
l3_version() {
  jq -r '.version // empty' "$PROJECT_DIR/agentcore/cdk/node_modules/@aws/agentcore-cdk/package.json" 2>/dev/null || true
}

# The model that the agent calls (app/agent/model/load.py), and the modelId that agentcore.json gives
# the runtime. Build allows the Box gateway's role only the modelId, so the two must match.
project_model_id() {
  { sed -n 's/.*model_id="\([^"]*\)".*/\1/p' "$PROJECT_DIR/app/agent/model/load.py" 2>/dev/null || true; } | head -n1
}
spec_model_id() {
  jq -r --arg rt "$RUNTIME_NAME" '.runtimes[]? | select(.name == $rt) | .modelId // empty' \
    "$PROJECT_DIR/agentcore/agentcore.json" 2>/dev/null || true
}

# The version of the box CLI on PATH ("box 0.3.3" prints 0.3.3), empty when there's none.
box_cli_version() { { box --version 2>/dev/null || true; } | awk '{print $2}'; }

# The container tool agentcore dev uses: AGENTCORE_CONTAINER_TOOL, else the first of docker, podman
# and finch whose CLI works (the CLI's order and test; a stopped engine still counts).
container_tool() {
  if [[ -n "${AGENTCORE_CONTAINER_TOOL:-}" ]]; then
    printf '%s' "$AGENTCORE_CONTAINER_TOOL"
    return
  fi
  local tool
  for tool in docker podman finch; do
    if command -v "$tool" >/dev/null && "$tool" --version >/dev/null 2>&1 && "$tool" build --help >/dev/null 2>&1; then
      printf '%s' "$tool"
      return
    fi
  done
  printf 'docker'
}

# agentcore dev names its container agentcore-dev-<runtime>-<first 12 hex of sha256(project root)>.
dev_container_name() {
  local root id
  root="$(cd "$PROJECT_DIR" && pwd -P)"
  if command -v sha256sum >/dev/null; then
    id="$(printf '%s' "$root" | sha256sum | cut -c1-12)"
  else
    id="$(printf '%s' "$root" | shasum -a 256 | cut -c1-12)"
  fi
  printf 'agentcore-dev-%s-%s' "$RUNTIME_NAME" "$id"
}

new_session_id() { py -c 'import uuid; print(uuid.uuid4())'; }

# The path of a run's output file in the work folder, per project: run_file build.log.
run_file() { printf '%s/%s.%s' "$WORK_DIR" "$PROJECT_NAME" "$1"; }

# --- The Box profile ---------------------------------------------------------------------------------
# Box loads the policy files in the profile's `policies` list from the profile's folder.
#   add_policies <profile> <file>...      lists each file once, after the ones already listed
#   remove_policies <profile> <file>...   takes each file off the list
add_policies() { edit_policies add "$@"; }
remove_policies() { edit_policies remove "$@"; }
edit_policies() {
  py - "$@" <<'PY'
import re, sys
mode, path, names = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(path, encoding="utf-8").read()
match = re.search(r"^policies[ \t]*=[ \t]*\[(.*?)\][ \t]*$", text, flags=re.M)
wanted = [f'"{name}"' for name in names]
if match is None:
    if mode == "add" and wanted:
        text = re.sub(r"^packs[ \t]*=", f"policies = [{', '.join(wanted)}]\npacks =", text, count=1, flags=re.M)
else:
    items = [item.strip() for item in match.group(1).split(",") if item.strip()]
    if mode == "add":
        for item in wanted:
            if item not in items:
                items.append(item)
    else:
        items = [item for item in items if item not in wanted]
    text = text[: match.start()] + "policies = [" + ", ".join(items) + "]" + text[match.end():]
open(path, "w", encoding="utf-8").write(text)
PY
}

# set_agent_env <profile> <key> <value>: sets KEY = "value" in the profile's [agent.env], adding the
# key when it's absent and replacing its value when it's there; every other key stays. Prints the
# line it wrote. unset_agent_env <profile> <key> takes the key out. Each reads the result back with
# tomllib and leaves the file as it was when the edit doesn't read back as intended.
set_agent_env() {
  py - "$@" <<'PY'
import os, re, sys, tomllib

path, key = sys.argv[1], sys.argv[2]
unset = os.environ.get("AGENT_ENV_UNSET") == "1"
value = "" if unset else sys.argv[3]
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
    sys.exit(f"ERROR {key!r} isn't a variable name")
text = open(path, encoding="utf-8").read()
lines = text.splitlines(keepends=True)
if lines and not lines[-1].endswith("\n"):
    lines[-1] += "\n"
entry = f'{key} = "' + value.replace("\\", "\\\\").replace('"', '\\"') + '"\n'
header = re.compile(r"^\[agent\.env\][ \t]*(#.*)?$")
start = next((i for i, line in enumerate(lines) if header.match(line.rstrip("\n"))), None)
if start is None:
    if not unset:
        lines += ["\n", "[agent.env]\n", entry]
else:
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    key_line = re.compile(r"^[ \t]*(" + re.escape(key) + r'|"' + re.escape(key) + r'")[ \t]*=')
    found = [i for i in range(start + 1, end) if key_line.match(lines[i])]
    if found:
        for i in reversed(found):
            del lines[i]
        if not unset:
            lines.insert(found[0], entry)
    elif not unset:
        last = max((i for i in range(start + 1, end) if lines[i].strip() and not lines[i].lstrip().startswith("#")), default=start)
        lines.insert(last + 1, entry)
new = "".join(lines)
try:
    env = tomllib.loads(new).get("agent", {}).get("env", {})
except tomllib.TOMLDecodeError as error:
    sys.exit(f"ERROR the edit of [agent.env] in {path} doesn't read as TOML ({error}); the file is unchanged")
if (key in env) if unset else (env.get(key) != value):
    sys.exit(f"ERROR the profile sets [agent.env] in a way this edit doesn't handle; set {key} in {path} by hand")
if new != text:
    open(path, "w", encoding="utf-8").write(new)
print(f"{key} removed" if unset else entry.strip())
PY
}
unset_agent_env() { AGENT_ENV_UNSET=1 set_agent_env "$1" "$2" ""; }

# toml_json <file> <key>...: the value at that key path of a TOML file, as JSON with sorted keys, or
# null. Build writes the Runtime profile in its own TOML layout (dotted keys become tables, arrays
# get spaces), so the checks compare values, not text. It reads TOML with tomllib, which is why the
# scripts' Python (PYTHON in common.sh) must be 3.11 or later.
toml_json() {
  py - "$@" <<'PY'
import json, sys, tomllib
path, keys = sys.argv[1], sys.argv[2:]
with open(path, "rb") as handle:
    value = tomllib.load(handle)
for key in keys:
    value = value.get(key) if isinstance(value, dict) else None
print(json.dumps(value, sort_keys=True, separators=(",", ":")))
PY
}

# profile_changes <local profile> <Runtime profile> [json]: what build changed in the Box profile for
# AgentCore Runtime, compared as TOML values, one line per table: + added, - removed, ~ changed, =
# unchanged. It prints table and key names only, plus a backend's URL template, the program names
# and options that the agent's command gained or lost, and "(stand-in)" for an AWS stand-in key; it
# never prints a value of [agent.env] or any other value of yours. The policy files are compared
# byte for byte, beside each profile. With json, it prints the same as one JSON object, for checks.
profile_changes() {
  py - "$@" <<'PY'
import json, os, sys, tomllib

local_path, aws_path = sys.argv[1], sys.argv[2]
as_json = len(sys.argv) > 3 and sys.argv[3] == "json"
profiles = []
for path in (local_path, aws_path):
    with open(path, "rb") as handle:
        profiles.append(tomllib.load(handle))
NAMED = {"egress", "telemetry", "mcp", "tool", "options"}


def leaves(node, path=()):
    for key, value in node.items():
        here = path + (key,)
        if isinstance(value, dict) and value:
            yield from leaves(value, here)
        else:
            yield here, value


def section_of(path, value):
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value) and len(path) == 2:
        return path, ""
    if len(path) >= 3 and (path[0] in NAMED or path[0] == "agent"):
        return path[:2], ".".join(path[2:])
    return path[:1], ".".join(path[1:])


def sections(profile):
    found = {}
    for path, value in leaves(profile):
        if len(path) == 1 and path[0] in ("packs", "policies"):
            continue
        section, key = section_of(path, value)
        found.setdefault(section, {})[key] = value
    return found


def label(section, entries):
    name = ".".join(section)
    return f"[[{name}]]" if "" in entries and len(entries) == 1 else f"[{name}]"


def command_words(command):
    words = []
    for word in command if isinstance(command, list) else []:
        word = str(word)
        if word.startswith("-"):
            words.append(word.split("=", 1)[0])
        elif "/" in word:
            words.append(word.rsplit("/", 1)[-1])
    return words


old, new = (sections(profile) for profile in profiles)
lines, unchanged, report = [], [], {"sections": {}}
packs_old, packs_new = (profile.get("packs", []) for profile in profiles)
added_packs = [p for p in packs_new if p not in packs_old]
removed_packs = [p for p in packs_old if p not in packs_new]
if added_packs or removed_packs:
    lines.append("~ packs: " + ", ".join([f"+ {p}" for p in added_packs] + [f"- {p}" for p in removed_packs]))
pol_old, pol_new = (profile.get("policies", []) for profile in profiles)


def same_file(name):
    paths = [os.path.join(os.path.dirname(path), name) for path in (local_path, aws_path)]
    if not all(os.path.isfile(path) for path in paths):
        return False
    return open(paths[0], "rb").read() == open(paths[1], "rb").read()


differs = [name for name in pol_old if name in pol_new and not same_file(name)]
missing = [name for name in pol_old if name not in pol_new]
if pol_old == pol_new and not differs:
    unchanged.append("policies (byte for byte)")
else:
    lines.append("~ policies: " + ", ".join([f"- {n}" for n in missing] + [f"+ {n}" for n in pol_new if n not in pol_old]
                                            + [f"{n} differs" for n in differs]))
report.update(packs=packs_new, policies_missing=missing, policies_differ=differs, policies_same=pol_old == pol_new and not differs)
order = list(new) + [section for section in old if section not in new]
for section in order:
    before, after = old.get(section), new.get(section)
    name = label(section, after or before)
    if before is None or after is None:
        mark = "+" if before is None else "-"
        entries = after or before
        detail = ", ".join(key for key in entries if key)
        if section[0] == "egress" and before is None:
            # A route that build added: its backend, or the host it reaches directly.
            backends = [b for b in entries.get("backends") or [] if isinstance(b, dict)]
            hosts = ", ".join(str(host) for host in entries.get("destinations") or [])
            detail = ("backend " + ", ".join(str(b.get("url")) for b in backends)) if backends else f"direct to {hosts}"
        lines.append(f"{mark} {name}" + (f": {detail}" if detail else ""))
        report["sections"][name] = "added" if before is None else "removed"
        continue
    parts = []
    for key in list(after) + [key for key in before if key not in after]:
        if key not in before:
            stand_in = " (stand-in)" if section == ("agent", "env") and after[key] == "box-stand-in" else ""
            if section[0] == "egress" and key == "backends":
                parts.append("+ backend " + ", ".join(str(b.get("url")) for b in after[key] if isinstance(b, dict)))
            else:
                parts.append(f"+ {key}{stand_in}")
        elif key not in after:
            parts.append(f"- {key}")
        elif before[key] != after[key]:
            if section == ("agent",) and key == "command":
                gained = [w for w in command_words(after[key]) if w not in command_words(before[key])]
                lost = [w for w in command_words(before[key]) if w not in command_words(after[key])]
                parts.append("command: " + ", ".join([f"+ {w}" for w in gained] + [f"- {w}" for w in lost] or ["changed"]))
            elif section[0] == "egress" and key == "backends":
                parts.append("backend " + ", ".join(str(b.get("url")) for b in after[key] if isinstance(b, dict)))
            else:
                parts.append(key or "changed")
    if parts:
        lines.append(f"~ {name}: " + ", ".join(parts))
        report["sections"][name] = "changed"
    else:
        unchanged.append(name)
        report["sections"][name] = "unchanged"
env_old, env_new = (profile.get("agent", {}).get("env", {}) for profile in profiles)
report["env_same"] = sorted(key for key in env_old if key in env_new and env_old[key] == env_new[key])
command = profiles[1].get("agent", {}).get("command", [])
report["reload"] = any(str(word).startswith("--reload") for word in command)
if unchanged:
    lines.append("= " + ", ".join(unchanged))
print(json.dumps(report, sort_keys=True) if as_json else "\n".join(lines))
PY
}

# --- The bureau (Step 3), and Part 2's case folder and servers ----------------------------------------
# Whether 03_services.sh connect has given the profile you own the bureau's route, [egress.bureau].
bureau_connected() {
  [[ -f "$PROJECT_DIR/$BOX_PROFILE" ]] && grep -q '^\[egress\.bureau\]' "$PROJECT_DIR/$BOX_PROFILE"
}

# policy_rule_ids <file>...: the rule IDs that those policy files of the sample (policy/) define, one per
# line. tools_rule_ids: Part 2's.
policy_rule_ids() {
  local file
  for file in "$@"; do
    if [[ -f "$SAMPLE_DIR/policy/$file" ]]; then
      sed -n 's/^@id("\([a-z0-9_]*\)").*/\1/p' "$SAMPLE_DIR/policy/$file"
    fi
  done | sort -u
}
tools_rule_ids() { policy_rule_ids "${TOOLS_POLICIES[@]}"; }

# A decision line of decisions.jq or cw_decisions.jq (verdict, action, method, target, rule) that is a
# refusal by one of Part 2's history rules after a case read, as an extended regular expression. Such a
# refusal shows that the Box read a case file: Box's records don't name a file operation, and a listing
# records an fs:read of the folder too, which the history rules don't match.
# shellcheck disable=SC2034 # read by Part 2's scripts
HISTORY_DENY=$'^deny\t([^\t]*\t){3}no_(email|memory)_after_case_file$'

# Whether 06_add_tools.sh has added Part 2 to the profile: [mcp.outbox] and [mcp.los], and policy.dw
# and cases.dw in its policies.
tools_enabled() {
  local profile="$PROJECT_DIR/$BOX_PROFILE" line policy
  [[ -f "$profile" ]] && grep -q '^\[mcp\.outbox\]' "$profile" && grep -q '^\[mcp\.los\]' "$profile" || return 1
  line="$(grep -m1 -E '^policies[[:space:]]*=' "$profile" || true)"
  for policy in "${TOOLS_POLICIES[@]}"; do
    [[ "$line" == *"\"$policy\""* ]] || return 1
  done
}

# --- The deployment ----------------------------------------------------------------------------------
# load_status: agentcore status for DEPLOY_TARGET in STATUS (.work/<project>.status.json), and the
# deployed runtime's ARN, ID and log group, and the Memory's ARN when there is one. Read-only: status
# reads the stack. Run it in the project folder.
load_status() {
  STATUS="$(run_file status.json)"
  ac status --target "$DEPLOY_TARGET" >"$STATUS" 2>/dev/null || die "agentcore status failed: deploy first (scripts/04_deploy.sh)"
  RUNTIME_ARN="$(deployed runtime arn)"
  # shellcheck disable=SC2034 # read by the scripts that source this file
  MEMORY_ARN="$(deployed memory arn)"
  [[ -n "$RUNTIME_ARN" ]] || die "no deployed runtime in agentcore status"
  RUNTIME_ID="${RUNTIME_ARN##*/}"
  RUNTIME_LOG_GROUP="/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}-DEFAULT"
}

# deployed <resourceType> <field>: a field of the deployed resource, from agentcore status.
deployed() {
  jq -r --arg t "$1" --arg f "$2" \
    '[.resources[] | select(.resourceType == $t and (.deploymentState // "deployed") == "deployed") | .[$f] // empty] | first // empty' \
    "$STATUS"
}

# The log group and stream of Box's records on AgentCore Runtime, in BOX_GROUP and BOX_STREAM: the
# runtime's own group and otel-rt-logs, or a cloudwatch_logs [telemetry] table of your own in the profile.
# shellcheck disable=SC2034 # BOX_STREAM is read by the scripts that source this file
box_records_target() {
  BOX_GROUP="$(sed -n 's/^log_group *= *"\([^"]*\)".*/\1/p' "$PROJECT_DIR/$BOX_PROFILE" | head -n1)"
  BOX_STREAM="$(sed -n 's/^log_stream *= *"\([^"]*\)".*/\1/p' "$PROJECT_DIR/$BOX_PROFILE" | head -n1)"
  if [[ -z "$BOX_GROUP" ]]; then
    BOX_GROUP="$RUNTIME_LOG_GROUP"
    BOX_STREAM=otel-rt-logs
  fi
}

# The deployment's CloudWatch log groups, by exact name, one per line, read-only: each runtime's
# /aws/bedrock-agentcore/runtimes/<runtime ID>-DEFAULT, and from the stack's own resources each image
# build's /aws/codebuild/<project>, each Lambda function's /aws/lambda/<function>, and each log group
# the stack declares. Prints nothing when the stack doesn't exist. Never matches names by pattern,
# which would catch other people's groups in a shared account.
deployment_log_groups() {
  local resources
  resources="$(aws cloudformation list-stack-resources --stack-name "$STACK_NAME" --output json 2>/dev/null)" || return 0
  jq -r '.StackResourceSummaries[]? | select(.PhysicalResourceId != null) |
    if .ResourceType == "AWS::BedrockAgentCore::Runtime" then "/aws/bedrock-agentcore/runtimes/\(.PhysicalResourceId)-DEFAULT"
    elif .ResourceType == "AWS::CodeBuild::Project" then "/aws/codebuild/\(.PhysicalResourceId)"
    elif .ResourceType == "AWS::Lambda::Function" then "/aws/lambda/\(.PhysicalResourceId)"
    elif .ResourceType == "AWS::Logs::LogGroup" then .PhysicalResourceId
    else empty end' <<<"$resources" | sort -u
}

# log_group_retention <group>: prints the days CloudWatch Logs keeps the group's events, "none" for
# never expires, "absent" when there's no such group, or "unknown: <error>". Read-only, exact name.
log_group_retention() {
  local out
  if ! out="$(aws logs describe-log-groups --log-group-name-prefix "$1" --output json 2>&1 </dev/null)"; then
    printf 'unknown: %s' "$(head -n1 <<<"$out")"
    return
  fi
  jq -r --arg g "$1" '[.logGroups[]? | select(.logGroupName == $g)] |
    if length == 0 then "absent" else (.[0].retentionInDays // "none" | tostring) end' <<<"$out"
}

# report_log_retention <group>...: prints each group with its retention. Read-only.
report_log_retention() {
  local group days
  for group in "$@"; do
    days="$(log_group_retention "$group")"
    case "$days" in
      none) info "$group: never expires" ;;
      absent) info "$group: not there (deleted, or not created yet)" ;;
      unknown:*) warn "$group: couldn't read it (${days#unknown: })" ;;
      *) info "$group: $days days" ;;
    esac
  done
}

# The values CloudWatch Logs accepts for a retention period, in days.
LOG_RETENTION_VALUES=(1 3 5 7 14 30 60 90 120 150 180 365 400 545 731 1096 1827 2192 2557 2922 3288 3653)
valid_retention_days() { [[ " ${LOG_RETENTION_VALUES[*]} " == *" $1 "* ]]; }

# set_log_retention <group>...: gives LOG_RETENTION_DAYS to each group that has no retention, and
# prints each change. Groups that have a retention keep it. Does nothing when LOG_RETENTION_DAYS is 0.
set_log_retention() {
  local group before after
  if [[ "$LOG_RETENTION_DAYS" == 0 ]]; then
    info "LOG_RETENTION_DAYS=0: the retention of these log groups stays as it is"
    return 0
  fi
  valid_retention_days "$LOG_RETENTION_DAYS" ||
    die "LOG_RETENTION_DAYS=$LOG_RETENTION_DAYS isn't a CloudWatch Logs retention period: use 0 or one of ${LOG_RETENTION_VALUES[*]}"
  for group in "$@"; do
    before="$(log_group_retention "$group")"
    case "$before" in
      none)
        if aws logs put-retention-policy --log-group-name "$group" --retention-in-days "$LOG_RETENTION_DAYS" </dev/null; then
          after="$(log_group_retention "$group")"
          if [[ "$after" =~ ^[0-9]+$ ]]; then
            info "$group: never expires -> $after days"
          else
            info "$group: never expires -> $LOG_RETENTION_DAYS days (set; CloudWatch Logs doesn't show it yet)"
          fi
        else
          warn "$group: couldn't set a retention period"
        fi
        ;;
      absent) info "$group: not there; nothing to set" ;;
      unknown:*) warn "$group: couldn't read it (${before#unknown: }); left as it is" ;;
      *) info "$group: keeps its $before days" ;;
    esac
  done
}

# --- The deployment's other leftovers ---------------------------------------------------------------
# Teardown deletes the stack, but CodeBuild keeps the records of the image builds, and the CDK
# bootstrap bucket keeps the versions that deploy uploaded. The scripts record exactly what this
# project's deploys made: 99_cleanup.sh deletes those build records, and those asset versions only
# with --delete-cdk-assets, because other Box projects' stacks with the same assets share the
# objects. The CDK app of a Box project keeps every asset of its stack under strands-box/, and other
# CDK apps keep theirs at the root of the bucket.

# The image build projects of the stack (read-only), one per line.
stack_codebuild_projects() {
  aws cloudformation list-stack-resources --stack-name "$STACK_NAME" --output json 2>/dev/null |
    jq -r '.StackResourceSummaries[]? | select(.ResourceType == "AWS::CodeBuild::Project") | .PhysicalResourceId // empty' || true
}

# Adds the build IDs of the stack's image build projects to the project's record (read-only in AWS).
record_codebuild_builds() {
  local project file
  file="$(run_file codebuild-builds.txt)"
  touch "$file"
  for project in $(stack_codebuild_projects); do
    aws codebuild list-builds-for-project --project-name "$project" --output json 2>/dev/null |
      jq -r '.ids[]?' >>"$file" || true
  done
  LC_ALL=C sort -u -o "$file" "$file"
}

# The CDK bootstrap bucket that deploy uploads assets to, or nothing (read-only).
cdk_assets_bucket() {
  aws cloudformation describe-stacks --stack-name CDKToolkit --output json 2>/dev/null |
    jq -r '.Stacks[0].Outputs[]? | select(.OutputKey == "BucketName") | .OutputValue' || true
}

# cdk_versions <bucket> <file>: saves "key<TAB>version ID" of every object version in the bucket,
# sorted (read-only): only those under strands-box/ when the project's CDK app puts its assets
# there, so the listing doesn't page through every other app's assets. An unknown or missing bucket
# gives an empty file.
cdk_versions() {
  local -a prefix=()
  : >"$2"
  [[ -n "$1" ]] || return 0
  if grep -q "bucketPrefix: 'strands-box/'" "$PROJECT_DIR/agentcore/cdk/bin/cdk.ts" 2>/dev/null; then
    prefix=(--prefix strands-box/)
  fi
  aws s3api list-object-versions --bucket "$1" ${prefix[@]+"${prefix[@]}"} --output json 2>/dev/null |
    jq -r '.Versions[]? | [.Key, .VersionId] | @tsv' | LC_ALL=C sort -u >"$2" || true
}

# record_cdk_uploads <bucket> <versions before deploy>: adds to the project's record each object
# version that appeared during the deploy and whose key the deploy's own asset manifests
# (agentcore/cdk/cdk.out/*.assets.json) name for that bucket. Run in the project folder.
record_cdk_uploads() {
  local bucket="$1" before="$2" after keys record manifests=()
  [[ -n "$bucket" ]] || return 0
  manifests=(agentcore/cdk/cdk.out/*.assets.json)
  [[ -f "${manifests[0]}" ]] || return 0
  after="$(mktemp)"
  keys="$(mktemp)"
  record="$(run_file cdk-uploads.tsv)"
  cdk_versions "$bucket" "$after"
  jq -r --arg bucket "$bucket" --arg account "${CALLER_ACCOUNT:-}" --arg region "$AWS_REGION" '
    .files // {} | .[] | .destinations // {} | .[]
    | select((.bucketName // "" | gsub("\\$\\{AWS::AccountId\\}"; $account) | gsub("\\$\\{AWS::Region\\}"; $region)) == $bucket)
    | .objectKey' "${manifests[@]}" | LC_ALL=C sort -u >"$keys"
  LC_ALL=C comm -13 "$before" "$after" |
    awk -F'\t' -v bucket="$bucket" 'NR == FNR { named[$1]; next } ($1 in named) { print bucket "\t" $1 "\t" $2 }' "$keys" - \
      >>"$record"
  [[ -s "$record" ]] && LC_ALL=C sort -u -o "$record" "$record"
  rm -f "$after" "$keys"
}

# --- Box's decision records on AgentCore Runtime ---------------------------------------------------
# cloud_records <log group> <stream> <start ms> <end ms> <output>: saves the records of that time
# window as `aws logs filter-log-events` JSON, once no new record has arrived for two polls 15 s apart
# (at most 3 minutes). Read-only. No --query: with --output text the CLI applies it to each page.
cloud_records() {
  local group="$1" stream="$2" start="$3" end="$4" out="$5" count=-1 now same=0
  for _ in $(seq 1 12); do
    aws logs filter-log-events --log-group-name "$group" --log-stream-names "$stream" \
      --start-time "$start" --end-time "$end" --output json >"$out" 2>/dev/null || echo '{"events": []}' >"$out"
    now="$(jq '.events | length' "$out")"
    if [[ "$now" == "$count" && "$now" != 0 ]]; then
      same=$((same + 1))
      ((same >= 2)) && return 0
    else
      same=0
    fi
    count="$now"
    sleep 15
  done
}

# --- The services stack ----------------------------------------------------------------------------
# For scripts/03_services.sh (deploy, check, connect, allow-gateway, reset, remove, delete). Its Python
# helper, services/stack_tool.py, renders the template, signs and sends the gate's requests (SigV4, as
# botocore signs them) and checks what AWS reports. The helper obtains the credentials it signs with
# itself, from the AWS CLI, so they are never in a shell variable, an argument, a file or the output.
SERVICES_DIR="$SAMPLE_DIR/services"
SERVICES_WORK="$WORK_DIR/services"
# The tag that marks the stack as this sample's; 03_services.sh delete deletes no stack without it.
SERVICES_TAG_KEY="sample"
SERVICES_TAG_VALUE="credit-review-assistant"
# The cfn-lint version that this sample pins: only its findings decide the gate's G8 (03_services.sh,
# which runs it with uvx when it isn't on PATH). 00_prereqs.sh reads it too.
# shellcheck disable=SC2034 # read by 03_services.sh and 00_prereqs.sh
CFN_LINT_VERSION="1.61.0"
services_tool() { py "$SERVICES_DIR/stack_tool.py" "$@"; }

# The account of an ARN (its fifth field).
arn_account() { printf '%s' "$1" | cut -d: -f5; }

# deployer_principal_arn: the IAM role or user ARN of your credentials, with the role's path (for an
# assumed role, the role's ARN from iam get-role), which the stack names as DeployerPrincipalArn.
# Returns 1 for any other kind of identity, such as the root user.
deployer_principal_arn() {
  local arn role
  arn="$(aws sts get-caller-identity --query Arn --output text)" || return 1
  case "$arn" in
    arn:aws*:sts::*:assumed-role/*/*)
      role="${arn#*:assumed-role/}"
      aws iam get-role --role-name "${role%%/*}" --query Role.Arn --output text
      ;;
    arn:aws*:iam::*:user/*) printf '%s\n' "$arn" ;;
    *) return 1 ;;
  esac
}

# stack_status: the services stack's status, "absent", or "unknown: <first line of the error>". Writes
# the stack's description to $SERVICES_WORK/stack.json when it exists.
stack_status() {
  local out
  mkdir -p "$SERVICES_WORK"
  if out="$(aws cloudformation describe-stacks --stack-name "$SERVICES_STACK" --output json 2>&1)"; then
    printf '%s' "$out" >"$SERVICES_WORK/stack.json"
    jq -r '.Stacks[0].StackStatus' "$SERVICES_WORK/stack.json"
  elif grep -q 'does not exist' <<<"$out"; then
    echo absent
  else
    echo "unknown: $(head -n1 <<<"$out")"
  fi
}

# stack_output <key> and stack_parameter <key>: a value from $SERVICES_WORK/stack.json, or nothing.
stack_output() { jq -r --arg k "$1" '.Stacks[0].Outputs[]? | select(.OutputKey == $k) | .OutputValue' "$SERVICES_WORK/stack.json"; }
stack_parameter() { jq -r --arg k "$1" '.Stacks[0].Parameters[]? | select(.ParameterKey == $k) | .ParameterValue' "$SERVICES_WORK/stack.json"; }
# stack_is_tagged: the stack carries this sample's tag (even a failed create keeps it). stack_is_ours:
# also the two API outputs, which a complete create or update has.
stack_is_tagged() {
  jq -e --arg k "$SERVICES_TAG_KEY" --arg v "$SERVICES_TAG_VALUE" \
    '(.Stacks[0].Tags // []) | any(.Key == $k and .Value == $v)' "$SERVICES_WORK/stack.json" >/dev/null
}
stack_is_ours() { stack_is_tagged && [[ -n "$(stack_output BureauApiId)" && -n "$(stack_output LosApiId)" ]]; }

# stack_role_names: the names of the stack's own IAM roles (its two functions', the two underwriters' and
# NoPermissionRole), one per line. Read-only.
stack_role_names() {
  aws cloudformation describe-stack-resources --stack-name "$SERVICES_STACK" \
    --query "StackResources[?ResourceType=='AWS::IAM::Role'].PhysicalResourceId" --output text | tr '\t' '\n'
}

# gate_answer <status> <headers file> <body file>: names one answer of the sample's APIs, as
# "<kind><TAB><detail>" (stack_tool.py classify): lambda-<status> (a function's own answer: the stubs give
# 503), missing-token (an unsigned request, or a missing route: never proof alone), explicit-deny (IAM's
# refusal "with an explicit deny in a resource-based policy": the gate's own), not-authorized (any other
# refusal of execute-api:Invoke, such as an implicit deny), bad-signature, forbidden, validator, throttled,
# no-answer or other-<status> (other-404: a signed path that routes to no method). The headers file is
# `curl -D` output; the detail never holds the caller's ARN or the account.
gate_answer() { services_tool classify "$1" "$2" "$3"; }

# gateway_role_arn: the role of this project's deployed Box gateway, from bedrock-agentcore-control
# get-gateway .roleArn, as load_deployment in 05_verify.sh reads it. Returns 1, printing nothing, when
# the project has no deployed Box gateway. Read-only; run it in the project folder.
gateway_role_arn() {
  local status arn
  status="$(ac status --target "$DEPLOY_TARGET" 2>/dev/null)" || return 1
  arn="$(jq -r --arg gw "$(box_gateway_name)" '[.resources[]? | select(.resourceType == "gateway" and .name == $gw
    and (.deploymentState // "deployed") == "deployed") | .arn // empty] | first // empty' <<<"$status" 2>/dev/null)" || return 1
  [[ -n "$arn" ]] || return 1
  aws bedrock-agentcore-control get-gateway --gateway-identifier "${arn##*/}" --query roleArn --output text
}
