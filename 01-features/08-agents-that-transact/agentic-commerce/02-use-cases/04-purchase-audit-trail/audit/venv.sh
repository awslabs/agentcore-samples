# Sourced by observability.sh and audit.sh: create .venv with the pinned requirements, once.
# The copy of requirements.txt is written only after the install succeeds, so a failed or outdated
# install runs again on the next call.
audit_venv() {
  if cmp -s requirements.txt .venv/.audit-requirements.txt; then
    return 0
  fi
  local py=""
  for candidate in "${PYTHON:-}" python3.12 python3; do
    if [[ -n "$candidate" ]] && command -v "$candidate" >/dev/null 2>&1 &&
      "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      py="$candidate"
      break
    fi
  done
  if [[ -z "$py" ]]; then
    echo "Python 3.12 or later not found: install it or set PYTHON" >&2
    exit 2
  fi
  "$py" -m venv --clear .venv
  if ! .venv/bin/python -m pip install --disable-pip-version-check --quiet -r requirements.txt; then
    echo "pip install failed: fix the cause and rerun" >&2
    exit 1
  fi
  cp requirements.txt .venv/.audit-requirements.txt
}
