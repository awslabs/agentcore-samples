#!/usr/bin/env bash
# Sets up your machine for the sample: checks the AgentCore CLI on your PATH (a prerequisite:
# npm install -g --ignore-scripts @aws/agentcore@1.6.0), installs the box release that the sample was tested with in a
# folder of its own, writes .env from .env.example, and saves your GitHub token in its file. Then runs
# 00_prereqs.sh, which changes nothing. Run it again at any time: it keeps what's already in place.
#   00_setup.sh [--profile <AWS profile>] [--region <Region>] [--no-telemetry] [--no-check]
# --no-telemetry opts Box and the AgentCore CLI out of usage telemetry: it sets BOX_TELEMETRY=0 and
# AGENTCORE_TELEMETRY_DISABLED=1 in .env. --no-check skips 00_prereqs.sh.
SAMPLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
ENV_FILE="${ENV_FILE:-$SAMPLE_DIR/.env}"
usage="usage: 00_setup.sh [--profile <AWS profile>] [--region <Region>] [--no-telemetry] [--no-check]"
profile="" region="" telemetry=1 check=1
while (($#)); do
  case "$1" in
    --profile) [[ $# -ge 2 && "$2" != -* ]] || { echo "$usage" >&2; exit 2; }; profile="$2"; shift 2 ;;
    --region) [[ $# -ge 2 && "$2" != -* ]] || { echo "$usage" >&2; exit 2; }; region="$2"; shift 2 ;;
    --no-telemetry) telemetry=0; shift ;;
    --no-check) check=0; shift ;;
    -h | --help) echo "$usage"; exit 0 ;;
    *) echo "$usage" >&2; exit 2 ;;
  esac
done

stop() { printf 'ERROR %s\n' "$1" >&2; exit 1; } # before common.sh, which has die
set_env_key() { # set_env_key <key> <value>: replaces the key's line in ENV_FILE, or adds it
  local tmp
  tmp="$(mktemp "$ENV_FILE.XXXXXX")"
  awk -v key="$1" -v value="$2" '
    index($0, key "=") == 1 { if (!done) print key "=" value; done = 1; next }
    { print }
    END { if (!done) print key "=" value }' "$ENV_FILE" >"$tmp"
  mv "$tmp" "$ENV_FILE"
}

# The settings file comes first, with the profile, Region and telemetry keys, because common.sh reads it.
created_env=0
if [[ ! -f "$ENV_FILE" ]]; then
  (umask 077; cp "$SAMPLE_DIR/.env.example" "$ENV_FILE") || stop "couldn't create $ENV_FILE from .env.example"
  created_env=1
fi
if [[ -n "$profile" ]]; then
  [[ "$profile" =~ ^[A-Za-z0-9_.+=,@-]{1,128}$ ]] || stop "--profile takes a profile name: letters, digits and _.+=,@-"
