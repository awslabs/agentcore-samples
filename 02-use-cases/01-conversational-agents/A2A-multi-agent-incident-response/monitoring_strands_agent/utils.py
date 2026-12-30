from strands.tools.mcp.mcp_client import MCPClient
import boto3
import logging
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

ssm = boto3.client("ssm")
agentcore_client = boto3.client("bedrock-agentcore")

GATEWAY_PROVIDER_NAME = os.getenv("GATEWAY_PROVIDER_NAME")


def get_gateway_url() -> str:
    """Get gateway URL from SSM (cached)."""

    response = ssm.get_parameter(Name="/monitoragent/agentcore/gateway/gateway_url", WithDecryption=True)
    logger.info("Gateway URL loaded from SSM")
    return response["Parameter"]["Value"]


def create_gateway_client(workload_token: str) -> MCPClient:
    """Create MCP gateway client with OAuth2 authentication."""
    # Get OAuth2 access token for gateway
    response = agentcore_client.get_resource_oauth2_token(
        workloadIdentityToken=workload_token,
        resourceCredentialProviderName=GATEWAY_PROVIDER_NAME,
        scopes=[],
        oauth2Flow="M2M",
        forceAuthentication=False,
    )

    gateway_access_token = response["accessToken"]
    gateway_url = get_gateway_url()

    logger.info("Gateway access token obtained")
    # MCPClient builds the streamable HTTP transport itself, for either mcp 1.x or 2.x
    return MCPClient(
        url=gateway_url,
        headers={"Authorization": f"Bearer {gateway_access_token}"},
    )
