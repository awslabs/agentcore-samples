#!/usr/bin/env bash
# Step 3: give the agent GitHub access through the Box profile. The agent never holds the token.
#
#   03_add_github.sh          add [egress.github] to the Box profile
#   03_add_github.sh remove   remove [egress.github] again (the profile is the source of truth)
source "$(dirname "$0")/common.sh"
require_project
cd "$PROJECT_DIR" || exit 1

PROFILE="$BOX_PROFILE"
ENV_LOCAL=agentcore/.env.local

# Rewrites agentcore/.env.local without the named variables (and the CLI's comment line above an
# AGENTCORE_CREDENTIAL_* entry). With add, appends GITHUB_TOKEN from the environment. Never prints values.
rewrite_env_local() { # rewrite_env_local <add|drop>
  py - "$ENV_LOCAL" "$1" <<'PY2'
import os, sys
path, mode = sys.argv[1], sys.argv[2]
drop = ("GITHUB_TOKEN=", "AGENTCORE_CREDENTIAL_GITHUB=")
lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
kept = []
for line in lines:
    if line.startswith(drop):
        if kept and kept[-1].startswith("# API key for box egress"):
            kept.pop()
        continue
    kept.append(line)
if mode == "add":
    kept.append("GITHUB_TOKEN=" + os.environ["GITHUB_TOKEN"])
fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as out:
    out.write("\n".join(kept) + "\n")
os.replace(path + ".tmp", path)
PY2
  chmod 600 "$ENV_LOCAL"
}

remove_entry() {
  step "Remove [egress.github] from $PROFILE"
  py - "$PROFILE" <<'PY2'
import re, sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
# Drop the [egress.github] table up to the next table header, the next line that starts with
# "# strands-box-sample:", such as the start of 06_add_tools.sh's tables, or the end of the file.
new = re.sub(r"\n*\[egress\.github\]\n(?:(?!\[|# strands-box-sample:).*\n?)*", "\n", text).rstrip("\n") + "\n"
open(path, "w", encoding="utf-8").write(new)
PY2
  if jq -e '.credentials[]? | select(.name == "github")' agentcore/agentcore.json >/dev/null; then
    # Without this, deploy would keep the credential provider in AgentCore Identity.
    ac remove credential --name github
  fi
  rewrite_env_local drop
  info "done. The next deploy removes the gateway target egress-github and the credential provider."
}

add_entry() {
  load_github_token # before any change, so a missing token changes nothing

  step "Add [egress.github] to $PROFILE"
  if grep -q '^\[egress\.github\]' "$PROFILE"; then
    info "already there"
  else
    printf '\n[egress.github]\ndestinations = ["api.github.com"]\nsecret.ref = "env://GITHUB_TOKEN"\n' >>"$PROFILE"
    info "added"
  fi
  sed -n '/^\[egress\.github\]/,/^secret/p' "$PROFILE" | sed 's/^/      /'

  # agentcore dev hands each env:// key of the profile to box from the shell it runs in, so the sample
  # writes the token nowhere: 02_dev.sh exports it from your token file. Container dev keeps it, for
  # the run, in a temporary env file (mode 600) that it deletes when dev stops cleanly. Drop any copy
  # an older run left in agentcore/.env.local, so that the current token is the one in use.
  rewrite_env_local drop
  info "Restart agentcore dev to pick it up: scripts/02_dev.sh restart"
}

case "${1:-add}" in
  add) add_entry ;;
  remove) remove_entry ;;
  *) die "usage: 03_add_github.sh [add|remove]" ;;
esac
