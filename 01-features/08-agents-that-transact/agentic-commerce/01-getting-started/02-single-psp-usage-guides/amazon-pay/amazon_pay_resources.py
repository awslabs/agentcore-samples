"""
Create and delete the AgentCore resources for the Amazon Pay usage guide.

create makes these four resources, in this order, and then prints the three .env lines that the
starter template needs:
  1. Credential provider   holds your merchant ID, store ID, Amazon Pay region and MWS auth token.
                           AgentCore keeps the token in AWS Secrets Manager.
  2. Service role          the payment manager assumes it to read the token.
  3. Payment manager       AWS_IAM authorizer, with the service role.
  4. Amazon Pay connector  on the payment manager, with the credential provider. AgentCore checks
                           the token with Amazon Pay when it creates the connector.

delete finds the same resources by name, checks that they're the ones that create made and that
nothing else uses them, and deletes them in reverse order, waiting for each one to go. Use the
same Region that you used for create.

The MWS auth token comes from the AMAZON_PAY_MWS_AUTH_TOKEN environment variable, or a hidden
prompt. There's no option for it, so it stays out of your shell history.

Usage:
    python amazon_pay_resources.py create --region us-east-1 --amazon-pay-region NA \\
        --merchant-id <merchant-id> --store-id <store-id>
    python amazon_pay_resources.py delete --region us-east-1
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import sys
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import boto3
import botocore.session
from botocore.exceptions import BotoCoreError, ClientError, DataNotFoundError, UnknownServiceError
from botocore.model import NoShapeFoundError

PROVIDER_NAME = "AnyCompanyAmazonPaySandbox"
ROLE_NAME = "AnyCompanyAmazonPayServiceRole"
POLICY_NAME = "AgentCorePaymentsAmazonPay"
MANAGER_NAME = "AnyCompanyAmazonPayManager"
CONNECTOR_NAME = "AnyCompanyAmazonPayConnector"
AGENTCORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"

POLL_SECONDS = 5
READY_TIMEOUT = 600  # for the payment manager and the connector, and for each deletion
ROLE_RETRY_SECONDS = 10
ROLE_RETRY_TIMEOUT = 180  # a new IAM role can take about 2 minutes to work
SECRET_TIMEOUT = 120


class StepFailed(Exception):
    pass


def amazon_pay_session(region: str) -> boto3.Session:
    """A Boto3 session, after checking that this Boto3 can create Amazon Pay connectors."""
    core = botocore.session.get_session()
    try:
        model = core.get_service_model("bedrock-agentcore-control")
        supported = "amazonPay" in model.shape_for("CredentialsProviderConfiguration").members
    except (UnknownServiceError, DataNotFoundError, NoShapeFoundError):
        supported = False  # a Boto3 from before AgentCore or its payment connectors
    if not supported:
        sys.exit(
            "This version of Boto3 can't create Amazon Pay connectors. Update it with "
            "pip install --upgrade -r requirements.txt, and run the script again."
        )
    return boto3.Session(botocore_session=core, region_name=region)


def trust_policy(account: str, region: str) -> dict:
    """Lets only AgentCore assume the role, and only for this payment manager.

    A payment manager's ID is its name in lowercase, a hyphen, and 10 more characters.
    """
    manager_arns = f"arn:aws:bedrock-agentcore:{region}:{account}:payment-manager/{MANAGER_NAME.lower()}-*"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": AGENTCORE_PRINCIPAL},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {"aws:SourceArn": manager_arns},
                },
            }
        ],
    }


def permissions_policy(account: str, region: str, provider_arn: str, secret_arn: str) -> dict:
    """What AgentCore needs to read the MWS auth token for the payment manager."""
    directory = f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default"
    identities = f"{directory}/workload-identity/{MANAGER_NAME.lower()}-*"
    vault = provider_arn.rsplit("/paymentcredentialprovider/", 1)[0]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "WorkloadIdentityManagement",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:CreateWorkloadIdentity",
                    "bedrock-agentcore:DeleteWorkloadIdentity",
                    "bedrock-agentcore:TagResource",
                ],
                "Resource": [directory, f"{directory}/workload-identity/*"],
            },
            {
                "Sid": "WorkloadIdentityAccess",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetWorkloadAccessToken"],
                "Resource": [directory, identities],
            },
            {
                "Sid": "PaymentTokenAccess",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetResourcePaymentToken"],
                "Resource": [vault, provider_arn, directory, identities],
            },
            {
                "Sid": "CredentialProviderRead",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:GetPaymentCredentialProvider", "bedrock-agentcore:TagResource"],
                "Resource": [vault, provider_arn],
            },
            {
                "Sid": "AmazonPayTokenSecretRead",
                "Effect": "Allow",
                "Action": ["secretsmanager:GetSecretValue"],
                "Resource": [secret_arn],
                "Condition": {"StringEquals": {"aws:ResourceAccount": account}},
            },
        ],
    }


def policy_document(document: Any) -> Any:
    """An IAM policy document as a dict. Boto3 usually decodes it; the API returns URL-encoded JSON."""
    if isinstance(document, str):
        return json.loads(urllib.parse.unquote(document))
    return document


def read_token() -> str:
    """Reads the MWS auth token. The script never prints it, logs it, or writes it to a file."""
    value = os.environ.get("AMAZON_PAY_MWS_AUTH_TOKEN")
    if value is None:
        if not sys.stdin.isatty():
            sys.exit("Set AMAZON_PAY_MWS_AUTH_TOKEN, or run create in a terminal so that it can ask for the token.")
        try:
            value = getpass.getpass("MWS auth token, amzn.mws.... (input is hidden): ")
        except EOFError:
            value = ""
    value = value.strip()
    if not value:
        sys.exit("No MWS auth token. Copy the token from your merchant's authorization of AgentCore Payments.")
    return value


def error_code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def error_message(e: BaseException) -> str:
    """A short message, without a traceback. ClientError messages don't include request bodies."""
    if isinstance(e, ClientError):
        error = e.response.get("Error", {})
        return f"{e.operation_name} failed: {error.get('Code', 'Unknown')}: {error.get('Message', '')}"
    if isinstance(e, KeyboardInterrupt):
        return "Interrupted."
    if isinstance(e, (BotoCoreError, StepFailed)):
        return str(e)
    return f"Unexpected error: {type(e).__name__}: {e}"


