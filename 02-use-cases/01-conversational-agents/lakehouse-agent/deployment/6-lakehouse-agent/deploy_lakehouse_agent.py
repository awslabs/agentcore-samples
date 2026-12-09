"""
Deploy Lakehouse Agent to AgentCore Runtime

This script deploys the health lakehouse data agent to Amazon Bedrock AgentCore Runtime
with boto3 and direct code deployment (no Docker, ECR or CodeBuild).

What it creates (all recorded in deployment_receipt.json for cleanup_agent.py):
- IAM execution role AgentCoreRuntimeRole-lakehouse-agent (refuses to reuse an existing role)
- A private S3 bucket holding the code zip
- The AgentCore Runtime lakehouse_agent (HTTP protocol, Cognito JWT authorizer when configured)
- SSM parameters /app/lakehouse-agent/agent-runtime-arn, ...-id and ...-name

Prerequisites:
- AWS credentials configured
- uv installed (downloads arm64 wheels): https://docs.astral.sh/uv/
- Gateway configured (run create_gateway.py)
- Configuration in SSM Parameter Store (see README.md)

Usage:
    python deploy_lakehouse_agent.py [--yes]
"""

import argparse
import sys
import uuid
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from utils import agentcore_runtime as runtime_utils

RUNTIME_NAME = "lakehouse_agent"  # Must use underscores, not hyphens
ROLE_NAME = "AgentCoreRuntimeRole-lakehouse-agent"
POLICY_NAME = "AgentCoreRuntimePermissions"
ENTRY_POINT = "lakehouse_agent.py"
SOURCE_FILES = [ENTRY_POINT]
SSM_PREFIX = "/app/lakehouse-agent"


class SSMConfig:
    """Load configuration from SSM Parameter Store."""

    def __init__(self, session):
        """Initialize and load configuration from SSM."""
        self.region = session.region_name
        if not self.region:
            sys.exit("No AWS Region configured. Set AWS_REGION or a profile region first.")

        self.ssm = session.client("ssm", region_name=self.region)
        identity = session.client("sts", region_name=self.region).get_caller_identity()
        self.account_id = identity["Account"]
        self.partition = identity["Arn"].split(":")[1]  # aws, aws-cn or aws-us-gov

        print("✅ Using AWS configuration")
        print(f"   Region: {self.region}")

        # Load configuration from SSM
        print("\n🔍 Loading configuration from SSM Parameter Store...")
        self.gateway_arn = self._get_parameter(f"{SSM_PREFIX}/gateway-arn", required=False)
        self.cognito_user_pool_id = self._get_parameter(f"{SSM_PREFIX}/cognito-user-pool-id", required=False)
        self.cognito_app_client_id = self._get_parameter(f"{SSM_PREFIX}/cognito-app-client-id", required=False)

        if self.gateway_arn:
            print("   ✅ Gateway ARN found")
        else:
            print("   ⚠️  Gateway ARN not configured - the agent role gets no Gateway permissions")

        if bool(self.cognito_user_pool_id) != bool(self.cognito_app_client_id):
            sys.exit(
                f"❌ Only one of {SSM_PREFIX}/cognito-user-pool-id and {SSM_PREFIX}/cognito-app-client-id "
                "is set. Set both for JWT authentication, or neither for IAM authentication."
            )
        if self.cognito_user_pool_id and self.cognito_app_client_id:
            print("   ✅ Cognito configured")
        else:
            print("   ⚠️  Cognito not configured - will use IAM authentication")

    def _get_parameter(self, parameter_name: str, required: bool = True) -> str:
        """Get parameter value from SSM Parameter Store."""
        try:
            response = self.ssm.get_parameter(Name=parameter_name)
            return response["Parameter"]["Value"]
        except self.ssm.exceptions.ParameterNotFound:
            if required:
                print(f"❌ SSM parameter {parameter_name} not found")
                print("   Please run the setup scripts first")
                sys.exit(1)
            return None
        except ClientError as e:
            # Only a missing parameter means "not configured". A denied or failed read must not
            # silently change the deployment (a wider IAM grant, another auth mode), so stop.
            print(f"❌ Error retrieving parameter {parameter_name}: {e}")
            raise


