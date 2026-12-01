#!/usr/bin/env bash
#
# Demo: Gemini harness on Amazon Bedrock AgentCore via the AgentCore CLI.
# Prints each command, runs it, and shows the real output — built for terminal recording.
# The AWS account ID is masked as <ACCOUNT> everywhere, in commands and output.
#
# Prereqs:
#   - agentcore CLI on PATH         (npm install -g @aws/agentcore@^1.3.0)
#   - AWS credentials for a preview region  (us-east-1 | us-west-2 | ap-southeast-2 | eu-central-1)
#   - A Gemini API key. Resolved automatically (in order):
#       1. $GEMINI_API_KEY if exported
#       2. demo.env next to this script  (KEY=value; gitignored — never committed)
#       3. hidden prompt
#
# Usage:
#   ./demo.sh                            # just run it
#   STEP_PAUSE=2 ./demo.sh               # add a 2s pause between steps (for recording)
#
# Note: each run uses unique, timestamp-suffixed names so you can re-record without
# hitting the soft-delete name reservation. Resources are LEFT RUNNING; cleanup
# commands are printed at the end.

set -uo pipefail

# ── Config ──────────────────────────────────────────────────────────────────
# The AgentCore CLI reads AWS_REGION before AWS_DEFAULT_REGION. Resolve the region
# the same way and export both, so the region printed below is the one deployed to.
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-west-2}}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
MODEL_ID="gemini-2.5-flash"

# Gemini API key resolution
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${GEMINI_API_KEY:-}" ] && [ -f "${SCRIPT_DIR}/demo.env" ]; then
  # shellcheck disable=SC1091
  set -a; . "${SCRIPT_DIR}/demo.env"; set +a
fi
if [ -z "${GEMINI_API_KEY:-}" ]; then
  printf 'Enter your Gemini API key (hidden): '
  read -rs GEMINI_API_KEY; printf '\n'
  [ -n "$GEMINI_API_KEY" ] || { echo "No key entered. Aborting."; exit 1; }
fi
export GEMINI_API_KEY

# ── Account (fetched silently, never displayed; masked in all output) ────────
ACCOUNT="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"
[ -n "$ACCOUNT" ] || { echo "Could not resolve AWS account. Check your credentials."; exit 1; }

# ── Pretty output + account masking ──────────────────────────────────────────
if [ -t 1 ]; then
  C_CMD=$'\033[1;36m'; C_NOTE=$'\033[1;33m'; C_OK=$'\033[1;32m'; C_OFF=$'\033[0m'
else
  C_CMD=; C_NOTE=; C_OK=; C_OFF=
fi
# Mask the account ID in any stream, line-buffered (works on macOS + Linux awk).
redact() { awk -v a="$ACCOUNT" '{ if (a != "") gsub(a, "<ACCOUNT>"); print; fflush() }'; }
# Wrap-tolerant mask: catches the account even when a command (e.g. `status`) wraps
# an ARN and splits the digits across a newline. Buffers the whole output, so use
# only for short, non-streaming commands.
redact_wrap() { ACCT="$ACCOUNT" perl -0777 -pe 'my $p=join("\\s*", map { quotemeta } split //, $ENV{ACCT}); s/$p/<ACCOUNT>/g'; }
note() { printf '\n%s# %s%s\n' "$C_NOTE" "$*" "$C_OFF"; }
# Print the command (account masked), then run it (real account), output masked.
run()  { printf '\n%s$ %s%s\n' "$C_CMD" "${1//$ACCOUNT/<ACCOUNT>}" "$C_OFF"; eval "$1" 2>&1 | redact; }
# Same, but for commands whose output may wrap the account across lines.
run_wrap() { printf '\n%s$ %s%s\n' "$C_CMD" "${1//$ACCOUNT/<ACCOUNT>}" "$C_OFF"; eval "$1" 2>&1 | redact_wrap; }
pause() { [ "${STEP_PAUSE:-0}" != "0" ] && sleep "${STEP_PAUSE}"; return 0; }

# ── Unique, readable names per run ──────────────────────────────────────────
TS="$(date +%H%M%S)"
PROJECT="gemdemo${TS}"            # project name: alphanumeric only
HARNESS="gemini_${TS}"           # harness name: letter + alphanumeric/underscore
CRED="gemini-key-${TS}"          # credential name: alphanumeric/hyphen/dot (no underscore)

