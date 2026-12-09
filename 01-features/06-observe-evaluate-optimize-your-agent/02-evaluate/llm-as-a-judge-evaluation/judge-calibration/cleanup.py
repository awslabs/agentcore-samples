"""Delete the AWS resources created by this sample.

Removes every dataset created by 02_generate_dataset.py, the custom evaluators created by
06_run_batch_evaluation.py, the AgentCore Runtime, its IAM role and inline policy, and the uploaded deployment package. The S3
bucket and the CloudWatch log groups are kept because other samples may share them.

Usage:
    python cleanup.py [--keep-agent] [--keep-evaluators] [--keep-dataset] [--region REGION]
"""

import argparse
import time

import boto3
from botocore.exceptions import ClientError
from common import AGENT_CONFIG_FILE, DATASETS_FILE, EVALUATOR_IDS_FILE, read_json


def ignore_missing(action, description: str) -> None:
    try:
        action()
        print(f"  Deleted {description}")
    except ClientError as error:
        if error.response["Error"]["Code"] not in ("ResourceNotFoundException", "NoSuchEntity", "NoSuchKey"):
            raise
        print(f"  Already gone: {description}")


def delete_evaluators(control) -> None:
    if not EVALUATOR_IDS_FILE.exists():
        print("  No evaluator_ids.json, skipping evaluators")
        return
    for label, entry in read_json(EVALUATOR_IDS_FILE).items():
        evaluator_id = entry["evaluator_id"]
        ignore_missing(
            lambda eid=evaluator_id: control.delete_evaluator(evaluatorId=eid), f"evaluator {label} ({evaluator_id})"
        )
    EVALUATOR_IDS_FILE.unlink()


def delete_datasets(control) -> None:
    if not DATASETS_FILE.exists():
        print("  No datasets.json, skipping datasets")
        return
    for dataset_id in read_json(DATASETS_FILE):
        ignore_missing(lambda did=dataset_id: control.delete_dataset(datasetId=did), f"dataset {dataset_id}")
    DATASETS_FILE.unlink()


def delete_agent(config: dict) -> None:
    control = boto3.client("bedrock-agentcore-control", region_name=config["region"])
    iam = boto3.client("iam")
    s3 = boto3.client("s3", region_name=config["region"])

    ignore_missing(
        lambda: control.delete_agent_runtime(agentRuntimeId=config["agent_id"]), f"runtime {config['agent_id']}"
    )
    for _ in range(40):
        try:
            control.get_agent_runtime(agentRuntimeId=config["agent_id"])
        except ClientError:
            break
        time.sleep(5)

    ignore_missing(
        lambda: iam.delete_role_policy(RoleName=config["role_name"], PolicyName=config["policy_name"]),
        f"inline policy {config['policy_name']}",
    )
    ignore_missing(lambda: iam.delete_role(RoleName=config["role_name"]), f"role {config['role_name']}")
    ignore_missing(
        lambda: s3.delete_object(Bucket=config["s3_bucket"], Key=config["s3_key"]),
        f"s3://{config['s3_bucket']}/{config['s3_key']}",
    )
    AGENT_CONFIG_FILE.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep-agent", action="store_true", help="Keep the runtime, role, and package")
    parser.add_argument("--keep-evaluators", action="store_true", help="Keep the custom evaluators")
    parser.add_argument("--keep-dataset", action="store_true", help="Keep the generated datasets and their versions")
    parser.add_argument("--region", help="Region of the remaining resources when agent_config.json is gone")
    args = parser.parse_args()

    config = read_json(AGENT_CONFIG_FILE) if AGENT_CONFIG_FILE.exists() else None
    region = config["region"] if config else args.region
    if not region:
        raise SystemExit("agent_config.json not found. Pass --region to delete the remaining datasets and evaluators.")

    control = boto3.client("bedrock-agentcore-control", region_name=region)
    if not args.keep_dataset:
        delete_datasets(control)
    if not args.keep_evaluators:
        delete_evaluators(control)
    if not args.keep_agent and config:
        delete_agent(config)

if __name__ == "__main__":
    main()