def runtime_role_policies(config: SSMConfig, state: dict):
    """Return (trust_policy, permissions_policy) for the runtime execution role."""
    region, account, partition = config.region, config.account_id, config.partition
    # Only AgentCore Runtime, and only on behalf of resources of this account and Region
    # (the condition shape documented for AgentCore Runtime execution roles).
    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": f"arn:{partition}:bedrock-agentcore:{region}:{account}:*"},
                },
            }
        ],
    }

    # Statements marked "unchanged" are the same grants this sample has always given
    # the agent; they are not widened here. The ECR statement was removed (no container
    # image any more) and logs:* / xray:* on "*" were narrowed.
    permissions_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {  # unchanged
                "Effect": "Allow",
                "Action": [
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                ],
                "Resource": "*",
            },
            {  # unchanged
                "Effect": "Allow",
                "Action": [
                    "aws-marketplace:ViewSubscriptions",
                    "aws-marketplace:Subscribe",
                    "aws-marketplace:Unsubscribe",
                ],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": ["logs:CreateLogGroup", "logs:DescribeLogStreams"],
                "Resource": f"arn:{partition}:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*",
            },
            {
                "Effect": "Allow",
                "Action": ["logs:DescribeLogGroups"],
                "Resource": f"arn:{partition}:logs:{region}:{account}:log-group:*",
            },
            {
                "Effect": "Allow",
                "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                "Resource": f"arn:{partition}:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*",
            },
            {  # X-Ray actions do not support resource-level permissions
                "Effect": "Allow",
                "Action": [
                    "xray:PutTraceSegments",
                    "xray:PutTelemetryRecords",
                    "xray:GetSamplingRules",
                    "xray:GetSamplingTargets",
                ],
                "Resource": "*",
            },
            {  # unchanged
                "Effect": "Allow",
                "Action": ["ssm:GetParameter", "ssm:GetParameters"],
                "Resource": f"arn:{partition}:ssm:{region}:{account}:parameter{SSM_PREFIX}/*",
            },
            {  # new: read exactly this deployment's code package
                "Sid": "ReadDeploymentZip",
                "Effect": "Allow",
                "Action": ["s3:GetObject"],
                "Resource": f"arn:{partition}:s3:::{state['bucket']}/{state['key']}",
            },
        ],
    }
    # Gateway access only for the Gateway this sample created, and none when its ARN is not in SSM.
    if config.gateway_arn:
        permissions_policy["Statement"].append(
            {
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:InvokeGateway",
                    "bedrock-agentcore:GetGateway",
                ],
                "Resource": config.gateway_arn,
            }
        )
    return trust_policy, permissions_policy


def deploy_to_runtime(session, config: SSMConfig, receipt: runtime_utils.Receipt, zip_path):
    """Create the role, upload the code, create the runtime and record everything."""
    state = receipt.state
    iam = session.client("iam", region_name=config.region)
    s3 = session.client("s3", region_name=config.region)
    control = session.client("bedrock-agentcore-control", region_name=config.region)

    print("\n" + "=" * 70)
    print("Step 1: Creating IAM Role")
    print("=" * 70)
    trust_policy, permissions_policy = runtime_role_policies(config, state)
    runtime_utils.create_execution_role(
        iam,
        receipt,
        role_name=ROLE_NAME,
        description="AgentCore Runtime execution role for lakehouse data agent",
        trust_policy=trust_policy,
        policy_name=POLICY_NAME,
        policy=permissions_policy,
    )

    print("\n" + "=" * 70)
    print("Step 2: Uploading the agent package")
    print("=" * 70)
    runtime_utils.create_code_bucket(s3, receipt)
    runtime_utils.upload_package(s3, receipt, zip_path)

    print("\n" + "=" * 70)
    print("Step 3: Deploying to AgentCore Runtime")
    print("=" * 70)
    environment = {"AWS_REGION": config.region}
    if config.gateway_arn:
        environment["GATEWAY_ARN"] = config.gateway_arn
    print(f"📋 Environment variables: {', '.join(environment)}")

    optional = {}
    # Add JWT authentication configuration if Cognito is configured
    if config.cognito_user_pool_id and config.cognito_app_client_id:
        issuer = f"https://cognito-idp.{config.region}.amazonaws.com/{config.cognito_user_pool_id}"
        optional["authorizerConfiguration"] = {
            "customJWTAuthorizer": {
                "allowedClients": [config.cognito_app_client_id],
                "discoveryUrl": f"{issuer}/.well-known/openid-configuration",
            }
        }
        # Add Authorization header to allowlist for OAuth token propagation
        optional["requestHeaderConfiguration"] = {"requestHeaderAllowlist": ["Authorization"]}
        print("🔐 JWT authorizer: Cognito user pool, one allowed client (app client)")
    else:
        print("⚠️  Cognito not configured - runtime will use IAM authentication")

    print("⏳ Creating the runtime; this can take several minutes...")
    # Not specifying a protocol uses the default HTTP protocol, which is what JWT auth needs here.
    runtime_arn, runtime_id = runtime_utils.create_runtime(
        control,
        receipt,
        description="Lakehouse data agent (Strands) calling Gateway tools",
        entry_point=ENTRY_POINT,
        environment=environment,
        **optional,
    )

    print("\n✅ Lakehouse Agent deployed successfully!")
    print(f"   Runtime ARN: {runtime_arn}")
    print(f"   Runtime ID: {runtime_id}")

    print("\n" + "=" * 70)
    print("Step 4: Storing Agent Configuration")
    print("=" * 70)
    runtime_utils.store_parameters(
        config.ssm,
        receipt,
        {
            f"{SSM_PREFIX}/agent-runtime-arn": (runtime_arn, "Lakehouse Agent runtime ARN on AgentCore"),
            f"{SSM_PREFIX}/agent-runtime-id": (runtime_id, "Lakehouse Agent runtime ID on AgentCore"),
            f"{SSM_PREFIX}/agent-name": (RUNTIME_NAME, "Lakehouse Agent name"),
        },
    )