node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || { echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"; exit 1; }
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || { echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"; exit 1; }

note "AgentCore CLI version"
run "agentcore --version"
note "Region: ${REGION}   Account: <ACCOUNT>   Model: ${MODEL_ID}"
pause

# Print the scoped teardown for this run's project.
print_cleanup() {
  printf '   cd %s/%s\n' "$WORKDIR" "$PROJECT"
  printf '   agentcore remove harness --name %s\n' "$HARNESS"
  printf '   agentcore remove credential --name %s\n' "$CRED"
  printf '   agentcore deploy --yes\n'
}
# Stop on a failed step: say which, and where the project is, so it can be
# inspected or torn down (a failed deploy can leave a partial stack).
fail() {
  printf '\n%sERROR: %s failed. Stopping.%s\n' "$C_NOTE" "$1" "$C_OFF"
  if [ -n "${WORKDIR:-}" ]; then
    printf 'Workspace: %s\n' "$WORKDIR"
    if [ -d "${WORKDIR}/${PROJECT}" ]; then
      printf 'If anything was deployed, clean up with:\n'
      print_cleanup
    fi
  fi
  exit 1
}

# ── 1. Create an empty harness project ──────────────────────────────────────
note "1) Create an empty project (no code-based agent)"
WORKDIR="$(mktemp -d)"; cd "$WORKDIR"
run "agentcore create --name ${PROJECT}" || fail "agentcore create"
cd "${PROJECT}" || fail "cd ${PROJECT}"
# The CLI's generated .gitignore re-includes agentcore/.cli/deployed-state.json
# (account ID, ARNs) and does not ignore agentcore/aws-targets.json (account ID).
# Drop the negation and ignore the targets file so neither is ever committed.
[[ -f .gitignore ]] || { echo "ERROR: agentcore create did not write .gitignore in $(pwd)"; exit 1; }
sed -i.bak '/^!agentcore\/\.cli\/deployed-state\.json$/d' .gitignore && rm -f .gitignore.bak
! grep -qxF '!agentcore/.cli/deployed-state.json' .gitignore \
  || { echo "ERROR: could not remove the deployed-state.json re-include from .gitignore"; exit 1; }
printf '\n# Account-specific deployment targets\nagentcore/aws-targets.json\n' >> .gitignore
pause

# ── 2. Store the Gemini API key in AgentCore Identity (value hidden) ─────────
# The key goes in on stdin (--api-key -), never as a command-line argument. The CLI
# keeps it encrypted in agentcore/.env.local (gitignored); deploy provisions it.
note "2) Store the Gemini API key in AgentCore Identity (key value hidden)"
printf '\n%s$ printf %%s "$GEMINI_API_KEY" | agentcore add credentials api-key --name %s --api-key -%s\n' "$C_CMD" "$CRED" "$C_OFF"
printf '%s' "$GEMINI_API_KEY" | agentcore add credentials api-key --name "$CRED" --api-key - 2>&1 | redact \
  || fail "agentcore add credentials"
pause

# ── 3. Add the Gemini harness (credential referenced by name) ───────────────
note "3) Add the harness — provider gemini, credential by name"
run "agentcore add harness --name ${HARNESS} --model '{\"provider\":\"gemini\",\"modelId\":\"${MODEL_ID}\",\"apiKeyCredentialName\":\"${CRED}\"}' --memory '{\"mode\":\"disabled\"}'" || fail "agentcore add harness"
run "cat app/${HARNESS}/harness.yaml" || fail "reading harness.yaml"
pause

# ── 4. Deploy ───────────────────────────────────────────────────────────────
# The first deploy creates the default target (agentcore/aws-targets.json) from
# the current AWS account and region.
note "4) Deploy to AWS"
run "agentcore deploy" || fail "agentcore deploy"
pause

# ── 5. Invoke ───────────────────────────────────────────────────────────────
note "5) Invoke the harness (live Gemini call)"
SID="$(uuidgen)"
run "agentcore invoke --harness ${HARNESS} --session-id ${SID} --prompt \"In one short sentence, what model are you and who trained you?\"" \
  || fail "agentcore invoke"
pause

# ── 6. Status ───────────────────────────────────────────────────────────────
note "6) Show deployed resources"
run_wrap "agentcore status" || fail "agentcore status"

# ── Done ────────────────────────────────────────────────────────────────────
printf '\n%s✓ Gemini harness demo complete.%s\n' "$C_OK" "$C_OFF"
note "Resources left running. To clean up (deletes this demo project's stack and credential provider):"
print_cleanup
