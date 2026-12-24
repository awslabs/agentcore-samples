# Checks scripts/deploy.sh makes before it deploys anything. Sourced, not run:
# test/deploy-preflight.test.ts calls these functions with a stand-in aws CLI.

RED=${RED:-'\033[0;31m'}
YELLOW=${YELLOW:-'\033[1;33m'}
NC=${NC:-'\033[0m'}

# Print KEY's value from infrastructure/.env (ENV_FILE overrides the path), read
# the way dotenv reads it: the last assignment wins, an "export " prefix is
# allowed, surrounding quotes are removed, and an unquoted value ends at " #".
# Prints nothing when the file or the key is missing.
env_file_setting() {
    local file=${ENV_FILE:-infrastructure/.env} line value=
    [ -f "$file" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%$'\r'}
        [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*(.*)$ ]] || continue
        value=${BASH_REMATCH[2]}
        if [[ $value =~ ^\"([^\"]*)\" ]] || [[ $value =~ ^\'([^\']*)\' ]]; then
            value=${BASH_REMATCH[1]}
        elif [[ $value == \#* ]]; then
            value=
        else
            value=${value%%[[:space:]]#*}
            value=${value%"${value##*[![:space:]]}"}
        fi
    done < "$file"
    printf '%s' "$value"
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
    sessions=$(table_exists AgentCore-Sessions) || return 1
    database=$(stack_status AgentCoreDatabaseStack) || return 1
    if [ "$sessions" = yes ] && [ "$database" = NONE ]; then
        echo -e "${RED}❌ The table AgentCore-Sessions exists but no stack owns it.${NC}" >&2
        echo -e "${YELLOW}   An earlier deployment kept it (RemovalPolicy.RETAIN), and creating it again would fail.${NC}" >&2
        echo -e "${YELLOW}   Delete it if you don't need it: aws dynamodb delete-table --table-name AgentCore-Sessions --region ${AWS_DEPLOY_REGION}${NC}" >&2
        return 1
    fi
    status=$(stack_status AgentCoreNetworkStack) || return 1
    if [ "$status" != NONE ]; then
        echo -e "${YELLOW}⚠ AgentCoreNetworkStack is still deployed. This version doesn't use it, and its NAT gateway is billed by the hour.${NC}" >&2
        echo -e "${YELLOW}  Delete it: aws cloudformation delete-stack --stack-name AgentCoreNetworkStack --region ${AWS_DEPLOY_REGION}${NC}" >&2
    fi
    return 0
}
