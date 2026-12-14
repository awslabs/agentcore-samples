"""
Create and delete the AgentCore resources for the PayPal usage guide.

create makes these four resources, in this order, and then prints the three .env lines that the
starter template needs:
  1. Credential provider   holds your PayPal sandbox app's client ID and secret.
  2. Service role          lets AgentCore read the PayPal credentials for the payment manager.
  3. Payment manager       AWS_IAM authorizer, with the service role.
  4. PayPal connector      on the payment manager, with the credential provider.

create saves the Region and the resources' names and IDs in paypal_state.json, next to this
script. The file holds no secret. delete reads it, deletes the resources in reverse order, and
then deletes the file.

The PayPal client ID comes from PAYPAL_CLIENT_ID, or a prompt. The secret comes from
PAYPAL_CLIENT_SECRET, or a hidden prompt, so it stays out of your shell history.

README.md also shows these steps as AWS CLI commands, with the same names and policies.

Usage:
    python paypal_resources.py create --region us-west-2
    python paypal_resources.py delete
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError

PROVIDER_NAME = "AnyCompanyPayPalSandbox"
ROLE_NAME = "AnyCompanyPaymentsServiceRole"
POLICY_NAME = "AgentCorePaymentsPayPal"
MANAGER_NAME = "AnyCompanyPayPalManager"
CONNECTOR_NAME = "AnyCompanyPayPalConnector"
AGENTCORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"

STATE_FILE = Path(__file__).with_name("paypal_state.json")
POLL_SECONDS = 5
TIMEOUT_SECONDS = 600


class StepFailed(Exception):
    """A resource reached a failed status, or didn't reach the expected status in time."""