def main():
    """Main deployment function."""
    parser = argparse.ArgumentParser(description="Deploy the Lakehouse Agent to AgentCore Runtime")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    args = parser.parse_args()

    print("=" * 70)
    print("Lakehouse Data Agent Deployment to AgentCore Runtime")
    print("=" * 70)

    session = boto3.Session()
    config = SSMConfig(session)

    if not config.gateway_arn:
        print("\n⚠️  Warning: gateway-arn not set in SSM Parameter Store")
        print("   The agent will not be able to access Gateway tools")

    receipt = runtime_utils.Receipt(HERE)
    with receipt.exclusive():
        control = session.client("bedrock-agentcore-control", region_name=config.region)
        runtime_utils.refuse_existing_runtime(
            control, config.ssm, runtime_name=RUNTIME_NAME, runtime_id_parameter=f"{SSM_PREFIX}/agent-runtime-id"
        )

        print(f"\nThis will create: IAM role {ROLE_NAME}, a private S3 bucket, runtime {RUNTIME_NAME},")
        print("and three SSM parameters. Nothing existing is modified or replaced.")
        if not args.yes and input("Proceed? (yes/no): ").strip().lower() not in ("yes", "y"):
            print("Deployment cancelled")
            sys.exit(0)

        # Build first: a missing uv or an unresolvable dependency fails before anything is created.
        print("\n📦 Building the arm64 deployment package...")
        with runtime_utils.build_package(
            source_dir=HERE, source_files=SOURCE_FILES, requirements_file=HERE / "requirements.txt"
        ) as zip_path:
            suffix = uuid.uuid4().hex
            receipt.reserve(
                {
                    "deployment_id": suffix,
                    "account_id": config.account_id,
                    "region": config.region,
                    "runtime_name": RUNTIME_NAME,
                    "role_policy": POLICY_NAME,
                    "bucket": f"lakehouse-agent-code-{config.region}-{suffix[:12]}",
                    "key": f"{RUNTIME_NAME}/code.zip",
                }
            )
            try:
                deploy_to_runtime(session, config, receipt, zip_path)
            except BaseException as e:
                receipt.discard_if_empty()  # nothing was created: no receipt to reconcile
                if receipt.path.exists():
                    print(f"\n❌ Deployment failed: {e}")
                    print("   The receipt was kept. Run: python cleanup_agent.py")
                    sys.exit(1)
                raise

    print("\n" + "=" * 70)
    print("Deployment Complete!")
    print("=" * 70)
    print("\n✅ Agent configuration stored in SSM Parameter Store:")
    print(f"   {SSM_PREFIX}/agent-runtime-arn")
    print(f"   {SSM_PREFIX}/agent-runtime-id")
    print(f"   {SSM_PREFIX}/agent-name")
    if config.cognito_user_pool_id and config.cognito_app_client_id:
        print("\n✅ JWT Authentication Configured (Cognito); Authorization header allowlisted for token propagation")
    else:
        print("\n⚠️  JWT Authentication Not Configured: runtime deployed with IAM authentication")
        print("   To enable JWT auth, set the Cognito user pool and app client IDs in SSM, clean up and redeploy")

    print("\n📋 Next Step: test the agent end to end from the Streamlit UI (or notebook 07-streamlit-ui.ipynb):")
    print("   cd ../../streamlit-ui && streamlit run streamlit_app.py")


if __name__ == "__main__":
    main()
