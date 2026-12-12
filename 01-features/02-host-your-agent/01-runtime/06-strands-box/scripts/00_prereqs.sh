#!/usr/bin/env bash
# Checks the tools, credentials and model access that the sample needs. Changes nothing.
source "$(dirname "$0")/common.sh"

version_at_least() { # version_at_least <have> <want>
  [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" == "$2" ]]
}

tool_check() { # tool_check <command> <minimum version or -> <hint> <version command...>
  local name="$1" want="$2" hint="$3" have
  shift 3
  if ! command -v "$name" >/dev/null; then
    fail "$name is not installed${hint:+: $hint}"
    return
  fi
  have="$("$@" 2>&1 | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n1 || true)"
  if [[ "$want" == "-" ]] || version_at_least "${have:-0}" "$want"; then
    pass "$name ${have:-(version unknown)}"
  else
    fail "$name $have is older than $want${hint:+: $hint}"
  fi
}

step "Host"
arch="$(uname -m)" kernel="$(uname -s)" macos="" glibc="" platform=""
# The operating system and its version, for your records: macOS's version, or the name of the Linux
# distribution, then the kernel's name.
os="$kernel"
if [[ "$kernel" == Darwin ]] && command -v sw_vers >/dev/null; then
  macos="$(sw_vers -productVersion 2>/dev/null || true)"
  os="macOS ${macos:-?} ($os)"
elif [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091 # the host's own file
  pretty="$( (. /etc/os-release && printf '%s' "${PRETTY_NAME:-}") 2>/dev/null || true)"
  [[ -z "$pretty" ]] || os="$pretty ($os)"
fi
# What box's releases need besides the CPU (Box's install guide): macOS 15 or later, or on Linux,
# glibc 2.34 or later, which getconf reports as "glibc 2.34".
case "$kernel" in
  Darwin) version_at_least "${macos:-0}" 15 || platform="box $BOX_VERSION needs macOS 15 or later" ;;
  Linux)
    glibc="$(getconf GNU_LIBC_VERSION 2>/dev/null || true)"
    { [[ "${glibc#glibc }" =~ ^[0-9]+\.[0-9]+$ ]] && version_at_least "${glibc#glibc }" 2.34; } ||
      platform="box $BOX_VERSION needs glibc 2.34 or later"
    ;;
  *) platform="box runs on macOS and Linux only" ;;
esac
case "$arch" in
  arm64 | aarch64)
    if [[ -z "$platform" ]]; then
      pass "$os $arch${glibc:+, $glibc}: Box runs here, and dev can build the agent's linux/arm64 image"
    else
      fail "$os $arch${glibc:+, $glibc}: $platform"
    fi
    ;;
  *) fail "$os $arch: use an arm64 host (Apple silicon or Linux arm64). Box itself also ships for Linux x86_64, but the AgentCore CLI's Box template builds linux/arm64 images, and this sample is tested only on arm64" ;;
esac

step "Tools"
tool_check node 22.0.0 "install Node.js 22 or later (earlier releases are past end of life)" node --version
tool_check npm - "" npm --version
tool_check uv - "" uv --version
# The scripts' small Python helpers need Python 3.11 or later. common.sh picks PYTHON: the one .env
# names, else python3 when it's new enough, else one that uv finds. macOS ships Python 3.9, which
# is past end of life, as python3.
python_version="$( { [[ -n "$PYTHON" ]] && py -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'; } 2>/dev/null || true)"
if [[ -n "$python_version" ]] && version_at_least "$python_version" 3.11; then
  pass "Python $python_version for the scripts' helpers ($PYTHON)"
else
  system_python="$( { python3 --version 2>&1 || echo "no python3"; } | head -n1)"
  fail "no Python 3.11 or later for the scripts' helpers (${PYTHON:-python3}: ${python_version:-$system_python}): run 'uv python install 3.12', which the scripts then find, or set PYTHON in .env to a Python 3.11 or later"
fi
tool_check jq - "" jq --version
tool_check curl - "" curl --version
tool_check aws 2.0 "install AWS CLI version 2" aws --version
# 02_dev.sh stops agentcore dev unless every listener it starts is on loopback, and reads them with lsof.
tool_check lsof - "02_dev.sh needs it to check that agentcore dev listens only on 127.0.0.1" lsof -v
# On Linux, the dev port's listener can belong to root (docker-proxy), which lsof doesn't show:
# 02_dev.sh then reads it with ss.
if [[ "$kernel" == Linux ]]; then
  tool_check ss - "02_dev.sh needs it on Linux to see the dev port's listener when root owns it (install iproute2)" ss --version
