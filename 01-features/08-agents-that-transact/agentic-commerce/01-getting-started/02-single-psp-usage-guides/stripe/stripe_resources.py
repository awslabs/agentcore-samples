"""
Create and delete the AgentCore resources for the Stripe usage guide.

create makes these four resources, in this order, and then prints the three .env lines that the
starter template needs:
  1. Credential provider   holds your Stripe sandbox restricted key. AgentCore keeps the key in
                           AWS Secrets Manager.
  2. Service role          the payment manager assumes it to read the key.
  3. Payment manager       AWS_IAM authorizer, with the service role.
  4. Stripe connector      on the payment manager, with the credential provider.

delete finds the same resources by name, checks that they're the ones that create made, and
deletes them in reverse order, waiting for each one to go. Use the same Region and names that
you used for create.

The restricted key comes from the STRIPE_RESTRICTED_KEY environment variable, or a hidden prompt.
There's no option for it, so it stays out of your shell history.

The connector this script creates is not restricted to cards; extending the sample to additional
Stripe payment methods (Link, ACH, Cash App Pay, Klarna, ...) does not require changing this
script.

Usage:
    python stripe_resources.py create --region us-east-1
    python stripe_resources.py delete --region us-east-1
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shlex
import sys
import time
from collections.abc import Callable
from typing import Any

import boto3
import botocore.session
from botocore.exceptions import BotoCoreError, ClientError, DataNotFoundError

POLICY_NAME = "AgentCorePaymentsStripe"
AGENTCORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"

# Each name has an option, for example --manager-name, with this default.
DEFAULT_NAMES = {
    "credential_provider_name": "AnyCompanyStripeSandbox",
    "role_name": "AnyCompanyStripeServiceRole",
    "manager_name": "AnyCompanyStripeManager",
    "connector_name": "AnyCompanyStripeConnector",
}
NAME_RULES = {
    "credential_provider_name": (r"[A-Za-z0-9_-]{1,128}", "1 to 128 letters, digits, hyphens, or underscores"),
    "role_name": (r"[A-Za-z0-9_+=,.@-]{1,64}", "1 to 64 letters, digits, or _+=,.@- characters"),
    "manager_name": (r"[A-Za-z][A-Za-z0-9]{0,47}", "a letter, then up to 47 letters or digits"),
    "connector_name": (r"[A-Za-z][A-Za-z0-9]{0,47}", "a letter, then up to 47 letters or digits"),
}
RESTRICTED_KEY_RULE = re.compile(r"rk_test_[A-Za-z0-9_]{1,504}")  # a sandbox restricted key
PUBLISHABLE_KEY_RULE = re.compile(r"pk_test_[A-Za-z0-9]+")  # the starter's backend rule, for sandbox keys

POLL_SECONDS = 5
READY_TIMEOUT = 600  # for the payment manager and the connector, and for each deletion
ROLE_RETRY_SECONDS = 10
ROLE_RETRY_TIMEOUT = 180  # a new IAM role can take about 2 minutes to work
SECRET_TIMEOUT = 120


class StepFailed(Exception):
    """A resource reached a failed status, or didn't reach the expected status in time."""


def agentcore_session(region: str) -> boto3.Session:
    """A Boto3 session for the Region, once this Boto3 is known to create Stripe connectors.

    Boto3 1.44.15 and later have the Stripe connector and the payment intent operations.
    """
    core = botocore.session.get_session()
    try:
        model = core.get_service_model("bedrock-agentcore-control")
        has_stripe = "StripeConfigurationInput" in model.shape_names and (
            "stripe" in model.shape_for("CredentialsProviderConfiguration").members
        )
    except DataNotFoundError:
        has_stripe = False
    if not has_stripe:
        sys.exit(
            f"Your Boto3 version ({boto3.__version__}) can't create a Stripe connector.\n"
            "Upgrade it to 1.44.15 or later: pip install --upgrade boto3"
        )
    return boto3.Session(botocore_session=core, region_name=region)


