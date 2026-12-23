#!/bin/bash
set -euo pipefail

# ============================================================================
# Receipts IDP Agent — One-Command Deploy (AgentCore CLI 1.3.0 or a later 1.x)
# Usage: ./deploy.sh [region]
# Example: ./deploy.sh us-west-2
#
# Deploys one CloudFormation stack, AgentCore-ReceiptsAgent-dev:
#   - the AgentCore resources in agentcore/agentcore.json (Runtime, Gateway + the
#     five Lambda targets, Cedar policy engine, Evaluator, online evaluation)
#   - the supplementary infra in agentcore/cdk/lib/infra-construct.ts (DynamoDB,
#     S3 inbox, Cognito M2M, SQS, AppConfig ladder, EventBridge, the Lambdas)
# The Runtime image is built in the cloud (CodeBuild), so no local container
# engine is needed (ADR-0005).
# ============================================================================

REGION="${1:-us-west-2}"
export AWS_REGION="$REGION"
export AWS_DEFAULT_REGION="$REGION"

# AgentCore CLI 1.x, 1.3.0 or later (install: npm install -g @aws/agentcore@^1.3.0)
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 12) ? 0 : 1)' \
  || { echo "ERROR: Node.js 20.12+ required by the AgentCore CLI (found $(node -v))" >&2; exit 1; }
agentcore --version | awk -F. 'NR == 1 { ok = ($1 == 1 && $2 >= 3) } END { exit !ok }' \
  || { echo "ERROR: this sample needs AgentCore CLI 1.x, version 1.3.0 or later. Run: npm install -g @aws/agentcore@^1.3.0" >&2; exit 1; }

echo "🚀 Deploying Receipts Agent to $REGION..."

# Step 0: write the deployment target. It is named "dev", so the stack is
# AgentCore-ReceiptsAgent-dev, the name the scripts and live tests look up.
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
cat > agentcore/aws-targets.json <<EOF
[
  {
    "name": "dev",
    "account": "$ACCOUNT_ID",
    "region": "$REGION"
  }
]
EOF
echo "  Target: dev ($REGION)"

# Step 1: Python deps for the local scripts (the Runtime image installs its own).
# Every local script runs with this venv's interpreter, not the system python3.
PYTHON="app/receiptsagent/.venv/bin/python"
echo "🐍 Installing agent dependencies..."
cd app/receiptsagent
[ -d .venv ] || uv venv
uv pip install -r requirements.txt --quiet
cd ../..
# Fail before provisioning anything if the seed step could not run.
"$PYTHON" -c 'import boto3' \
  || { echo "ERROR: boto3 is not importable from $PYTHON" >&2; exit 1; }

# Step 2: schema check + CDK synth, no AWS calls. The CLI installs the CDK app's dependencies.
echo "✅ Building the project..."
agentcore build

# Step 3: deploy. The CLI bootstraps CDK in the account and Region if needed, and
# enables CloudWatch Transaction Search best-effort.
echo "🚀 Deploying via agentcore deploy..."
agentcore deploy --target dev

# Step 4: seed sample data
echo "🌱 Seeding DynamoDB..."
"$PYTHON" scripts/seed_dynamodb.py --region "$REGION"

echo ""
echo "✅ Done. Test with:"
echo "   $PYTHON scripts/test_invoke.py --region $REGION"
echo "📋 Resources:  agentcore status --target dev"
echo "🧪 Local dev:  agentcore dev   (see docs/deployment.md, 'Local inner loop')"
