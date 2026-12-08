# Shared by setup.sh, run.sh and cleanup.sh. Sourced, not run. Uses only bash builtins until
# config.yaml is found, so a missing config fails fast with exit code 2.

cc_require_config() {
  if [[ ! -f config.yaml ]]; then
    echo "config.yaml not found: copy config.example.yaml to config.yaml and fill in tags.owner," \
      "agent.model_id, payments.payment_manager_arn, payments.payment_connector_id and" \
      "observability.transaction_search" >&2
    exit 2
  fi
}

# Python 3.12: $PYTHON, then python3.12 on PATH, then a uv-managed 3.12.
cc_find_python() {
  local py=""
  if [[ -n "${PYTHON:-}" ]]; then
    py="$PYTHON"
  elif command -v python3.12 >/dev/null 2>&1; then
    py="$(command -v python3.12)"
  elif command -v uv >/dev/null 2>&1; then
    py="$(uv python find 3.12 2>/dev/null || true)"
  fi
  if [[ -z "$py" ]]; then
    echo "Python 3.12 not found: install it (for example \`uv python install 3.12\`) or set PYTHON" >&2
    exit 2
  fi
  printf '%s\n' "$py"
}

# The sample's .venv with the pinned requirements, and the pinned AgentCore CLI. Each install writes a copy of
# its pin file (the sentinel) only after it succeeds, so a failed install, or a changed requirements.txt or
# package.json, installs again on the next run. package.json pins the AgentCore CLI version; no lockfile is
# written or committed.
cc_prepare() {
  local py
  if ! cmp -s requirements.txt .venv/.cc-requirements.txt; then
    py="$(cc_find_python)"
    "$py" -m venv --clear .venv
    if ! .venv/bin/python -m pip install --disable-pip-version-check --quiet -r requirements.txt; then
      echo "pip install failed: fix the cause and rerun (the next run installs again)" >&2
      exit 1
    fi
    cp requirements.txt .venv/.cc-requirements.txt
  fi
  if ! cmp -s package.json node_modules/.cc-package.json; then
    if ! command -v npm >/dev/null 2>&1; then
      echo "npm not found: install Node.js 20.12 or later" >&2
      exit 2
    fi
    if ! npm install --no-package-lock --ignore-scripts --no-audit --no-fund; then
      echo "npm install failed: fix the cause and rerun (the next run installs again)" >&2
      exit 1
    fi
    cp package.json node_modules/.cc-package.json
  fi
}
