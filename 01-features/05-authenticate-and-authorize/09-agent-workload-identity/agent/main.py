"""Sample agent: reads one S3 object. The AgentCore SDK attaches the agent's identity to the boto3 credentials."""

# The import order is the point: import bedrock_agentcore BEFORE boto3, so the SDK installs its credential provider
# before any boto3 client exists. The isort markers stop formatters from reordering it.
# isort: off
from bedrock_agentcore import BedrockAgentCoreApp
import os
import boto3
from botocore.exceptions import ClientError
# isort: on

app = BedrockAgentCoreApp()
s3 = boto3.client("s3")  # a plain client: carries the agent's identity from the first request of each session
BUCKET, KEY = os.environ["SAMPLE_BUCKET"], os.environ["SAMPLE_KEY"]


@app.entrypoint
def handler(payload, context):
    try:
        body = s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read().decode()
        return {"object": f"s3://{BUCKET}/{KEY}", "access": "allowed", "content": body}
    except ClientError as err:
        return {"object": f"s3://{BUCKET}/{KEY}", "access": "denied", "error": err.response["Error"]["Code"]}


if __name__ == "__main__":
    app.run()