def get_or_none(call: Callable[..., dict], missing: str, **kwargs: Any) -> dict | None:
    """Calls a get API, and returns None if the resource doesn't exist."""
    try:
        return call(**kwargs)
    except ClientError as e:
        if error_code(e) == missing:
            return None
        raise


def find_manager(cp) -> dict | None:
    pages = cp.get_paginator("list_payment_managers").paginate()
    named = [m for page in pages for m in page["paymentManagers"] if m["name"] == MANAGER_NAME]
    return named[0] if named else None


def payment_managers(cp) -> list[dict]:
    pages = cp.get_paginator("list_payment_managers").paginate()
    return [manager for page in pages for manager in page["paymentManagers"]]


def payment_connectors(cp, manager_id: str) -> list[dict]:
    pages = cp.get_paginator("list_payment_connectors").paginate(paymentManagerId=manager_id)
    return [connector for page in pages for connector in page["paymentConnectors"]]


def provider_names(connector: dict) -> list[str]:
    """The names of the credential providers that a connector, from GetPaymentConnector, uses."""
    return [
        settings.get("credentialProviderArn", "").rsplit("/", 1)[-1]
        for configuration in connector.get("credentialProviderConfigurations", [])
        for settings in configuration.values()
    ]


def wait_until_ready(get: Callable[[], dict], label: str) -> dict:
    start = time.monotonic()
    while True:
        item = get()
        status = item["status"]
        if status == "READY":
            print(f"  READY after {time.monotonic() - start:.0f} s")
            return item
        if status.endswith("_FAILED"):
            raise StepFailed(f"The {label} is {status}.")
        if time.monotonic() - start >= READY_TIMEOUT:
            raise StepFailed(f"The {label} isn't READY after 10 minutes. Its status is {status}.")
        time.sleep(POLL_SECONDS)


def wait_until_gone(get: Callable[[], dict], label: str) -> None:
    """Deletions finish in the background, so the next step waits for this one."""
    start = time.monotonic()
    while True:
        try:
            status = get()["status"]
        except ClientError as e:
            if error_code(e) != "ResourceNotFoundException":
                raise
            print(f"  deleted after {time.monotonic() - start:.0f} s")
            return
        if status == "DELETE_FAILED":
            raise StepFailed(f"The {label} is {status}.")
        if time.monotonic() - start >= READY_TIMEOUT:
            raise StepFailed(f"The {label} still exists after 10 minutes. Its status is {status}.")
        time.sleep(POLL_SECONDS)


