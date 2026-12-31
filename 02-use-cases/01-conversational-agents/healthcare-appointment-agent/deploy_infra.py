"""Package the tool Lambdas and deploy (create or update) the healthcare-voice CloudFormation stack.

Usage:
    uv run deploy_infra.py

Creates the artifact bucket healthcare-voice-artifacts-<account> if needed, uploads one zip per
Lambda directory (content-addressed key, so code changes roll the functions), deploys
cloudformation/healthcare-cfn.yaml and writes the stack outputs to .env.
HealthLake datastore creation takes ~20-30 minutes on first deploy.
"""

import hashlib
import io
import zipfile

from botocore.exceptions import ClientError, WaiterError

from common import SAMPLE_DIR, STACK_NAME, account_id, region, session, update_env

LAMBDAS = {"FhirToolsKey": "fhir_tools", "CalendarToolsKey": "calendar_tools", "PreTokenKey": "pre_token"}


def ensure_bucket(s3, name: str) -> None:
    try:
        s3.head_bucket(Bucket=name)
        return
    except ClientError as err:
        if err.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
            raise
    kwargs = {} if region() == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region()}}
    s3.create_bucket(Bucket=name, **kwargs)
    s3.put_public_access_block(
        Bucket=name,
        PublicAccessBlockConfiguration={
            k: True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
        },
    )
    s3.put_bucket_encryption(
        Bucket=name,
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
        },
    )
    print(f"Created artifact bucket {name}")


def zip_dir(name: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted((SAMPLE_DIR / "lambda" / name).glob("*.py")):
            info = zipfile.ZipInfo(path.name, date_time=(2020, 1, 1, 0, 0, 0))  # reproducible zip
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    return buf.getvalue()


def main() -> None:
    sess = session()
    s3, cfn = sess.client("s3"), sess.client("cloudformation")
    bucket = f"healthcare-voice-artifacts-{account_id()}"
    ensure_bucket(s3, bucket)

    params = [{"ParameterKey": "ArtifactBucket", "ParameterValue": bucket}]
    for param, name in LAMBDAS.items():
        data = zip_dir(name)
        key = f"lambda/{name}-{hashlib.sha256(data).hexdigest()[:12]}.zip"
        s3.put_object(Bucket=bucket, Key=key, Body=data)
        params.append({"ParameterKey": param, "ParameterValue": key})
        print(f"Uploaded s3://{bucket}/{key}")

    template = (SAMPLE_DIR / "cloudformation" / "healthcare-cfn.yaml").read_text()
    args = {
        "StackName": STACK_NAME,
        "TemplateBody": template,
        "Parameters": params,
        "Capabilities": ["CAPABILITY_NAMED_IAM"],
    }
    try:
        cfn.describe_stacks(StackName=STACK_NAME)
        exists = True
    except ClientError:
        exists = False
    try:
        if exists:
            cfn.update_stack(**args)
            waiter, verb = cfn.get_waiter("stack_update_complete"), "Updating"
        else:
            cfn.create_stack(**args)
            waiter, verb = cfn.get_waiter("stack_create_complete"), "Creating"
        print(f"{verb} stack {STACK_NAME} (HealthLake creation can take ~30 min)...")
        waiter.wait(StackName=STACK_NAME, WaiterConfig={"Delay": 15, "MaxAttempts": 160})
    except ClientError as err:
        if "No updates are to be performed" not in str(err):
            raise
        print("Stack is up to date")
    except WaiterError as err:
        raise SystemExit(f"Stack deployment failed: {err}") from err

    out = {o["OutputKey"]: o["OutputValue"] for o in cfn.describe_stacks(StackName=STACK_NAME)["Stacks"][0]["Outputs"]}
    update_env(
        aws_region=region(),
        artifact_bucket=bucket,
        healthlake_endpoint=out["HealthLakeEndpoint"],
        calendar_table=out["CalendarTableName"],
        cognito_user_pool_id=out["UserPoolId"],
        cognito_client_id=out["WebClientId"],
        cognito_domain=out["CognitoDomain"],
        cognito_discovery_url=out["DiscoveryUrl"],
        fhir_tools_lambda_arn=out["FhirToolsLambdaArn"],
        calendar_tools_lambda_arn=out["CalendarToolsLambdaArn"],
        gateway_role_arn=out["GatewayRoleArn"],
        runtime_role_arn=out["RuntimeRoleArn"],
    )
    print("Stack outputs written to .env")


if __name__ == "__main__":
    main()
