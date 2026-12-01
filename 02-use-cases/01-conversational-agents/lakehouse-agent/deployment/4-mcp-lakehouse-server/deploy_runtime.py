"""
Deploy MCP Athena Server to AgentCore Runtime

This script deploys the MCP server to Amazon Bedrock AgentCore Runtime with boto3
and direct code deployment (no Docker, ECR or CodeBuild). The server provides
secure Athena query tools with Lake Formation RLS.

What it creates (all recorded in deployment_receipt.json for cleanup_runtime.py):
- IAM execution role AgentCoreRuntimeRole-lakehouse-mcp (refuses to reuse an existing role)
- A private S3 bucket holding the code zip
- The AgentCore Runtime lakehouse_mcp_server (MCP protocol, Cognito JWT authorizer)
- SSM parameters /app/lakehouse-agent/mcp-server-runtime-arn and ...-id

Prerequisites:
- AWS credentials configured
- uv installed (downloads arm64 wheels): https://docs.astral.sh/uv/
- Lake Formation RLS configured (Step 3) and configuration in SSM Parameter Store

Usage:
    python deploy_runtime.py [--yes]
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

RUNTIME_NAME = "lakehouse_mcp_server"  # Must use underscores, not hyphens
ROLE_NAME = "AgentCoreRuntimeRole-lakehouse-mcp"
POLICY_NAME = "AgentCoreRuntimePermissions"
ENTRY_POINT = "server.py"
SOURCE_FILES = [ENTRY_POINT, "athena_tools_secure.py"]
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

        # Load configuration from SSM
        self.s3_bucket_name = self._get_parameter(f"{SSM_PREFIX}/s3-bucket-name")
        self.database_name = self._get_parameter(f"{SSM_PREFIX}/database-name")
        self.catalog_name = self._get_parameter(f"{SSM_PREFIX}/catalog-name", required=False)
        self.cognito_user_pool_arn = self._get_parameter(f"{SSM_PREFIX}/cognito-user-pool-arn")
        self.cognito_m2m_client_id = self._get_parameter(f"{SSM_PREFIX}/cognito-m2m-client-id")

        # Constants
        self.log_level = "DEBUG"

        print("✅ Configuration loaded from SSM Parameter Store")
        print(f"   Region: {self.region}")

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

    def is_valid(self) -> bool:
        """Check if all required configuration is present."""
        return all([self.s3_bucket_name, self.database_name, self.region, self.account_id])

    def print_status(self):
        """Print configuration status."""
        print("\n📋 Configuration Status:")
        print(f"   Region: {self.region}")
        print(f"   S3 Bucket: {self.s3_bucket_name}")
        print(f"   Database: {self.database_name}")
        print(f"   Catalog: {self.catalog_name or 'default'}")
        print(f"   Log Level: {self.log_level}")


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
    # the MCP server; they are not widened here. Statements that need Resource "*"
    # say why. The ECR statement was removed (no container image any more) and the
    # logging statements were narrowed from logs:* on "*".
    permissions_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {  # unchanged
                "Effect": "Allow",
                "Action": [
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults",
                    "athena:StopQueryExecution",
                    "athena:GetWorkGroup",
                ],
                "Resource": "*",
            },
            {  # unchanged
                "Effect": "Allow",
                "Action": [
                    "glue:GetDatabase",
                    "glue:GetTable",
                    "glue:GetTables",
                    "glue:GetPartition",
                    "glue:GetPartitions",
                ],
                "Resource": "*",
            },
            {  # unchanged: results bucket only
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:ListBucket",
                    "s3:PutObject",
                    "s3:GetBucketLocation",
                ],
                "Resource": [
                    f"arn:{partition}:s3:::{config.s3_bucket_name}/*",
                    f"arn:{partition}:s3:::{config.s3_bucket_name}",
                ],
            },
            {  # unchanged; lakeformation:GetDataAccess does not support resource-level permissions
                "Effect": "Allow",
                "Action": ["lakeformation:GetDataAccess"],
                "Resource": "*",
            },
            {  # unchanged
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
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
            {  # unchanged; X-Ray write actions do not support resource-level permissions
                "Effect": "Allow",
                "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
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
        description="AgentCore Runtime execution role for lakehouse data MCP server",
        trust_policy=trust_policy,
        policy_name=POLICY_NAME,
        policy=permissions_policy,
    )

    print("\n" + "=" * 70)
    print("Step 2: Uploading the server package")
    print("=" * 70)
    runtime_utils.create_code_bucket(s3, receipt)
    runtime_utils.upload_package(s3, receipt, zip_path)

    print("\n" + "=" * 70)
    print("Step 3: Deploying to AgentCore Runtime")
    print("=" * 70)
    # Inbound auth: only tokens issued by this Cognito user pool to the M2M client are accepted.
    user_pool_id = config.cognito_user_pool_arn.split("/")[-1]
    issuer = f"https://cognito-idp.{config.region}.amazonaws.com/{user_pool_id}"
    print("🔐 JWT authorizer: Cognito user pool, one allowed client (M2M)")

    # Note: most settings are read from SSM Parameter Store by the MCP server itself.
    environment = {
        "AWS_REGION": config.region,
        "S3_BUCKET_NAME": config.s3_bucket_name,
        "ATHENA_DATABASE_NAME": config.database_name,
        "LOG_LEVEL": config.log_level,
    }
    if config.catalog_name:
        environment["CATALOG_NAME"] = config.catalog_name
    print(f"📋 Environment variables: {', '.join(environment)}")

    print("⏳ Creating the runtime; this can take several minutes...")
    runtime_arn, runtime_id = runtime_utils.create_runtime(
        control,
        receipt,
        description="Lakehouse MCP server (Athena with Lake Formation row-level security)",
        entry_point=ENTRY_POINT,
        protocol="MCP",
        environment=environment,
        authorizerConfiguration={
            "customJWTAuthorizer": {
                "allowedClients": [config.cognito_m2m_client_id],
                "discoveryUrl": f"{issuer}/.well-known/openid-configuration",
            }
        },
    )

    print("\n✅ MCP Server deployed successfully!")
    print(f"   Runtime ARN: {runtime_arn}")
    print(f"   Runtime ID: {runtime_id}")

    print("\n" + "=" * 70)
    print("Step 4: Storing Runtime Configuration")
    print("=" * 70)
    runtime_utils.store_parameters(
        config.ssm,
        receipt,
        {
            f"{SSM_PREFIX}/mcp-server-runtime-arn": (runtime_arn, "MCP Athena Server runtime ARN on AgentCore"),
            f"{SSM_PREFIX}/mcp-server-runtime-id": (runtime_id, "MCP Athena Server runtime ID on AgentCore"),
        },
    )


def main():
    """Main deployment function."""
    parser = argparse.ArgumentParser(description="Deploy the MCP Athena server to AgentCore Runtime")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    args = parser.parse_args()

    print("=" * 70)
    print("MCP Athena Server Deployment to AgentCore Runtime")
    print("=" * 70)

    session = boto3.Session()
    print("\n🔍 Loading configuration from SSM Parameter Store...")
    config = SSMConfig(session)

    if not config.is_valid():
        print("\n❌ Configuration is invalid!")
        config.print_status()
        print("\n📝 Please run the setup scripts first.")
        sys.exit(1)
    config.print_status()

    receipt = runtime_utils.Receipt(HERE)
    with receipt.exclusive():
        control = session.client("bedrock-agentcore-control", region_name=config.region)
        runtime_utils.refuse_existing_runtime(
            control, config.ssm, runtime_name=RUNTIME_NAME, runtime_id_parameter=f"{SSM_PREFIX}/mcp-server-runtime-id"
        )

        print(f"\nThis will create: IAM role {ROLE_NAME}, a private S3 bucket, runtime {RUNTIME_NAME},")
        print("and two SSM parameters. Nothing existing is modified or replaced.")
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
                    "bucket": f"lakehouse-mcp-code-{config.region}-{suffix[:12]}",
                    "key": f"{RUNTIME_NAME}/code.zip",
                }
            )
            try:
                deploy_to_runtime(session, config, receipt, zip_path)
            except BaseException as e:
                receipt.discard_if_empty()  # nothing was created: no receipt to reconcile
                if receipt.path.exists():
                    print(f"\n❌ Deployment failed: {e}")
                    print("   The receipt was kept. Run: python cleanup_runtime.py")
                    sys.exit(1)
                raise

    print("\n" + "=" * 70)
    print("Deployment Complete!")
    print("=" * 70)
    print("\n✅ Runtime configuration stored in SSM Parameter Store:")
    print(f"   {SSM_PREFIX}/mcp-server-runtime-arn")
    print(f"   {SSM_PREFIX}/mcp-server-runtime-id")
    print("\n📋 Next Steps:")
    print("   1. Deploy the Gateway Interceptors (Step 5) and the Gateway (Step 6)")
    print("   2. Deploy the Lakehouse Agent (Step 7)")
    print("   3. Test the system end-to-end")


if __name__ == "__main__":
    main()
