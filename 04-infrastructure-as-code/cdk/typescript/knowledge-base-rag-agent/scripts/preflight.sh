# Checks the sample's scripts make before they call AWS. Sourced, not run:
# deploy.sh, enable-transaction-search.sh and upload-documents.sh use it, and
# test/deploy-preflight.test.ts calls these functions with a stand-in aws CLI.

RED=${RED:-'\033[0;31m'}
YELLOW=${YELLOW:-'\033[1;33m'}
NC=${NC:-'\033[0m'}
PREFLIGHT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# Print KEY's value from infrastructure/.env (ENV_FILE overrides the path), read
# the way dotenv reads it: a leading byte-order mark is ignored, the last
# assignment wins, "export " and "KEY: value" are allowed, a quoted value keeps
# what is inside its quotes, and an unquoted value ends at the first "#".
# (Multi-line quoted values aren't supported; no setting the scripts read needs
# one.) Prints nothing when the file or the key is missing.
env_file_setting() {
    local file=${ENV_FILE:-$PREFLIGHT_DIR/../infrastructure/.env} line value= q
    [ -f "$file" ] || return 0
    local first=1
    while IFS= read -r line || [ -n "$line" ]; do
        if [ $first = 1 ]; then
            line=${line#$'\xef\xbb\xbf'}
            first=0
        fi
        line=${line%$'\r'}
        [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*(=|:[[:space:]])[[:space:]]*(.*)$ ]] || continue
        value=${BASH_REMATCH[3]}
        q=${value:0:1}
        if [[ $q == \" || $q == \' || $q == \` ]] && [[ ${value:1} == *"$q"* ]]; then
            value=${value:1}
            value=${value%%"$q"*}
        else
            value=${value%%#*}
            value=${value%"${value##*[![:space:]]}"}
        fi
    done < "$file"
    printf '%s' "$value"
}

# Print a setting the way bin/app.ts sees it after dotenv: the shell's value
# when the variable is set there, even to an empty string (dotenv never
# overrides it), otherwise the value in infrastructure/.env.
setting() {
    if [ -n "${!1+set}" ]; then
        printf '%s' "${!1}"
    else
        env_file_setting "$1"
    fi
}

# Print the Region to deploy to, in the order CDK sees it: AWS_REGION, then
# AWS_DEFAULT_REGION (each from the shell, or .env when the shell doesn't set
# it), then the CLI profile. Prints nothing when none is set: there is no
# default Region.
resolve_region() {
    local r
    r=$(setting AWS_REGION)
    [ -n "$r" ] || r=$(setting AWS_DEFAULT_REGION)
    [ -n "$r" ] || r=$(aws configure get region 2>/dev/null || true)
    printf '%s' "$r"
}

# Set and export AWS_DEPLOY_REGION, AWS_REGION and AWS_DEFAULT_REGION from
# resolve_region, so every aws call and CDK use the same Region. Returns 1,
# saying why, when no Region is set or it doesn't look like one.
require_region() {
    AWS_DEPLOY_REGION=$(resolve_region)
    if [ -z "$AWS_DEPLOY_REGION" ]; then
        echo -e "${RED}❌ No AWS Region set. Set AWS_REGION in your shell or in infrastructure/.env, or a region in your AWS CLI profile.${NC}" >&2
        return 1
    fi
    if ! [[ $AWS_DEPLOY_REGION =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]]; then
        echo -e "${RED}❌ '${AWS_DEPLOY_REGION}' is not an AWS Region.${NC}" >&2
        return 1
    fi
    export AWS_DEPLOY_REGION AWS_REGION="$AWS_DEPLOY_REGION" AWS_DEFAULT_REGION="$AWS_DEPLOY_REGION"
}

# Print a stack's status in AWS_DEPLOY_REGION, or NONE when there is no such
# stack. Any other error (credentials, throttling) stops the check: "couldn't
# ask" must not read as "not there".
stack_status() {
    local out
    if out=$(aws cloudformation describe-stacks --stack-name "$1" --region "$AWS_DEPLOY_REGION" \
        --query 'Stacks[0].StackStatus' --output text 2>&1); then
        printf '%s' "$out"
    elif [[ $out == *"does not exist"* ]]; then
        printf 'NONE'
    else
        echo -e "${RED}❌ Could not check for stack $1: ${out}${NC}" >&2
        return 1
    fi
}

# Print a stack output's value. Returns 1, saying why, when the stack or the
# output is missing or the call fails.
stack_output() {
    local out
    if ! out=$(aws cloudformation describe-stacks --stack-name "$1" --region "$AWS_DEPLOY_REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text 2>&1); then
        echo -e "${RED}❌ Could not read output $2 of $1 in ${AWS_DEPLOY_REGION}: ${out}${NC}" >&2
        return 1
    fi
    if [ -z "$out" ] || [ "$out" = None ]; then
        echo -e "${RED}❌ $1 in ${AWS_DEPLOY_REGION} has no output $2. Is it deployed?${NC}" >&2
        return 1
    fi
    printf '%s' "$out"
}

# Print yes or no: does the DynamoDB table exist in AWS_DEPLOY_REGION? Any
# other error stops the check, as in stack_status.
table_exists() {
    local out
    if out=$(aws dynamodb describe-table --table-name "$1" --region "$AWS_DEPLOY_REGION" \
        --query 'Table.TableStatus' --output text 2>&1); then
        printf 'yes'
    elif [[ $out == *"ResourceNotFoundException"* ]]; then
        printf 'no'
    else
        echo -e "${RED}❌ Could not check for table $1: ${out}${NC}" >&2
        return 1
    fi
}

# The table infrastructure/lib/stacks/database-stack.ts creates, the model
# bin/app.ts uses when AGENTCORE_MODEL_ID isn't set, and the inference profile
# prefixes the runtime stack grants (a test checks all three match)
SESSIONS_TABLE=AgentCore-Sessions
DEFAULT_MODEL_ID=us.anthropic.claude-sonnet-5-5
INFERENCE_PROFILE_PREFIXES="us eu apac global us-gov jp au ca"

# Check that the agent can invoke its model in AWS_DEPLOY_REGION: a
# cross-Region inference profile (a prefix above, then ".") must exist there,
# and a model ID must exist there and support on-demand invocation (some
# models can be invoked only through a profile). Otherwise every chat would
# fail after a successful deploy. Returns 1, saying why, when it can't.
check_model() {
    local model out prefix is_profile=no
    model=$(setting AGENTCORE_MODEL_ID)
    model=${model:-$DEFAULT_MODEL_ID}
    for prefix in $INFERENCE_PROFILE_PREFIXES; do
        [[ $model == "$prefix."* ]] && is_profile=yes
    done
    if [ $is_profile = yes ]; then
        out=$(aws bedrock get-inference-profile --inference-profile-identifier "$model" \
            --region "$AWS_DEPLOY_REGION" --query status --output text 2>&1)
    else
        out=$(aws bedrock get-foundation-model --model-identifier "$model" \
            --region "$AWS_DEPLOY_REGION" --query 'modelDetails.inferenceTypesSupported' --output text 2>&1)
    fi
    local rc=$?
    if [ $rc -eq 0 ] && [ $is_profile = no ] && [[ $out != *ON_DEMAND* ]]; then
        echo -e "${RED}❌ ${model} can't be invoked directly in ${AWS_DEPLOY_REGION}; use an inference profile for it (for example us.${model} or global.${model}).${NC}" >&2
        return 1
    fi
    if [ $rc -eq 0 ]; then
        return 0
    fi
    if [[ $out == *ResourceNotFoundException* || $out == *ValidationException* ]]; then
        echo -e "${RED}❌ Bedrock has no model or inference profile ${model} in ${AWS_DEPLOY_REGION}.${NC}" >&2
        echo -e "${YELLOW}   Set AGENTCORE_MODEL_ID in infrastructure/.env to one offered there (docs/MODEL_CONFIGURATION.md).${NC}" >&2
    else
        echo -e "${RED}❌ Could not check model ${model} in ${AWS_DEPLOY_REGION}: ${out}${NC}" >&2
    fi
    return 1
}

# Stop when an earlier version of the sample is deployed here, since this
# version can't update it in place; warn about the network stack it no longer
# uses. Returns 1 to stop the deployment.
check_earlier_version() {
    local status sessions database
    status=$(stack_status AgentCoreOpenSearchStack) || return 1
    if [ "$status" != NONE ]; then
        echo -e "${RED}❌ An earlier version of this sample is deployed (AgentCoreOpenSearchStack, ${status}).${NC}" >&2
        echo -e "${YELLOW}   This version replaces its OpenSearch knowledge base and can't update it in place.${NC}" >&2
        echo -e "${YELLOW}   Remove it first: see \"Upgrading from an earlier version\" in docs/DEPLOYMENT.md.${NC}" >&2
        return 1
    fi
    sessions=$(table_exists "$SESSIONS_TABLE") || return 1
    database=$(stack_status AgentCoreDatabaseStack) || return 1
    if [ "$sessions" = yes ] && [ "$database" = NONE ]; then
        echo -e "${RED}❌ The table ${SESSIONS_TABLE} exists but no stack owns it.${NC}" >&2
        echo -e "${YELLOW}   An earlier deployment kept it (RemovalPolicy.RETAIN), and creating it again would fail.${NC}" >&2
        echo -e "${YELLOW}   Delete it if you don't need it: aws dynamodb delete-table --table-name ${SESSIONS_TABLE} --region ${AWS_DEPLOY_REGION}${NC}" >&2
        return 1
    fi
    status=$(stack_status AgentCoreNetworkStack) || return 1
    if [ "$status" != NONE ]; then
        echo -e "${YELLOW}⚠ AgentCoreNetworkStack is still deployed. This version doesn't use it, and its NAT gateway is billed by the hour.${NC}" >&2
        echo -e "${YELLOW}  Delete it: aws cloudformation delete-stack --stack-name AgentCoreNetworkStack --region ${AWS_DEPLOY_REGION}${NC}" >&2
    fi
    return 0
}