def create_payment_manager(cp, role_arn: str) -> dict:
    """Creates the payment manager, and tries again while the new IAM role doesn't work yet."""
    deadline = time.monotonic() + ROLE_RETRY_TIMEOUT
    told = False
    while True:
        try:
            return cp.create_payment_manager(name=MANAGER_NAME, authorizerType="AWS_IAM", roleArn=role_arn)
        except ClientError as e:
            message = e.response.get("Error", {}).get("Message", "")
            about_role = error_code(e) in ("ValidationException", "AccessDeniedException") and "role" in message.lower()
            if not about_role or time.monotonic() + ROLE_RETRY_SECONDS > deadline:
                raise
            if not told:
                print(f"  the new role doesn't work yet ({error_code(e)}); retrying every 10 s for up to 3 minutes")
                told = True
            time.sleep(ROLE_RETRY_SECONDS)


def create(args: argparse.Namespace) -> None:
    session = amazon_pay_session(args.region)
    token = read_token()
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account}, Region {args.region}")
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")
    delete_command = shlex.join(["python", "amazon_pay_resources.py", "delete", "--region", args.region])

    existing = []
    if get_or_none(cp.get_payment_credential_provider, "ResourceNotFoundException", name=PROVIDER_NAME):
        existing.append(f"credential provider {PROVIDER_NAME}")
    if get_or_none(iam.get_role, "NoSuchEntity", RoleName=ROLE_NAME):
        existing.append(f"service role {ROLE_NAME}")
    if find_manager(cp):
        existing.append(f"payment manager {MANAGER_NAME}")
    if existing:
        sys.exit(
            f"Already exists: {', '.join(existing)}. Nothing was created.\n"
            f"If you made them with this guide, delete them with {delete_command}."
        )

    created: list[str] = []
    try:
        print(f"1. Credential provider {PROVIDER_NAME}")
        provider = cp.create_payment_credential_provider(
            name=PROVIDER_NAME,
            credentialProviderVendor="AmazonPay",
            providerConfigurationInput={
                "amazonPayConfiguration": {
                    "merchantId": args.merchant_id,
                    "storeId": args.store_id,
                    "authorizationToken": token,
                    "amazonPayRegion": args.amazon_pay_region,
                    "environment": "SANDBOX",
                }
            },
        )
        created.append(f"credential provider {PROVIDER_NAME}")
        provider_arn = provider["credentialProviderArn"]
        amazon_pay = provider["providerConfigurationOutput"]["amazonPayConfiguration"]
        secret_arn = amazon_pay["authorizationTokenArn"]["secretArn"]
        print(f"  created {provider_arn}")
        print(f"  AgentCore keeps the MWS auth token in AWS Secrets Manager: {secret_arn}")

        print(f"2. Service role {ROLE_NAME}")
        role_arn = iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy(account, args.region)),
            Description="Lets the AgentCore payment manager read the Amazon Pay MWS auth token",
        )["Role"]["Arn"]
        created.append(f"service role {ROLE_NAME}")
        policy = permissions_policy(account, args.region, provider_arn, secret_arn)
        iam.put_role_policy(RoleName=ROLE_NAME, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(policy))
        print(f"  created {role_arn}, with the inline policy {POLICY_NAME}")

        print(f"3. Payment manager {MANAGER_NAME}")
        manager_id = create_payment_manager(cp, role_arn)["paymentManagerId"]
        created.append(f"payment manager {MANAGER_NAME} ({manager_id})")
        print(f"  created {manager_id}; waiting until it's READY")
        manager = wait_until_ready(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager")

        print(f"4. Amazon Pay connector {CONNECTOR_NAME}")
        connector_id = cp.create_payment_connector(
            paymentManagerId=manager_id,
            name=CONNECTOR_NAME,
            type="AmazonPay",
            credentialProviderConfigurations=[{"amazonPay": {"credentialProviderArn": provider_arn}}],
        )["paymentConnectorId"]
        created.append(f"Amazon Pay connector {CONNECTOR_NAME} ({connector_id})")
        print(f"  created {connector_id}; waiting until it's READY")
        wait_until_ready(
            lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
            "connector",
        )
        env_lines = [
            f"AGENTCORE_PAYMENT_MANAGER_ARN={manager['paymentManagerArn']}",
            f"AMAZON_PAY_PAYMENT_CONNECTOR_ID={connector_id}",
            f"AMAZON_PAY_REGION={args.amazon_pay_region}",
        ]
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - whatever fails, say what to delete
        lines = [error_message(e).replace(token, "****")]  # in case a message ever echoes the token
        if created:
            lines.append(f"Already created: {', '.join(created)}.")
            lines.append(f"To delete them, run: {delete_command}")
        raise SystemExit("\n".join(lines)) from None

    print("\nDone. Put these lines in the starter template's .env:\n")
    print("\n".join(env_lines))


def wait_for_secret_deletion(sm, secret_arn: str) -> None:
    """AgentCore deletes the token's secret with the credential provider. Deletes it only if it stays."""
    start = time.monotonic()
    while True:
        secret = get_or_none(sm.describe_secret, "ResourceNotFoundException", SecretId=secret_arn)
        if secret is None:
            print(f"  the token's secret is gone after {time.monotonic() - start:.0f} s")
            return
        if "DeletedDate" in secret:
            print("  the token's secret is scheduled for deletion, so Secrets Manager removes it")
            return
        if time.monotonic() - start >= SECRET_TIMEOUT:
            break
        time.sleep(POLL_SECONDS)
    deletion_date = sm.delete_secret(SecretId=secret_arn)["DeletionDate"]
    print(f"  the token's secret stayed, so the script deleted it. It's removed after {deletion_date:%Y-%m-%d}")


def delete(args: argparse.Namespace) -> None:
    session = amazon_pay_session(args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account}, Region {args.region}")
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")
    sm = session.client("secretsmanager")

    provider = get_or_none(cp.get_payment_credential_provider, "ResourceNotFoundException", name=PROVIDER_NAME)
    managers = payment_managers(cp)
    named = [manager for manager in managers if manager["name"] == MANAGER_NAME]
    if len(named) > 1:
        sys.exit(f"More than one payment manager is named {MANAGER_NAME}. Nothing was deleted.")
    manager = named[0] if named else None
    connectors = payment_connectors(cp, manager["paymentManagerId"]) if manager else []
    ours = [summary for summary in connectors if summary["name"] == CONNECTOR_NAME]
    connector = (
        cp.get_payment_connector(
            paymentManagerId=manager["paymentManagerId"], paymentConnectorId=ours[0]["paymentConnectorId"]
        )
        if manager and ours
        else None
    )
    role = get_or_none(iam.get_role, "NoSuchEntity", RoleName=ROLE_NAME)
    resources = [
        (f"Amazon Pay connector {CONNECTOR_NAME}", connector),
        (f"Payment manager {MANAGER_NAME}", manager),
        (f"Service role {ROLE_NAME}", role),
        (f"Credential provider {PROVIDER_NAME}, with the secret AgentCore keeps for it", provider),
    ]
    if all(item is None for _, item in resources):
        print("Nothing to delete.")
        return
    print("Found:\n" + "\n".join(f"  {name}" for name, item in resources if item is not None))

    # Stop before deleting anything that create didn't make, or that something else still uses.
    problems = []
    role_arn = f"arn:aws:iam::{account}:role/{ROLE_NAME}"
    others = [summary["name"] for summary in connectors if summary["name"] != CONNECTOR_NAME]
    if others:
        problems.append(f"payment manager {MANAGER_NAME} also has other connectors: {', '.join(others)}")
    if manager and manager.get("roleArn") != role_arn:
        problems.append(f"payment manager {MANAGER_NAME} doesn't use service role {ROLE_NAME}")
    if connector and (connector["type"] != "AmazonPay" or provider_names(connector) != [PROVIDER_NAME]):
        problems.append(f"connector {CONNECTOR_NAME} isn't an Amazon Pay connector that uses {PROVIDER_NAME}")
    if provider:
        amazon_pay = provider["providerConfigurationOutput"].get("amazonPayConfiguration", {})
        if provider["credentialProviderVendor"] != "AmazonPay":
            problems.append(f"credential provider {PROVIDER_NAME} isn't for Amazon Pay")
        elif amazon_pay.get("authorizationTokenSource") != "MANAGED":
            problems.append(f"credential provider {PROVIDER_NAME} uses a secret you manage")
        for other in managers:
            if manager and other["paymentManagerId"] == manager["paymentManagerId"]:
                continue
            for summary in payment_connectors(cp, other["paymentManagerId"]):
                found = get_or_none(
                    cp.get_payment_connector,
                    "ResourceNotFoundException",
                    paymentManagerId=other["paymentManagerId"],
                    paymentConnectorId=summary["paymentConnectorId"],
                )
                if found and PROVIDER_NAME in provider_names(found):
                    problems.append(
                        f"connector {summary['name']} on payment manager {other['name']} uses {PROVIDER_NAME}"
                    )
    if role:
        # IAM roles are global, but the role's trust policy names one Region.
        if policy_document(role["Role"].get("AssumeRolePolicyDocument")) != trust_policy(account, args.region):
            problems.append(
                f"service role {ROLE_NAME}'s trust policy names another Region, or was changed. "
                "Run delete with the Region you used for create"
            )
        pages = iam.get_paginator("list_attached_role_policies").paginate(RoleName=ROLE_NAME)
        attached = [policy["PolicyName"] for page in pages for policy in page["AttachedPolicies"]]
        if attached:
            problems.append(f"service role {ROLE_NAME} has attached managed policies: {', '.join(attached)}")
        pages = iam.get_paginator("list_role_policies").paginate(RoleName=ROLE_NAME)
        extra = [name for page in pages for name in page["PolicyNames"] if name != POLICY_NAME]
        if extra:
            problems.append(f"service role {ROLE_NAME} has other inline policies: {', '.join(extra)}")
        users = [m["name"] for m in managers if m.get("roleArn") == role_arn and m["name"] != MANAGER_NAME]
        if users:
            problems.append(f"service role {ROLE_NAME} is also the role of payment managers: {', '.join(users)}")
    if problems:
        sys.exit("Stopped before deleting anything, because:\n" + "\n".join(f"  - {p}" for p in problems))
    if not args.yes:
        try:
            answer = input("The deletions can't be undone. Type delete to confirm: ")
        except EOFError:
            answer = ""
        if answer.strip() != "delete":
            sys.exit("Not confirmed. Nothing was deleted.")

    secret_arn = None
    if provider:
        amazon_pay = provider["providerConfigurationOutput"].get("amazonPayConfiguration", {})
        secret_arn = amazon_pay.get("authorizationTokenArn", {}).get("secretArn")
    try:
        print(f"1. Amazon Pay connector {CONNECTOR_NAME}")
        if connector:
            manager_id, connector_id = manager["paymentManagerId"], connector["paymentConnectorId"]
            cp.delete_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id)
            wait_until_gone(
                lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
                "connector",
            )
        else:
            print("  already gone")

        print(f"2. Payment manager {MANAGER_NAME}")
        if manager:
            manager_id = manager["paymentManagerId"]
            cp.delete_payment_manager(paymentManagerId=manager_id)
            wait_until_gone(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager")
        else:
            print("  already gone")

        print(f"3. Service role {ROLE_NAME}")
        if role:
            if get_or_none(iam.get_role_policy, "NoSuchEntity", RoleName=ROLE_NAME, PolicyName=POLICY_NAME):
                iam.delete_role_policy(RoleName=ROLE_NAME, PolicyName=POLICY_NAME)
            iam.delete_role(RoleName=ROLE_NAME)
            print(f"  deleted the role and its inline policy {POLICY_NAME}")
        else:
            print("  already gone")

        print(f"4. Credential provider {PROVIDER_NAME}")
        if provider:
            cp.delete_payment_credential_provider(name=PROVIDER_NAME)
            print("  deleted")
        else:
            print("  already gone")
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - whatever fails, say how to finish
        raise SystemExit(f"{error_message(e)}\nRun delete again to finish. It skips what's already gone.") from None

    if secret_arn:
        try:
            wait_for_secret_deletion(sm, secret_arn)
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - the provider is gone, so say where the secret is
            raise SystemExit(
                f"{error_message(e)}\nThe token's secret may still exist: {secret_arn}\n"
                "Delete it in the AWS Secrets Manager console, or with the AWS CLI:\n"
                f"aws secretsmanager delete-secret --region {shlex.quote(args.region)} "
                f"--secret-id {shlex.quote(secret_arn)}"
            ) from None
    print("\nDone.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    create_parser = commands.add_parser(
        "create",
        help="create the four resources",
        description="Create the four AgentCore resources, and print the .env lines for the starter template. "
        "The MWS auth token comes from AMAZON_PAY_MWS_AUTH_TOKEN, or a hidden prompt.",
    )
    create_parser.add_argument("--region", required=True, help="the AWS Region, for example us-east-1")
    create_parser.add_argument(
        "--amazon-pay-region",
        required=True,
        choices=["NA", "EU"],
        help="your merchant's Amazon Pay region: NA for a US merchant, EU for an EU merchant",
    )
    create_parser.add_argument("--merchant-id", required=True, help="your Amazon Pay merchant ID")
    create_parser.add_argument(
        "--store-id", required=True, help="your Amazon Pay store ID, amzn1.application-oa2-client...."
    )
    create_parser.set_defaults(func=create)

    delete_parser = commands.add_parser(
        "delete",
        help="delete the four resources",
        description="Delete the four AgentCore resources that create made, after you confirm.",
    )
    delete_parser.add_argument("--region", required=True, help="the AWS Region that you used for create")
    delete_parser.add_argument("--yes", action="store_true", help="delete without asking for confirmation")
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