def trust_policy(account: str, region: str) -> dict:
    """Lets only AgentCore payment managers in this account and Region assume the role."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": AGENTCORE_PRINCIPAL},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:payment-manager/*"},
                },
            }
        ],
    }


def permissions_policy(account: str, region: str, provider_arn: str, secret_arn: str) -> dict:
    """What AgentCore needs to read the PayPal credentials for the payment manager."""
    prefix = f"arn:aws:bedrock-agentcore:{region}:{account}"
    directory = f"{prefix}:workload-identity-directory/default"
    identities = f"{directory}/workload-identity/*"
    vault = f"{prefix}:token-vault/default"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "WorkloadIdentityManagement",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:CreateWorkloadIdentity", "bedrock-agentcore:DeleteWorkloadIdentity"],
                "Resource": [directory, identities],
            },
            {
                "Sid": "WorkloadIdentityAccess",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetWorkloadAccessToken"],
                "Resource": [directory, identities],
            },
            {
                "Sid": "PaymentTokenBaseAccess",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
                "Resource": [vault, directory, identities],
            },
            {
                "Sid": "PaymentCredentialProviderProvisioning",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:CreatePaymentCredentialProvider",
                    "bedrock-agentcore:GetPaymentCredentialProvider",
                    "bedrock-agentcore:TagResource",
                ],
                "Resource": [vault, f"{vault}/paymentcredentialprovider/*"],
            },
            {
                "Sid": "PaymentTokenAccess",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
                "Resource": [provider_arn],
            },
            {
                "Sid": "SecretsManagerAccess",
                "Effect": "Allow",
                "Action": ["secretsmanager:GetSecretValue"],
                "Resource": [secret_arn],
                "Condition": {"StringEquals": {"aws:ResourceAccount": account}},
            },
        ],
    }


def error_message(e: BaseException) -> str:
    """A short message, without a traceback."""
    if isinstance(e, ClientError):
        error = e.response.get("Error", {})
        return f"{e.operation_name} failed: {error.get('Code', 'Unknown')}: {error.get('Message', '')}"
    if isinstance(e, KeyboardInterrupt):
        return "Interrupted."
    if isinstance(e, EOFError):
        return "No input. Set PAYPAL_CLIENT_ID, or run create in a terminal."
    if isinstance(e, (BotoCoreError, StepFailed)):
        return str(e)
    return f"Unexpected error: {type(e).__name__}: {e}"


def wait_for(get, label: str, until: str) -> dict:
    """Polls get() until the resource's status is READY, or until it's gone when until is DELETED."""
    start = time.monotonic()
    while time.monotonic() - start < TIMEOUT_SECONDS:
        try:
            item = get()
        except ClientError as e:
            if until == "DELETED" and e.response["Error"]["Code"] == "ResourceNotFoundException":
                print(f"  deleted after {time.monotonic() - start:.0f} s")
                return {}
            raise
        if item["status"] == until:
            print(f"  {until} after {time.monotonic() - start:.0f} s")
            return item
        # A resource from a failed create can show CREATE_FAILED until it's deleted.
        if item["status"] == "DELETE_FAILED" or (until == "READY" and item["status"].endswith("_FAILED")):
            raise StepFailed(f"The {label} is {item['status']}.")
        time.sleep(POLL_SECONDS)
    raise StepFailed(f"The {label} isn't {until} after {TIMEOUT_SECONDS // 60} minutes.")


def create_payment_manager(cp, role_arn: str) -> dict:
    """A new IAM role can take about 2 minutes to work, so this tries again for up to 3 minutes."""
    deadline = time.monotonic() + 180
    while True:
        try:
            return cp.create_payment_manager(name=MANAGER_NAME, authorizerType="AWS_IAM", roleArn=role_arn)
        except ClientError as e:
            code, message = e.response["Error"]["Code"], e.response["Error"].get("Message", "")
            about_role = code in ("ValidationException", "AccessDeniedException") and "role" in message.lower()
            if not about_role or time.monotonic() > deadline:
                raise
            print("  the new role doesn't work yet; trying again in 10 s")
            time.sleep(10)


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def create(args: argparse.Namespace) -> None:
    if STATE_FILE.exists():
        sys.exit(f"{STATE_FILE.name} exists, so resources from an earlier create may still exist. Run delete first.")
    session = boto3.Session(region_name=args.region)
    client_id = os.environ.get("PAYPAL_CLIENT_ID") or input("PayPal sandbox client ID: ").strip()
    client_secret = os.environ.get("PAYPAL_CLIENT_SECRET")
    if not client_secret:
        if not sys.stdin.isatty():  # getpass would wait on the terminal
            sys.exit("Set PAYPAL_CLIENT_SECRET, or run create in a terminal so that it can ask for the PayPal secret.")
        client_secret = getpass.getpass("PayPal sandbox secret (hidden): ")
    if not client_id or not client_secret:
        sys.exit("The PayPal client ID and secret can't be empty.")
    account = session.client("sts").get_caller_identity()["Account"]
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")
    state = {"region": args.region}

    try:
        # 1. Credential provider: AgentCore keeps the PayPal secret in AWS Secrets Manager.
        print(f"1. Credential provider {PROVIDER_NAME}")
        provider = cp.create_payment_credential_provider(
            name=PROVIDER_NAME,
            credentialProviderVendor="PayPal",
            providerConfigurationInput={
                "payPalConfiguration": {"clientId": client_id, "clientSecret": client_secret, "environment": "SANDBOX"}
            },
        )
        state["credentialProviderName"] = PROVIDER_NAME
        save_state(state)
        provider_arn = provider["credentialProviderArn"]
        secret_arn = provider["providerConfigurationOutput"]["payPalConfiguration"]["clientSecretArn"]["secretArn"]

        # 2. Service role: AgentCore assumes it to read the PayPal credentials.
        print(f"2. Service role {ROLE_NAME}")
        role_arn = iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy(account, args.region)),
            Description="Lets AgentCore payment managers read the PayPal credentials",
        )["Role"]["Arn"]
        state["roleName"] = ROLE_NAME
        save_state(state)
        iam.put_role_policy(
            RoleName=ROLE_NAME,
            PolicyName=POLICY_NAME,
            PolicyDocument=json.dumps(permissions_policy(account, args.region, provider_arn, secret_arn)),
        )

        # 3. Payment manager, with the AWS_IAM authorizer and the service role.
        print(f"3. Payment manager {MANAGER_NAME}")
        manager = create_payment_manager(cp, role_arn)
        manager_id = manager["paymentManagerId"]
        state["paymentManagerId"] = manager_id
        save_state(state)
        wait_for(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager", "READY")

        # 4. PayPal connector, on the payment manager, with the credential provider.
        print(f"4. PayPal connector {CONNECTOR_NAME}")
        connector_id = cp.create_payment_connector(
            paymentManagerId=manager_id,
            name=CONNECTOR_NAME,
            type="PayPal",
            credentialProviderConfigurations=[{"payPal": {"credentialProviderArn": provider_arn}}],
        )["paymentConnectorId"]
        state["paymentConnectorId"] = connector_id
        save_state(state)
        wait_for(
            lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
            "connector",
            "READY",
        )
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - whatever fails, say how to clean up
        message = error_message(e).replace(client_secret, "****")  # in case a message ever echoes the secret
        if len(state) > 1:
            message += "\nTo delete what was created, run: python paypal_resources.py delete"
        raise SystemExit(message) from None

    print(f"\nDone. Saved the resource IDs in {STATE_FILE.name}. Put these lines in the starter template's .env:\n")
    print(f"AGENTCORE_PAYMENT_MANAGER_ARN={manager['paymentManagerArn']}")
    print(f"PAYPAL_PAYMENT_CONNECTOR_ID={connector_id}")
    print(f"PAYPAL_CLIENT_ID={client_id}")


def ignore_missing(call, **kwargs) -> None:
    """Calls a delete API. If the resource is already gone, that's fine, so a second delete finishes the job."""
    try:
        call(**kwargs)
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("ResourceNotFoundException", "NoSuchEntity"):
            raise
        print("  already gone")