def trust_policy(account: str, region: str, manager_name: str) -> dict:
    """Lets only AgentCore assume the role, and only for this payment manager.

    A payment manager's ID is its name in lowercase, a hyphen, and 10 more characters.
    """
    manager_arns = f"arn:aws:bedrock-agentcore:{region}:{account}:payment-manager/{manager_name.lower()}-*"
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


def permissions_policy(account: str, region: str, manager_name: str, provider_arn: str, secret_arn: str) -> dict:
    """What AgentCore needs to read the Stripe key for the payment manager."""
    directory = f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default"
    identities = f"{directory}/workload-identity/{manager_name.lower()}-*"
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
                "Sid": "StripeSecretRead",
                "Effect": "Allow",
                "Action": ["secretsmanager:GetSecretValue"],
                "Resource": [secret_arn],
                "Condition": {"StringEquals": {"aws:ResourceAccount": account}},
            },
        ],
    }


def read_restricted_key() -> str:
    """Reads the restricted key. The script never prints it, logs it, or writes it to a file."""
    value = os.environ.get("STRIPE_RESTRICTED_KEY")
    if value is None:
        if not sys.stdin.isatty():
            sys.exit("Set STRIPE_RESTRICTED_KEY, or run create in a terminal so that it can ask for the key.")
        try:
            value = getpass.getpass("Stripe restricted key, rk_test_... (input is hidden): ")
        except EOFError:
            value = ""
    value = value.strip()
    if not RESTRICTED_KEY_RULE.fullmatch(value):
        sys.exit(
            "That isn't a Stripe sandbox restricted key. Copy the rk_test_ key you created in step 1, "
            "not a secret key (sk_) or a publishable key (pk_)."
        )
    return value


def read_publishable_key(args: argparse.Namespace) -> str:
    value = args.publishable_key or os.environ.get("STRIPE_PUBLISHABLE_KEY")
    if value is None:
        try:
            value = input("Stripe publishable key, pk_test_...: ")
        except EOFError:
            value = ""
    value = value.strip()
    if not PUBLISHABLE_KEY_RULE.fullmatch(value):
        sys.exit("That isn't a Stripe sandbox publishable key. Copy the pk_test_ key from Standard keys.")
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
        for configuration in connector["credentialProviderConfigurations"]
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


def delete_command(args: argparse.Namespace) -> str:
    """The delete command for the same Region and names."""
    words = ["python", "stripe_resources.py", "delete", "--region", args.region]
    for attribute, default in DEFAULT_NAMES.items():
        if getattr(args, attribute) != default:
            words += ["--" + attribute.replace("_", "-"), getattr(args, attribute)]
    return shlex.join(words)


