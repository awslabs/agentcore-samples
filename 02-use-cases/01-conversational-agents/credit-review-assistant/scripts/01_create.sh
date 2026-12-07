#!/usr/bin/env bash
# Step 1: create an AgentCore project whose agent runs in a Strands Box, in a private VPC by default,
# then add this sample's agent code, model and Dogwood policies to it. Safe to run again. It changes
# nothing in AWS.
source "$(dirname "$0")/common.sh"

OVERRIDES="$SAMPLE_DIR/overrides/app/agent"
mkdir -p "$WORK_DIR"

# --containment private-vpc (this sample's default) or contained (CONTAINMENT in .env).
containment_flags="$(containment_args)"
read -r -a cargs <<<"$containment_flags"
# The model goes into a Dogwood rule (Part 2) and a URL path as it is, so it must need no encoding.
[[ "$MODEL_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] ||
  die "MODEL_ID '$MODEL_ID' needs encoding in a URL path: use an inference profile ID such as us.anthropic.claude-sonnet-5-5"
[[ "$ACTOR_ID" =~ ^[A-Za-z0-9._@-]{1,64}$ ]] ||
  die "ACTOR_ID must be 1-64 letters, digits or ._@- (the agent refuses any other actorId)"

step "Create the project (containment: $CONTAINMENT)"
if [[ -f "$PROJECT_DIR/agentcore/agentcore.json" ]]; then
  info "$PROJECT_DIR exists; skipping agentcore create"
else
  # A CLI whose create takes --model-id gets it; 1.6.0's doesn't, so the model is set below.
  model_args=()
  [[ "$(cli_help create)" != *'--model-id'* ]] || model_args=(--model-id "$MODEL_ID")
  # --skip-git: the project lives inside this sample's folder, which is already in a repository.
  (cd "$WORK_DIR" && ac create --name "$PROJECT_NAME" --template "$TEMPLATE" ${cargs[@]+"${cargs[@]}"} \
    ${model_args[@]+"${model_args[@]}"} --region "$AWS_REGION" --skip-git)
  info "Ignore the CLI's next steps above: start dev with scripts/02_dev.sh up, which passes --no-traces unless DEV_TRACES=1"
fi
cd "$PROJECT_DIR" || exit 1

step "Check that the project runs its agent in a Box"
jq -e '.projectType == "box"' agentcore/agentcore.json >/dev/null ||
  die "agentcore.json has no \"projectType\": \"box\": this AgentCore CLI doesn't create Box projects"
if ! jq -e --arg rt "$RUNTIME_NAME" '.runtimes[]? | select(.name == $rt)' agentcore/agentcore.json >/dev/null; then
  die "the project has no runtime '$RUNTIME_NAME' (99_cleanup.sh empties it): move $PROJECT_DIR aside and run this script again"
fi
[[ -f "$BOX_PROFILE" ]] || die "the project has no $BOX_PROFILE"
info "agentcore.json: $(jq -c --arg rt "$RUNTIME_NAME" '{projectType} + (.runtimes[] | select(.name == $rt) |
  {runtime: .name, box, platformVersion, modelId, containment: (.containment // "CONTAINED")}) +
  {gateways: [.agentCoreGateways[]? | {name, boundRuntime}]}' agentcore/agentcore.json)"
# Create writes the box release that the CLI pins; build and deploy set it again.
spec_box="$(jq -r --arg rt "$RUNTIME_NAME" '.runtimes[] | select(.name == $rt) | .box.version // empty' agentcore/agentcore.json)"
if [[ -n "$spec_box" && "$(box_cli_version)" != "$spec_box" ]]; then
  warn "agentcore.json runs box $spec_box, but the box CLI on your PATH is $(box_cli_version): install the release that your AgentCore CLI pins (scripts/00_prereqs.sh checks it)"
fi

step "Add the sample's Dogwood policies"
# Box loads the policy files in the profile's `policies` list from the profile's folder. Build copies
# them, byte for byte, beside the AgentCore Runtime profile. The CLI's own aws-metadata-block.dw stays.
policy_dir="$(dirname "$BOX_PROFILE")"
for policy in "${SAMPLE_POLICIES[@]}"; do
  install -m 0644 "$SAMPLE_DIR/policy/$policy" "$policy_dir/$policy"
done
add_policies "$BOX_PROFILE" "${SAMPLE_POLICIES[@]}"
info "$(printf '%s ' "${SAMPLE_POLICIES[@]}")in $policy_dir, listed in the profile's policies:"
grep -m1 '^policies' "$BOX_PROFILE" | sed 's/^/      /'

step "Add the sample's agent code"
expected="$(cat "$OVERRIDES/TEMPLATE_MAIN_PY.sha256")"
current="$(sha256_of app/agent/main.py)"
if cmp -s "$OVERRIDES/main.py" app/agent/main.py; then
  info "app/agent/main.py already has the sample's changes"
else
  [[ "$current" == "$expected" ]] ||
    warn "the template's main.py differs from the version this sample was written against; review app/agent/main.py after the copy"
  cp "$OVERRIDES/main.py" app/agent/main.py
fi
# Step 3's tool, bureau_profile (and Part 2's get_credit_report), and the fixed probes that the checks
# run with no model call.
cp "$OVERRIDES/credit_tools.py" app/agent/credit_tools.py
cp "$OVERRIDES/selftest.py" app/agent/selftest.py
# httpx is already in the template's dependencies and its uv.lock; declare it, because the tools use
# it. uv keeps the version that the lock already has, which the image installs (uv sync --frozen).
(cd app/agent && uv add --quiet --no-sync 'httpx>=0.28.1,<1')
info "app/agent: main.py, credit_tools.py, selftest.py, pyproject.toml and uv.lock updated"

# The agent answers the fixed probe payloads ({"selftest"} and {"probe"}) only when the Box profile
# gives it SAMPLE_PROBES = "1". Build keeps the key in the Runtime profile. Set it to 0 before real use.
step "The probe payloads (SAMPLE_PROBES)"
[[ "$SAMPLE_PROBES" == 0 || "$SAMPLE_PROBES" == 1 ]] ||
  warn "SAMPLE_PROBES is '$SAMPLE_PROBES': the agent answers the probe payloads only when it's 1"
line="$(set_agent_env "$BOX_PROFILE" SAMPLE_PROBES "$SAMPLE_PROBES")" ||
  die "couldn't set SAMPLE_PROBES in [agent.env] of $BOX_PROFILE"
info "[agent.env] of $BOX_PROFILE: $line"

# Build lets the Box gateway's role call only the runtime's modelId, so the agent's model must match
# it. The CLI's create writes its default model into both, so this writes MODEL_ID.
step "The model (MODEL_ID)"
if [[ "$(spec_model_id)" != "$MODEL_ID" ]]; then
  tmp="$(mktemp)"
  jq --arg rt "$RUNTIME_NAME" --arg model "$MODEL_ID" '(.runtimes[] | select(.name == $rt) | .modelId) = $model' \
    agentcore/agentcore.json >"$tmp"
  mv "$tmp" agentcore/agentcore.json
fi
if [[ "$(project_model_id)" != "$MODEL_ID" ]]; then
  py - app/agent/model/load.py "$MODEL_ID" <<'PY' || die "couldn't write MODEL_ID into app/agent/model/load.py: set model_id there by hand"
import re, sys
path, model = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
new, count = re.subn(r'model_id="[^"]*"', f'model_id="{model}"', text)
if count != 1:
    sys.exit(f"ERROR {path} names a model {count} times, not once")
open(path, "w", encoding="utf-8").write(new)
PY
fi
[[ "$(project_model_id)" == "$MODEL_ID" && "$(spec_model_id)" == "$MODEL_ID" ]] ||
  die "app/agent/model/load.py calls '$(project_model_id)' and agentcore.json has modelId '$(spec_model_id)', not MODEL_ID '$MODEL_ID'"
info "agentcore.json modelId and app/agent/model/load.py: $MODEL_ID"

# Box's usage telemetry. Only box run sends usage events, and it runs in the dev container and on
# AgentCore Runtime, where it gets the runtime's envVars from agentcore.json, not your shell's
# variables. So a BOX_TELEMETRY from .env (or your shell) goes into those envVars, which box doesn't
# give the agent. Without one, agentcore.json stays as it is.
if [[ -n "${BOX_TELEMETRY:-}" ]]; then
  step "Box's usage telemetry"
  tmp="$(mktemp)"
  jq --arg rt "$RUNTIME_NAME" --arg value "$BOX_TELEMETRY" '
    (.runtimes[] | select(.name == $rt) | .envVars) |=
      ((. // []) | map(select(.name != "BOX_TELEMETRY")) + [{name: "BOX_TELEMETRY", value: $value}])
  ' agentcore/agentcore.json >"$tmp"
  mv "$tmp" agentcore/agentcore.json
  info "agentcore.json: the runtime's envVars set BOX_TELEMETRY=$BOX_TELEMETRY for box run, under dev and on AgentCore Runtime"
fi

step "Check the AgentCore CDK library"
# The CLI's CDK app installs @aws/agentcore-cdk from npm at the version it pins.
cdk_version="$(l3_version)"
if reason="$(l3_accepts_project)"; then
  info "agentcore/cdk uses @aws/agentcore-cdk $cdk_version, which accepts this Box project"
  [[ "$cdk_version" == "$TESTED_CDK_VERSION" ]] ||
    warn "this sample was tested with @aws/agentcore-cdk $TESTED_CDK_VERSION, which the CLI's CDK app pins, not $cdk_version"
else
  warn "agentcore/cdk's @aws/agentcore-cdk ${cdk_version:-(none)} can't synthesize this Box project ($reason), so build and deploy will fail: create the project with AgentCore CLI $TESTED_CLI_VERSION (npm install -g --ignore-scripts @aws/agentcore@$TESTED_CLI_VERSION)"
fi

step "Done"
info "Project: $PROJECT_DIR"
info "Next: scripts/02_dev.sh up"