fi
# The box on PATH must be the release that the AgentCore CLI pins: build, deploy and dev run it to
# read the profiles that the CLI writes.
if command -v box >/dev/null; then
  box_version="$(box_cli_version)"
  if [[ "$box_version" == "$BOX_VERSION" ]]; then
    pass "box $box_version ($(command -v box)), $BOX_VERSION_FROM"
  else
    fail "box ${box_version:-(unknown version)} at $(command -v box) is not $BOX_VERSION, $BOX_VERSION_FROM: install that release (README, Setup), and put its folder first on your PATH, or set BOX_PATH in .env to it"
  fi
else
  fail "box isn't on your PATH: install box $BOX_VERSION, $BOX_VERSION_FROM (README, Setup), and set BOX_PATH in .env to its folder: build, deploy and dev need it"
fi
tool="$(container_tool)"
if command -v "$tool" >/dev/null && "$tool" info >/dev/null 2>&1; then
  tool_version="$("$tool" --version 2>/dev/null | head -n1 || true)"
  pass "container tool '$tool' reaches its engine (for agentcore dev)${tool_version:+: $tool_version}"
else
  fail "container tool '$tool' can't reach a running engine: start it, or set AGENTCORE_CONTAINER_TOOL in .env (agentcore dev needs one; deploy doesn't)"
fi

step "AgentCore CLI"
if version="$(ac --version 2>/dev/null | tail -n1)" && [[ -n "$version" ]]; then
  # A release can have a higher version and no Box support, so check for the features. The help of
  # create lists each containment level with its description in parentheses; 01_create.sh passes
  # the one that CONTAINMENT names (an unknown CONTAINMENT fails below).
  create_help="$(cli_help create)"
  if [[ "$create_help" != *'--containment'* ]]; then
    fail "AgentCore CLI $version has no Box support (no create --containment): npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION"
  elif [[ "$CONTAINMENT" =~ ^(contained|private-vpc)$ && "$create_help" != *" $CONTAINMENT ("* ]]; then
    fail "AgentCore CLI $version's create doesn't offer the containment level $CONTAINMENT (CONTAINMENT in .env): npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION"
  else
    pass "AgentCore CLI $version with Box support ($(command -v "${AGENTCORE%% *}" 2>/dev/null || printf '%s' "$AGENTCORE"))"
    if [[ "$AGENTCORE" != agentcore ]]; then
      typed="$({ agentcore --version 2>/dev/null || true; } | tail -n1)"
      if [[ "$typed" == "$version" ]]; then
        pass "agentcore on your PATH, which the commands that you type run, is $typed too"
      else
        fail "the scripts run AGENTCORE=$AGENTCORE ($version), but the commands that you type run agentcore on your PATH (${typed:-none}): npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION, or take AGENTCORE out of .env"
      fi
    fi
    [[ "$version" == "$TESTED_CLI_VERSION" ]] ||
      warn "this sample was tested with the AgentCore CLI $TESTED_CLI_VERSION, not $version: the checks' expectations may differ"
    if flags="$(containment_args 2>/dev/null)"; then
      pass "CONTAINMENT=$CONTAINMENT: 01_create.sh runs create with $flags"
      [[ "$CONTAINMENT" == private-vpc ]] ||
        info "contained costs less and deploys faster, and has no VPC: Step 10 prints INFO for the VPC and DNS checks"
    else
      fail "CONTAINMENT=$CONTAINMENT: use private-vpc (this sample's default) or contained"
    fi
  fi
  if [[ "$(cli_help dev)" == *'--no-traces'* ]]; then
    pass "agentcore dev takes --no-traces, which 02_dev.sh passes so no trace collector listens on all interfaces"
  else
    fail "this AgentCore CLI has no dev --no-traces, which 02_dev.sh needs: npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION"
  fi
else
  fail "the AgentCore CLI ($AGENTCORE) doesn't run: install it on your PATH with npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION"
fi