def create_payment_manager(cp, name: str, role_arn: str) -> dict:
    """Creates the payment manager, and tries again while the new IAM role doesn't work yet."""
    deadline = time.monotonic() + ROLE_RETRY_TIMEOUT
    told = False
    while True:
        try:
            return cp.create_payment_manager(name=name, authorizerType="AWS_IAM", roleArn=role_arn)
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
    session = agentcore_session(args.region)
    restricted_key = read_restricted_key()
    publishable_key = read_publishable_key(args)
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account}, Region {args.region}")
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")

    existing = []
    if get_or_none(cp.get_payment_credential_provider, "ResourceNotFoundException", name=args.credential_provider_name):
        existing.append(f"credential provider {args.credential_provider_name}")
    if get_or_none(iam.get_role, "NoSuchEntity", RoleName=args.role_name):
        existing.append(f"service role {args.role_name}")
    if any(manager["name"] == args.manager_name for manager in payment_managers(cp)):
        existing.append(f"payment manager {args.manager_name}")
    if existing:
        sys.exit(
            f"Already exists: {', '.join(existing)}. Nothing was created.\n"
            f"If you made them with this guide, delete them with {delete_command(args)}. Or choose other names."
        )

    created: list[str] = []
    try:
        print(f"1. Credential provider {args.credential_provider_name}")
        provider = cp.create_payment_credential_provider(
            name=args.credential_provider_name,
            credentialProviderVendor="Stripe",
            providerConfigurationInput={
                "stripeConfiguration": {"restrictedKey": restricted_key, "restrictedKeySource": "MANAGED"}
            },
        )
        created.append(f"credential provider {args.credential_provider_name}")
        provider_arn = provider["credentialProviderArn"]
        secret_arn = provider["providerConfigurationOutput"]["stripeConfiguration"]["restrictedKeyArn"]["secretArn"]
        print(f"  created {provider_arn}")
        print(f"  AgentCore keeps the restricted key in AWS Secrets Manager: {secret_arn}")

        print(f"2. Service role {args.role_name}")
        role_arn = iam.create_role(
            RoleName=args.role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy(account, args.region, args.manager_name)),
            Description="Lets the AgentCore payment manager read the Stripe restricted key",
        )["Role"]["Arn"]
        created.append(f"service role {args.role_name}")
        policy = permissions_policy(account, args.region, args.manager_name, provider_arn, secret_arn)
        iam.put_role_policy(RoleName=args.role_name, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(policy))
        print(f"  created {role_arn}, with the inline policy {POLICY_NAME}")

        print(f"3. Payment manager {args.manager_name}")
        manager_id = create_payment_manager(cp, args.manager_name, role_arn)["paymentManagerId"]
        created.append(f"payment manager {args.manager_name} ({manager_id})")
        print(f"  created {manager_id}; waiting until it's READY")
        manager = wait_until_ready(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager")

        print(f"4. Stripe connector {args.connector_name}")
        connector_id = cp.create_payment_connector(
            paymentManagerId=manager_id,
            name=args.connector_name,
            type="Stripe",
            credentialProviderConfigurations=[{"stripe": {"credentialProviderArn": provider_arn}}],
        )["paymentConnectorId"]
        created.append(f"Stripe connector {args.connector_name} ({connector_id})")
        print(f"  created {connector_id}; waiting until it's READY")
        wait_until_ready(
            lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
            "connector",
        )
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - whatever fails, say what to delete
        lines = [error_message(e).replace(restricted_key, "****")]  # in case a message ever echoes the key
        if created:
            lines.append(f"Already created: {', '.join(created)}.")
            lines.append(f"To delete them, run: {delete_command(args)}")
        raise SystemExit("\n".join(lines)) from None

    print("\nDone. Put these lines in the starter template's .env:\n")
    print(f"AGENTCORE_PAYMENT_MANAGER_ARN={manager['paymentManagerArn']}")
    print(f"STRIPE_PAYMENT_CONNECTOR_ID={connector_id}")
    print(f"STRIPE_PUBLISHABLE_KEY={publishable_key}")


def find_resources(cp, iam, args: argparse.Namespace) -> dict:
    """The resources that delete would delete, found by name. Missing ones are None."""
    found: dict[str, Any] = {"connectors": [], "provider_users": [], "inline": [], "attached": [], "managers": []}
    found["provider"] = get_or_none(
        cp.get_payment_credential_provider, "ResourceNotFoundException", name=args.credential_provider_name
    )
    found["managers"] = payment_managers(cp)
    named = [manager for manager in found["managers"] if manager["name"] == args.manager_name]
    if len(named) > 1:
        sys.exit(f"More than one payment manager is named {args.manager_name}. Nothing was deleted.")
    found["manager"] = named[0] if named else None
    found["connector"] = None
    if found["manager"]:
        manager_id = found["manager"]["paymentManagerId"]
        found["connectors"] = payment_connectors(cp, manager_id)
        ours = [connector for connector in found["connectors"] if connector["name"] == args.connector_name]
        if ours:
            found["connector"] = cp.get_payment_connector(
                paymentManagerId=manager_id, paymentConnectorId=ours[0]["paymentConnectorId"]
            )

    if found["provider"]:
        # Connectors on other payment managers can use the credential provider, and deleting it breaks them.
        for manager in found["managers"]:
            if manager is found["manager"]:
                continue
            for summary in payment_connectors(cp, manager["paymentManagerId"]):
                connector = get_or_none(
                    cp.get_payment_connector,
                    "ResourceNotFoundException",
                    paymentManagerId=manager["paymentManagerId"],
                    paymentConnectorId=summary["paymentConnectorId"],
                )
                if connector and args.credential_provider_name in provider_names(connector):
                    found["provider_users"].append(f"{summary['name']} on payment manager {manager['name']}")

    role = get_or_none(iam.get_role, "NoSuchEntity", RoleName=args.role_name)
    found["role"] = role["Role"] if role else None
    if found["role"]:
        pages = iam.get_paginator("list_role_policies").paginate(RoleName=args.role_name)
        found["inline"] = [name for page in pages for name in page["PolicyNames"]]
        pages = iam.get_paginator("list_attached_role_policies").paginate(RoleName=args.role_name)
        found["attached"] = [policy["PolicyName"] for page in pages for policy in page["AttachedPolicies"]]
    return found


def safety_problems(found: dict, args: argparse.Namespace, account: str) -> list[str]:
    """Reasons that the resources might not be the ones that create made."""
    problems = []
    if found["connector"]:
        if found["connector"]["type"] != "Stripe":
            problems.append(f"connector {args.connector_name} is a {found['connector']['type']} connector")
        if provider_names(found["connector"]) != [args.credential_provider_name]:
            problems.append(f"connector {args.connector_name} doesn't use {args.credential_provider_name}")
    others = [connector["name"] for connector in found["connectors"] if connector["name"] != args.connector_name]
    if others:
        problems.append(f"payment manager {args.manager_name} also has other connectors: {', '.join(others)}")
    if found["manager"] and found["manager"].get("roleArn") != f"arn:aws:iam::{account}:role/{args.role_name}":
        problems.append(f"payment manager {args.manager_name} doesn't use service role {args.role_name}")
    if found["provider"]:
        stripe = found["provider"]["providerConfigurationOutput"].get("stripeConfiguration", {})
        if found["provider"]["credentialProviderVendor"] != "Stripe":
            problems.append(f"credential provider {args.credential_provider_name} isn't for Stripe")
        elif stripe.get("restrictedKeySource") != "MANAGED":
            problems.append(f"credential provider {args.credential_provider_name} uses a secret you manage")
        if found["provider_users"]:
            users = ", ".join(found["provider_users"])
            problems.append(f"connectors on other payment managers use {args.credential_provider_name}: {users}")
    if found["role"]:
        role = f"service role {args.role_name}"
        if found["role"]["AssumeRolePolicyDocument"] != trust_policy(account, args.region, args.manager_name):
            problems.append(f"{role} doesn't have the trust policy that create adds")
        if found["attached"]:
            problems.append(f"{role} has attached managed policies: {', '.join(found['attached'])}")
        extra = [name for name in found["inline"] if name != POLICY_NAME]
        if extra:
            problems.append(f"{role} has other inline policies: {', '.join(extra)}")
        users = [m["name"] for m in found["managers"] if m.get("roleArn") == found["role"]["Arn"]]
        users = [name for name in users if name != args.manager_name]
        if users:
            problems.append(f"{role} is also the role of payment managers: {', '.join(users)}")
    return problems


def wait_for_secret_deletion(sm, secret_arn: str) -> None:
    """AgentCore deletes the key's secret with the credential provider. Deletes it only if it stays."""
    start = time.monotonic()
    while True:
        secret = get_or_none(sm.describe_secret, "ResourceNotFoundException", SecretId=secret_arn)
        if secret is None:
            print(f"  the restricted key's secret is gone after {time.monotonic() - start:.0f} s")
            return
        if "DeletedDate" in secret:
            print("  the restricted key's secret is scheduled for deletion, so Secrets Manager removes it")
            return
        if time.monotonic() - start >= SECRET_TIMEOUT:
            break
        time.sleep(POLL_SECONDS)
    deletion_date = sm.delete_secret(SecretId=secret_arn)["DeletionDate"]
    print(
        f"  the restricted key's secret stayed, so the script deleted it. It's removed after {deletion_date:%Y-%m-%d}"
    )


def delete(args: argparse.Namespace) -> None:
    session = agentcore_session(args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account}, Region {args.region}")
    cp = session.client("bedrock-agentcore-control")
    iam = session.client("iam")
    sm = session.client("secretsmanager")
    found = find_resources(cp, iam, args)

    resources = [
        (f"Stripe connector {args.connector_name}", found["connector"]),
        (f"Payment manager {args.manager_name}", found["manager"]),
        (f"Service role {args.role_name}", found["role"]),
        (
            f"Credential provider {args.credential_provider_name}, with the secret AgentCore keeps for it",
            found["provider"],
        ),
    ]
    if all(item is None for _, item in resources):
        print("Nothing to delete.")
        return
    print("Found:\n" + "\n".join(f"  {name}" for name, item in resources if item is not None))
    problems = safety_problems(found, args, account)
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
    if found["provider"]:
        stripe = found["provider"]["providerConfigurationOutput"].get("stripeConfiguration", {})
        secret_arn = stripe.get("restrictedKeyArn", {}).get("secretArn")
    try:
        print(f"1. Stripe connector {args.connector_name}")
        if found["connector"]:
            manager_id, connector_id = found["manager"]["paymentManagerId"], found["connector"]["paymentConnectorId"]
            cp.delete_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id)
            wait_until_gone(
                lambda: cp.get_payment_connector(paymentManagerId=manager_id, paymentConnectorId=connector_id),
                "connector",
            )
        else:
            print("  already gone")

        print(f"2. Payment manager {args.manager_name}")
        if found["manager"]:
            manager_id = found["manager"]["paymentManagerId"]
            cp.delete_payment_manager(paymentManagerId=manager_id)
            wait_until_gone(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager")
        else:
            print("  already gone")

        print(f"3. Service role {args.role_name}")
        if found["role"]:
            if POLICY_NAME in found["inline"]:
                iam.delete_role_policy(RoleName=args.role_name, PolicyName=POLICY_NAME)
            iam.delete_role(RoleName=args.role_name)
            print(f"  deleted the role and its inline policy {POLICY_NAME}")
        else:
            print("  already gone")

        print(f"4. Credential provider {args.credential_provider_name}")
        if found["provider"]:
            cp.delete_payment_credential_provider(name=args.credential_provider_name)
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
                f"{error_message(e)}\nThe restricted key's secret may still exist. To delete it, run:\n"
                f"aws secretsmanager delete-secret --region {shlex.quote(args.region)} "
                f"--secret-id {shlex.quote(secret_arn)}"
            ) from None
    print("\nDone.")


