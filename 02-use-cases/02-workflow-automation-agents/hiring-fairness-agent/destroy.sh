#!/bin/bash
set -euo pipefail

# ============================================================================
# Hiring Fairness Agent — One-Command Teardown
# Usage: ./destroy.sh [region]
# Example: ./destroy.sh us-east-1
#
# Destroys ALL resources created by deploy.sh: the AgentCore Runtime, both
# evaluators, the online evaluation config, the Clarify Lambda and its ECR
# image, IAM roles and log groups. Local files in data/ are not touched.
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

REGION="${1:-${AWS_REGION:-us-east-1}}"
export AWS_REGION="$REGION"
export AWS_DEFAULT_REGION="$REGION"
export CDK_DEFAULT_REGION="$REGION"
export CDK_DOCKER="${CDK_DOCKER:-docker}"

echo "🗑️  Destroying Hiring Fairness Agent in $REGION..."
echo ""

# Ensure aws-targets.json exists with the correct region
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export CDK_DEFAULT_ACCOUNT="$ACCOUNT_ID"
cat > agentcore/aws-targets.json <<TARGETS
[
  {
    "name": "dev",
    "account": "$ACCOUNT_ID",
    "region": "$REGION"
  }
]
TARGETS

cd agentcore/cdk
if [ ! -d "node_modules" ]; then
  echo "📦 Installing CDK dependencies..."
  npm install --quiet
fi

echo "💥 Destroying stack AgentCore-HiringFairness-dev..."
npm run build --silent
npx cdk destroy --all --force
rm -rf dist
cd ../..
echo ""

echo "✅ Done! All Hiring Fairness Agent resources destroyed in $REGION."
echo ""
echo "To redeploy: ./deploy.sh $REGION"