step "AWS"
if ! aws bedrock-agentcore-control get-gateway --generate-cli-skeleton >/dev/null 2>&1; then
  fail "this AWS CLI has no bedrock-agentcore-control commands; update the AWS CLI"
fi
case "$AWS_REGION" in
  us-west-1 | ap-south-2 | us-gov-* | *-iso*-*) fail "Region $AWS_REGION has no AgentCore Runtime platform V2, which Box projects run on: deploy refuses it" ;;
esac
if aws_identity; then
  pass "credentials for account $CALLER_ACCOUNT, Region $AWS_REGION"
  profile_status="$(aws bedrock get-inference-profile --inference-profile-identifier "$MODEL_ID" \
    --query status --output text 2>/dev/null || echo unavailable)"
  if [[ "$profile_status" == "ACTIVE" ]]; then
    pass "inference profile $MODEL_ID is ACTIVE in $AWS_REGION"
  else
    fail "inference profile $MODEL_ID: $profile_status in $AWS_REGION"
  fi
  model="${MODEL_ID#*.}" # global.anthropic.x -> anthropic.x
  access="$(aws bedrock get-foundation-model-availability --model-id "$model" \
    --query authorizationStatus --output text 2>/dev/null || echo unknown)"
  if [[ "$access" == "AUTHORIZED" ]]; then
    pass "model access to $model is AUTHORIZED"
  else
    fail "model access to $model: $access (request access in the Amazon Bedrock console)"
  fi
  bootstrap="$(aws cloudformation describe-stacks --stack-name CDKToolkit \
    --query "Stacks[0].Outputs[?OutputKey=='BootstrapVersion'].OutputValue" --output text 2>/dev/null || true)"
  if [[ "$bootstrap" =~ ^[0-9]+$ ]] && ((bootstrap >= 30)); then
    pass "CDK bootstrap version $bootstrap in $AWS_REGION"
  else
    info "No CDK bootstrap stack (version 30 or later) in $AWS_REGION: the first deploy bootstraps it."
  fi
  # Deploy turns on CloudWatch Transaction Search, an account-wide setting, unless it's already on.
  destination="$(aws xray get-trace-segment-destination --output json 2>/dev/null || true)"
  if jq -e '.Destination == "CloudWatchLogs" and .Status == "ACTIVE"' <<<"${destination:-null}" >/dev/null 2>&1; then
    info "CloudWatch Transaction Search is already on in this account and $AWS_REGION; deploy leaves it as it is."
  else
    info "CloudWatch Transaction Search is off in this account and $AWS_REGION: the first deploy turns it on for the whole account in this Region, and teardown leaves it on (see scripts/04_deploy.sh)."
  fi
else
  fail "$AWS_PROBLEM"
fi

step "GitHub token"
token_source=""
if [[ -n "${GITHUB_TOKEN:-}" ]]; then
  token_source="GITHUB_TOKEN"
  pass "GITHUB_TOKEN is set (value not shown)"
elif [[ -r "$GITHUB_TOKEN_FILE" ]]; then
  token_source="the token in $GITHUB_TOKEN_FILE"
  pass "token file $GITHUB_TOKEN_FILE is readable (value not shown)"
else
  skip "no GitHub token yet: Step 3 needs GITHUB_TOKEN or $GITHUB_TOKEN_FILE"
fi
if [[ -n "$token_source" ]]; then
  # GitHub's answer to the token itself, before Box ever handles it: an expired or revoked token
  # would otherwise show up only as a 401 in Step 3's checks. A GET of /rate_limit changes nothing
  # and doesn't count against the limit.
  if github="$(load_github_token && github_token_status)"; then
    IFS=$'\t' read -r github_status github_detail <<<"$github"
    case "$github_status" in
      200) pass "GitHub accepts $token_source: ${github_detail:-?} requests per hour" ;;
      401) fail "GitHub refuses $token_source (401 ${github_detail:-Bad credentials}): it has expired, was revoked, or isn't the whole token. Create a new fine-grained, read-only token and save it in $GITHUB_TOKEN_FILE (chmod 600), or set GITHUB_TOKEN" ;;
      000) skip "couldn't reach api.github.com to check $token_source" ;;
      *) fail "GitHub answered $github_status to $token_source${github_detail:+ ($github_detail)}" ;;
    esac
  else
    fail "couldn't load $token_source (see the error above)"
  fi
fi

summary
