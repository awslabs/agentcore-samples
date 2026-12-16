import os

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload, context):
    orders = boto3.resource("dynamodb").Table(os.environ["ORDERS_TABLE"])
    key = {"pk": "DEMO-001"}
    if payload.get("action") == "ship":
        orders.put_item(Item={**key, "status": "shipped"})
        return {"order": key["pk"], "status": "shipped"}
    if payload.get("action") == "lookup":
        item = orders.get_item(Key=key, ConsistentRead=True).get("Item", {})
        return {"order": key["pk"], "status": item.get("status", "unknown")}
    return {"error": "Use ship or lookup"}


if __name__ == "__main__":
    app.run()
