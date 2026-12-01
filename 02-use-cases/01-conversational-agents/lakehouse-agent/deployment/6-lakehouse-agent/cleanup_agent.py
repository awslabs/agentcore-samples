"""
Cleanup Lakehouse Agent Runtime

Deletes only what deploy_lakehouse_agent.py recorded in deployment_receipt.json, after
checking that each resource is still the one it created:
- AgentCore Agent Runtime
- S3 bucket that holds the code package (and the package)
- SSM parameters agent-runtime-arn / agent-runtime-id / agent-name (if unchanged)
- IAM execution role (AgentCoreRuntimeRole-lakehouse-agent, by RoleId)

Without a receipt nothing is deleted. Deployments made with the retired Starter
Toolkit are not covered: see "Existing deployments" in deployment/README.md.

Usage:
    python cleanup_agent.py [--keep-ssm]
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from utils import agentcore_runtime as runtime_utils
from utils.aws_session_utils import get_aws_session

# The only names this step creates; cleanup refuses a receipt that records anything else.
ROLE_NAME = "AgentCoreRuntimeRole-lakehouse-agent"
SSM_NAMES = {
    "/app/lakehouse-agent/agent-runtime-arn",
    "/app/lakehouse-agent/agent-runtime-id",
    "/app/lakehouse-agent/agent-name",
}


def main():
    parser = argparse.ArgumentParser(description="Cleanup Lakehouse Agent Runtime")
    parser.add_argument("--keep-ssm", action="store_true", help="Keep SSM parameters")
    args = parser.parse_args()

    receipt = runtime_utils.Receipt(Path(__file__).resolve().parent)
    runtime_utils.cleanup_deployment(
        lambda: get_aws_session()[0], receipt, role_name=ROLE_NAME, ssm_names=SSM_NAMES, keep_ssm=args.keep_ssm
    )


if __name__ == "__main__":
    main()