fi
if [[ -n "$region" ]]; then
  [[ "$region" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || stop "--region takes a Region code, such as us-west-2"
fi
[[ -z "$profile" ]] || set_env_key AWS_PROFILE "$profile"
[[ -z "$region" ]] || set_env_key AWS_REGION "$region"
if ((telemetry == 0)); then
  set_env_key BOX_TELEMETRY 0
  set_env_key AGENTCORE_TELEMETRY_DISABLED 1
fi
export ENV_FILE
# shellcheck source=common.sh
source "$SAMPLE_DIR/scripts/common.sh"

step "Settings: $ENV_FILE"
if ((created_env)); then info "created it from .env.example"; else info "kept it"; fi
if [[ -n "$profile" ]]; then
  info "AWS_PROFILE=$profile"
elif [[ "${AWS_PROFILE:-}" == your-dev-profile ]]; then
  warn "set AWS_PROFILE in $ENV_FILE to your profile, or pass --profile"
fi
[[ -z "$region" ]] || info "AWS_REGION=$region"
if ((telemetry == 0)); then
  # common.sh exported both from .env, so this script's CLIs get them too.
  info "BOX_TELEMETRY=0, AGENTCORE_TELEMETRY_DISABLED=1: the agentcore commands that you type read your shell, so load .env there (set -a; source .env; set +a)"
  if [[ -f "$PROJECT_DIR/agentcore/agentcore.json" ]]; then
    info "the project exists: run scripts/01_create.sh again, which copies BOX_TELEMETRY into the runtime's envVars, then restart dev or deploy (04_deploy.sh)"
  fi
fi

step "The AgentCore CLI $TESTED_CLI_VERSION"
# A prerequisite on your PATH, which the commands you type use too: this script doesn't install it.
install_hint="npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION"
cli_path="$(command -v "${AGENTCORE%% *}" 2>/dev/null || true)"
have="$({ ac --version 2>/dev/null || true; } | tail -n1)"
if [[ -z "$cli_path" ]]; then
  die "the AgentCore CLI ($AGENTCORE) isn't on your PATH: $install_hint, then run this script again"
elif [[ -z "$have" ]]; then
  die "$cli_path --version fails ($({ ac --version 2>&1 || true; } | tail -n1)): the CLI needs Node.js 22 or later (node --version: $(node --version 2>/dev/null || echo none)); after updating Node, $install_hint"
elif [[ "$have" != "$TESTED_CLI_VERSION" ]]; then
  warn "$cli_path reports $have, and this sample was tested with $TESTED_CLI_VERSION: $install_hint"
else
  info "$cli_path reports $have"
fi
if [[ "$AGENTCORE" != agentcore ]]; then
  warn "AGENTCORE=$AGENTCORE (from $ENV_FILE or your environment) is the CLI that the scripts run, but the commands that you type run agentcore on your PATH ($(command -v agentcore || echo none)): take AGENTCORE out of $ENV_FILE unless both are $TESTED_CLI_VERSION"
fi

step "box $BOX_VERSION"
tmp=""
if command -v box >/dev/null && [[ "$(box_cli_version)" == "$BOX_VERSION" ]]; then
  info "kept $(command -v box)"
else
  case "$(uname -s)/$(uname -m)" in
    Darwin/arm64) target=aarch64-apple-darwin ;;
    Linux/aarch64 | Linux/arm64) target=aarch64-unknown-linux-gnu ;;
    *) die "this sample runs on an Apple silicon Mac or Linux on arm64, not $(uname -s)/$(uname -m)" ;;
  esac
  # BOX_PATH only while it holds no box: another release there stays as it is.
  dir="$HOME/.local/share/box/$BOX_VERSION"
  [[ -z "$BOX_PATH" || -e "$BOX_PATH/box" ]] || dir="$BOX_PATH"
  archive="box-cli-v$BOX_VERSION-$target.tar.gz"
  base="https://github.com/strands-agents/box/releases/download/v$BOX_VERSION"
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  if ! curl -fsSL -o "$tmp/$archive" "$base/$archive" || ! curl -fsSL -o "$tmp/SHA256SUMS.txt" "$base/SHA256SUMS.txt"; then
    die "couldn't download box $BOX_VERSION from $base"
  fi
  # The archive's own line of the release's checksums, by its exact file name.
  awk -v name="$archive" '$2 == name || $2 == "*" name' "$tmp/SHA256SUMS.txt" >"$tmp/archive.sha256"
  [[ -s "$tmp/archive.sha256" ]] || die "SHA256SUMS.txt of box $BOX_VERSION lists no $archive: nothing installed"
  # The checksums that the AgentCore CLI 1.6.0 pins for box 0.3.3, which don't come from the release.
  case "$BOX_VERSION/$target" in
    0.3.3/aarch64-apple-darwin) pinned=369010f5f64646e79dd534f8c2c41df98bb8bbd58d25e18da49b749fe9255d6b ;;
    0.3.3/aarch64-unknown-linux-gnu) pinned=98fbaab4a44e5568c8f29227c8a100a8b2df2b8c51566f919f6161423d8d3734 ;;
    *) pinned="" ;;
  esac
  [[ -z "$pinned" || "$(awk '{print $1}' "$tmp/archive.sha256")" == "$pinned" ]] ||
    die "SHA256SUMS.txt of box $BOX_VERSION doesn't list the checksum that the AgentCore CLI $TESTED_CLI_VERSION pins for $archive: nothing installed"
  if command -v sha256sum >/dev/null; then sum=(sha256sum -c -); else sum=(shasum -a 256 -c -); fi
  (cd "$tmp" && "${sum[@]}" <archive.sha256 >/dev/null 2>&1) ||
    die "$archive doesn't match the release's SHA256SUMS.txt: nothing installed"
  mkdir -p "$dir"
  tar -xzf "$tmp/$archive" -C "$dir"
  PATH="$dir:$PATH"
  [[ "$(box_cli_version)" == "$BOX_VERSION" ]] || die "$dir/box doesn't report $BOX_VERSION"
  set_env_key BOX_PATH "$dir"
  info "installed $archive in $dir (checksum checked), and set BOX_PATH"
fi

step "Your GitHub token: $GITHUB_TOKEN_FILE"
if [[ -s "$GITHUB_TOKEN_FILE" ]]; then
  info "kept it"
else
  token_dir="$(dirname "$GITHUB_TOKEN_FILE")"
  # shellcheck disable=SC2174 # 700 is for the token's own folder; parents such as ~/.config keep their usual mode
  [[ -d "$token_dir" ]] || mkdir -p -m 700 "$token_dir"
  printf 'Paste a fine-grained GitHub token with read-only access to public repositories (not shown): ' >&2
  token=""
  IFS= read -rs token || true
  printf '\n' >&2
  [[ -n "$token" ]] || die "no token: run this script again, or write the token to $GITHUB_TOKEN_FILE"
  # printf is a shell builtin, so the token never appears in a command line. umask covers a new
  # file; chmod covers an empty one that's already there, before the token goes in.
  (umask 077; [[ ! -e "$GITHUB_TOKEN_FILE" ]] || chmod 600 "$GITHUB_TOKEN_FILE"; printf '%s' "$token" >"$GITHUB_TOKEN_FILE")
  unset token
  info "saved it, readable only by you"
fi

# exec skips the EXIT trap, so the download folder goes first.
[[ -z "$tmp" ]] || rm -rf "$tmp"
if ((check)); then
  exec "$SAMPLE_DIR/scripts/00_prereqs.sh"
fi
