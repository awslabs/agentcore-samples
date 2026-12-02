#!/usr/bin/env bash
# Create the S3 bucket, the S3 Files file system and access point (no VPC, no mount
# targets), build the arm64 image and push it to ECR. Writes envvars.config.
#
#   ./setup.sh [region]          default us-east-1
#
# Re-running keeps the agent name and pushes a new image tag; then run deploy.py
# again to update the Runtime.
set -euo pipefail
cd "$(dirname "$0")"

REGION="${1:-${AGENTCORE_REGION:-us-east-1}}"
STACK_NAME="agentcore-claude-code-s3files-public"
ECR_REPO="agentcore-claude-code-public"

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
BUCKET_NAME="${AGENTCORE_BUCKET:-agentcore-${ACCOUNT_ID}-${REGION}}"

# Keep the agent name across runs so deploy.py updates the same Runtime and role.
if [ -f envvars.config ] && grep -q '^AGENTCORE_AGENT_NAME=' envvars.config; then
    AGENT_NAME=$(grep '^AGENTCORE_AGENT_NAME=' envvars.config | cut -d= -f2)
else
    AGENT_NAME="claude_code_public_$(date +%s | tail -c 6)"
fi
IMAGE_TAG="$(date +%Y%m%d%H%M%S)"
ECR_URI="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com/${ECR_REPO}:${IMAGE_TAG}"

echo "Region:  ${REGION}"
echo "Account: ${ACCOUNT_ID}"
echo "Bucket:  ${BUCKET_NAME}"
echo "Agent:   ${AGENT_NAME}"
echo "Stack:   ${STACK_NAME}"

# ── S3 bucket that backs the file system ─────────────────────────────────────

# --expected-bucket-owner makes sure we never reuse a bucket in someone else's account.
if aws s3api head-bucket --bucket "${BUCKET_NAME}" \
        --expected-bucket-owner "${ACCOUNT_ID}" 2>/dev/null; then
    echo "Bucket exists in this account: ${BUCKET_NAME} (its settings are left unchanged)"
else
    echo "Creating bucket: ${BUCKET_NAME}"
    if [ "${REGION}" = "us-east-1" ]; then
        aws s3api create-bucket --bucket "${BUCKET_NAME}" --region "${REGION}" >/dev/null
    else
        aws s3api create-bucket --bucket "${BUCKET_NAME}" --region "${REGION}" \
            --create-bucket-configuration LocationConstraint="${REGION}" >/dev/null
    fi
    aws s3api put-public-access-block --bucket "${BUCKET_NAME}" --region "${REGION}" \
        --public-access-block-configuration \
        BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
    aws s3api put-bucket-encryption --bucket "${BUCKET_NAME}" --region "${REGION}" \
        --server-side-encryption-configuration \
        '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
    aws s3api put-bucket-policy --bucket "${BUCKET_NAME}" --region "${REGION}" --policy "{
      \"Version\": \"2012-10-17\",
      \"Statement\": [{
        \"Sid\": \"DenyInsecureTransport\",
        \"Effect\": \"Deny\",
        \"Principal\": \"*\",
        \"Action\": \"s3:*\",
        \"Resource\": [\"arn:aws:s3:::${BUCKET_NAME}\", \"arn:aws:s3:::${BUCKET_NAME}/*\"],
        \"Condition\": {\"Bool\": {\"aws:SecureTransport\": \"false\"}}
      }]
    }"
    # S3 Files requires versioning on the bucket it syncs with.
    aws s3api put-bucket-versioning --bucket "${BUCKET_NAME}" --region "${REGION}" \
        --versioning-configuration Status=Enabled
fi

# ── S3 Files file system and access point ────────────────────────────────────

echo ""
echo "Deploying stack ${STACK_NAME}..."
aws cloudformation deploy \
    --template-file cfn-s3files.yaml \
    --stack-name "${STACK_NAME}" \
    --region "${REGION}" \
    --parameter-overrides BucketName="${BUCKET_NAME}" \
    --capabilities CAPABILITY_NAMED_IAM \
    --no-fail-on-empty-changeset

stack_output() {
    aws cloudformation describe-stacks --stack-name "${STACK_NAME}" --region "${REGION}" \
        --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
S3FILES_FS_ID=$(stack_output S3FilesFileSystemId)
S3FILES_AP_ARN=$(stack_output S3FilesAccessPointArn)
echo "  File system:  ${S3FILES_FS_ID}"
echo "  Access point: ${S3FILES_AP_ARN}"

# ── arm64 image ──────────────────────────────────────────────────────────────

aws ecr describe-repositories --repository-names "${ECR_REPO}" --region "${REGION}" >/dev/null 2>&1 \
    || aws ecr create-repository --repository-name "${ECR_REPO}" --region "${REGION}" \
        --image-tag-mutability IMMUTABLE \
        --image-scanning-configuration scanOnPush=true >/dev/null

aws ecr get-login-password --region "${REGION}" \
    | docker login --username AWS --password-stdin "${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

echo "Building and pushing ${ECR_URI}..."
docker buildx build --platform linux/arm64 -t "${ECR_URI}" --push .

# ── Config for the Python scripts ────────────────────────────────────────────

cat > envvars.config <<EOF
AGENTCORE_REGION=${REGION}
AGENTCORE_BUCKET=${BUCKET_NAME}
AGENTCORE_AGENT_NAME=${AGENT_NAME}
AGENTCORE_STACK_NAME=${STACK_NAME}
AGENTCORE_ECR_REPO=${ECR_REPO}
AGENTCORE_ECR_URI=${ECR_URI}
AGENTCORE_S3FILES_FS_ID=${S3FILES_FS_ID}
AGENTCORE_S3FILES_AP_ARN=${S3FILES_AP_ARN}
EOF

echo ""
echo "Saved envvars.config. Next: python deploy.py"
