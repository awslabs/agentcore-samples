#!/bin/bash
set -euo pipefail

echo "=========================================="
echo "AgentCore Private IdP: Keycloak + private CA + VPC Lattice"
echo "=========================================="
echo ""

# Check prerequisites
echo "Checking prerequisites..."
for cmd in uv cdk aws agentcore npm; do
    if ! command -v "$cmd" &> /dev/null; then
        echo "Error: $cmd is not installed. See README.md > Prerequisites."
        exit 1
    fi
done
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || { echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))"; exit 1; }
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || { echo "ERROR: these samples need AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0"; exit 1; }
echo "  Prerequisites met"
echo ""

if [ -f .env ]; then
    echo "Loading configuration from .env..."
    set -a
    source .env
    set +a
fi

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export AWS_REGION=${AWS_REGION:-$(aws configure get region 2>/dev/null || echo "us-east-1")}
# boto3 reads AWS_DEFAULT_REGION, CDK (config.py) reads AWS_REGION. Keep them the same.
export AWS_DEFAULT_REGION=$AWS_REGION
export CDK_DEFAULT_ACCOUNT=$ACCOUNT_ID
echo "Account: $ACCOUNT_ID  Region: $AWS_REGION"
echo ""

# Step 1: Infrastructure (VPC, private CA, Keycloak, gateway Lambda + role)
echo "Step 1/4: Deploying infrastructure with CDK (about 20 minutes)..."
uv sync
uv run cdk bootstrap "aws://$ACCOUNT_ID/$AWS_REGION" --qualifier kcidp --toolkit-stack-name CDKToolkit-kcidp
uv run cdk deploy --all --require-approval never
echo ""

# Step 2: AgentCore Identity credential provider + Gateway (privateEndpoint + certificateConfigurations)
echo "Step 2/4: Creating the credential provider and gateway..."
uv run python setup_agentcore.py
echo ""

# Step 3: AgentCore Runtime
echo "Step 3/4: Deploying the agent runtime..."
cd agent/private-idp-keycloak-agent
cat > agentcore/aws-targets.json <<TARGETS
[{"name": "default", "account": "$ACCOUNT_ID", "region": "$AWS_REGION"}]
TARGETS
(cd agentcore/cdk && npm install --silent)
agentcore deploy
echo ""

# Step 4: Test
echo "Step 4/4: Invoking the agent..."
agentcore invoke --runtime KeycloakAgent --payload '{"prompt": "test"}'
cd ../..

echo ""
echo "=========================================="
echo "Deployment complete. Run ./cleanup_sample.sh to delete the sample resources."
echo "=========================================="