def parse_args() -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--region", required=True, help="the AWS Region, for example us-east-1")
    for attribute, default in DEFAULT_NAMES.items():
        option = "--" + attribute.replace("_", "-")
        common.add_argument(
            option, metavar="NAME", default=default, help=f"{NAME_RULES[attribute][1]} (default: %(default)s)"
        )

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    create_parser = commands.add_parser(
        "create",
        parents=[common],
        help="create the four resources",
        description="Create the four AgentCore resources, and print the .env lines for the starter template. "
        "The restricted key comes from STRIPE_RESTRICTED_KEY, or a hidden prompt.",
    )
    create_parser.add_argument(
        "--publishable-key",
        metavar="KEY",
        help="your Stripe sandbox publishable key, pk_test_... (default: STRIPE_PUBLISHABLE_KEY, or a prompt)",
    )
    create_parser.set_defaults(func=create)
    delete_parser = commands.add_parser(
        "delete",
        parents=[common],
        help="delete the four resources",
        description="Delete the four AgentCore resources that create made, after you confirm.",
    )
    delete_parser.add_argument("--yes", action="store_true", help="delete without asking for confirmation")
    delete_parser.set_defaults(func=delete)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    for attribute, (rule, words) in NAME_RULES.items():
        value = getattr(args, attribute)
        if not re.fullmatch(rule, value):
            sys.exit(f"--{attribute.replace('_', '-')} {value!r} isn't valid. Use {words}.")
    try:
        args.func(args)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - a short message instead of a traceback
        sys.exit(error_message(e))


if __name__ == "__main__":
    main()