def delete(args: argparse.Namespace) -> None:
    if not STATE_FILE.exists():
        sys.exit(f"There's no {STATE_FILE.name}, so there's nothing from create to delete.")
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    session = boto3.Session(region_name=state["region"])
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")
    manager_id = state.get("paymentManagerId")
    connector_id = state.get("paymentConnectorId")

    try:
        if connector_id:
            print(f"1. PayPal connector {connector_id}")
            ignore_missing(cp.delete_payment_connector, paymentManagerId=manager_id, paymentConnectorId=connector_id)
            wait_for(
                lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
                "connector",
                "DELETED",
            )
        if manager_id:
            print(f"2. Payment manager {manager_id}")
            ignore_missing(cp.delete_payment_manager, paymentManagerId=manager_id)
            wait_for(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager", "DELETED")
        if "roleName" in state:
            print(f"3. Service role {state['roleName']}")
            ignore_missing(iam.delete_role_policy, RoleName=state["roleName"], PolicyName=POLICY_NAME)
            ignore_missing(iam.delete_role, RoleName=state["roleName"])
        if "credentialProviderName" in state:
            # AgentCore deletes the PayPal secret in Secrets Manager together with the credential provider.
            print(f"4. Credential provider {state['credentialProviderName']}")
            ignore_missing(cp.delete_payment_credential_provider, name=state["credentialProviderName"])
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - whatever fails, say how to finish
        raise SystemExit(f"{error_message(e)}\nRun delete again to finish. It skips what's already gone.") from None

    STATE_FILE.unlink()
    print(f"\nDone. Deleted {STATE_FILE.name}.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    create_parser = commands.add_parser("create", help="create the four resources")
    create_parser.add_argument("--region", required=True, help="the AWS Region, for example us-west-2")
    create_parser.set_defaults(func=create)
    delete_parser = commands.add_parser("delete", help="delete the resources in paypal_state.json")
    delete_parser.set_defaults(func=delete)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        args.func(args)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - a short message instead of a traceback
        sys.exit(error_message(e))


if __name__ == "__main__":
    main()
