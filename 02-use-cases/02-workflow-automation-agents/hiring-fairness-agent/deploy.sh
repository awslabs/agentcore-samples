#!/bin/bash
set -euo pipefail

# ============================================================================
# Hiring Fairness Agent — One-Command Deploy
# Usage: ./deploy.sh [region]
# Example: ./deploy.sh us-east-1
#
# Deploys (stack AgentCore-HiringFairness-dev):
# - AgentCore Runtime "hiringagent" (Strands, container, SigV4 inbound)
# - ClarifyBiasChecks: container-image Lambda + code-based evaluator (SESSION)
# - HiringFairnessJudge: custom LLM-as-a-judge evaluator (TRACE)
# - HiringFairnessOnline: online evaluation (judge + Builtin.Stereotyping)
# ============================================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# ─── Load .env if it exists ────────────────────────────────────────────────
if [ -f .env ]; then
  set -a; source .env; set +a
fi

REGION="${1:-${AWS_REGION:-us-east-1}}"
export AWS_REGION="$REGION"
export AWS_DEFAULT_REGION="$REGION"
export CDK_DEFAULT_REGION="$REGION"

# Use Finch or Docker for the Clarify Lambda container image
export CDK_DOCKER="${CDK_DOCKER:-docker}"

echo "🚀 Deploying Hiring Fairness Agent to $REGION..."
echo ""

# ─── Step 0: Configure deployment target ───────────────────────────────────
echo "📋 Step 0: Configuring deployment target..."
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
echo "   Target: $ACCOUNT_ID / $REGION"
echo ""

# ─── Step 1: Install CDK dependencies ─────────────────────────────────────
echo "📦 Step 1: Installing CDK dependencies..."
(cd agentcore/cdk && [ -d node_modules ] || npm install --quiet)
echo ""

# ─── Step 2: Install agent Python dependencies ────────────────────────────
echo "🐍 Step 2: Installing agent dependencies..."
(cd app/hiringagent && uv sync --quiet)
echo ""

# ─── Step 3: Bootstrap CDK ────────────────────────────────────────────────
echo "🏗️  Step 3: Checking CDK bootstrap..."
(cd agentcore/cdk && npx cdk bootstrap "aws://$ACCOUNT_ID/$REGION" --quiet 2>/dev/null || true)
echo ""

# ─── Step 4: Deploy via AgentCore CLI ─────────────────────────────────────
echo "🚀 Step 4: Deploying via agentcore deploy..."
agentcore deploy --target dev --yes
echo ""

# ─── Done ─────────────────────────────────────────────────────────────────
echo "✅ Done! Hiring Fairness Agent deployed to $REGION"
echo ""
echo "📋 Smoke test (one bio and its gender-flipped twin):"
echo "   python3 scripts/test_invoke.py --region $REGION"
echo ""
echo "⚖️  Run the fairness audit:"
echo "   python3 scripts/prepare_applicants.py"
echo "   python3 scripts/screen_applicants.py --region $REGION"
echo "   python3 scripts/run_fairness_gate.py --region $REGION"
echo "   python3 scripts/run_judge.py --region $REGION --focus software_engineer"
echo ""
echo "🧹 Teardown:"
echo "   ./destroy.sh $REGION"
