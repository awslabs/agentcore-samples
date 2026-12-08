"""
Create, change and delete the AgentCore resources for the multiple PSPs and wallets demo.

create makes what's missing for the PSPs and wallets you choose, and reuses what's already there, in four steps:
  1. Credential providers  one per PSP or wallet: --stripe, --paypal and --amazon-pay, in any combination.
                           Each holds that PSP's or wallet's sandbox secret, which you paste at a hidden prompt.
                           AgentCore keeps it in AWS Secrets Manager for you.
  2. Service role          AgentCore assumes it, for this payment manager only, to read the credential providers.
  3. Payment manager       AWS_IAM authorizer, with the service role.
  4. Payment connectors    one per PSP or wallet, on the payment manager.
Then it writes this folder's .env. To add a PSP or wallet later, run create again with its option: the payment
manager and the other connectors keep their IDs. If a step fails, fix the cause and run create again.

remove takes PSPs and wallets off, and delete removes everything. Both find the resources by name, list them,
and ask you to type a word to confirm. The script never prints or writes a PSP or wallet secret.

Usage, with the Python of the virtual environment that has Boto3:
    python setup_resources.py create --region us-west-2 --stripe --paypal
    python setup_resources.py remove --region us-west-2 --paypal
    python setup_resources.py delete --region us-west-2
"""

from __future__ import annotations

import argparse
import functools
import getpass
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    DataNotFoundError,
    UnknownServiceError,
)
from botocore.model import NoShapeFoundError

POLICY_NAME = "AgentCorePaymentsMultiPsp"
AGENTCORE_PRINCIPAL = "bedrock-agentcore.amazonaws.com"
AMAZON_PAY_REGION = "NA"  # a US merchant: this demo charges in USD
NOT_ENABLED = "not available for this account"  # the AccessDeniedException a refused connector type gets
POLL_SECONDS = 5
TIMEOUT_SECONDS = 600
# A new IAM role can take a moment to be usable by AgentCore. Retry only a role this run created.
ROLE_RETRY_ATTEMPTS = 5
ROLE_RETRY_SECONDS = 2

# The demo reads .env from this folder. The script writes only IDs, AWS_REGION and browser-safe values there.
HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, ".env")
ENV_SAMPLE = os.path.join(HERE, "env-sample.txt")
ENV_VALUE_RULE = re.compile(r"[A-Za-z0-9:/._-]{0,2048}")  # no spaces, quotes, = or line breaks
RESTART = "Next: restart npm run dev:server, which reads .env only when it starts."


@dataclass(frozen=True)
class Psp:
    """How one PSP or wallet is spelled in the AgentCore API."""

    flag: str
    label: str
    vendor: str  # credentialProviderVendor, and the connector type
    connector_key: str  # the member of credentialProviderConfigurations
    secret_arn_field: str  # where providerConfigurationOutput names the secret that AgentCore keeps

    @property
    def config(
        self,
    ) -> str:  # the member of providerConfigurationInput and providerConfigurationOutput
        return f"{self.connector_key}Configuration"

    @property
    def env_connector(self) -> str:
        return f"{self.flag.upper().replace('-', '_')}_PAYMENT_CONNECTOR_ID"


STRIPE = Psp("stripe", "Stripe", "Stripe", "stripe", "restrictedKeyArn")
PAYPAL = Psp("paypal", "PayPal", "PayPal", "payPal", "clientSecretArn")
AMAZON_PAY = Psp("amazon-pay", "Amazon Pay", "AmazonPay", "amazonPay", "authorizationTokenArn")
PSPS = (STRIPE, PAYPAL, AMAZON_PAY)


def chosen(args: argparse.Namespace) -> tuple[Psp, ...]:
    return tuple(psp for psp in PSPS if getattr(args, psp.flag.replace("-", "_")))


@dataclass(frozen=True)
class Names:
    """Every resource name, from one prefix, so that create, remove and delete always agree."""

    prefix: str

    @property
    def role(self) -> str:
        return f"{self.prefix}MultiPspPaymentsRole"

    @property
    def manager(self) -> str:
        # The manager's ID starts with its name in lowercase, and the trust policy matches that ID.
        return f"{self.prefix.lower()}multipsp"

    # MultiPsp keeps these names apart from the single PSP or wallet guides' names, such as AnyCompanyPayPalSandbox.
    def provider(self, psp: Psp) -> str:
        return f"{self.prefix}MultiPsp{psp.vendor}Sandbox"

    def connector(self, psp: Psp) -> str:
        return f"{self.prefix}MultiPsp{psp.vendor}Connector"  # letters and digits only: - or _ fails later


def trust_policy(account: str, region: str, names: Names) -> dict:
    """Lets only AgentCore assume the role, and only for this payment manager."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": AGENTCORE_PRINCIPAL},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account},
                    "ArnLike": {
                        "aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account}:payment-manager/{names.manager}-*"
                    },
                },
            }
        ],
    }


def permissions_policy(account: str, region: str, names: Names, providers: dict[Psp, dict]) -> dict:
    """The single PSP or wallet guides' statements, with every credential provider and its secret in one policy."""
    prefix = f"arn:aws:bedrock-agentcore:{region}:{account}"
    directory = f"{prefix}:workload-identity-directory/default"
    ours = f"{directory}/workload-identity/{names.manager}-*"
    vault = f"{prefix}:token-vault/default"
    provider_arns = [provider["credentialProviderArn"] for provider in providers.values()]
    statements = [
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
            "Action": "bedrock-agentcore:GetWorkloadAccessToken",
            "Resource": [directory, ours],
        },
        {
            "Sid": "PaymentTokenAccess",
            "Effect": "Allow",
            "Action": "bedrock-agentcore:GetResourcePaymentToken",
            "Resource": [vault, *provider_arns, directory, ours],
        },
        {
            "Sid": "CredentialProviderRead",
            "Effect": "Allow",
            "Action": [
                "bedrock-agentcore:GetPaymentCredentialProvider",
                "bedrock-agentcore:TagResource",
            ],
            "Resource": [vault, *provider_arns],
        },
    ]
    if providers:  # the secrets that AgentCore keeps for the credential providers
        secrets = [
            p["providerConfigurationOutput"][psp.config][psp.secret_arn_field]["secretArn"]
            for psp, p in providers.items()
        ]
        statements.append(
            {
                "Sid": "PspSecretRead",
                "Effect": "Allow",
                "Action": "secretsmanager:GetSecretValue",
                "Resource": secrets,
                "Condition": {"StringEquals": {"aws:ResourceAccount": account}},
            }
        )
    return {"Version": "2012-10-17", "Statement": statements}


def put_policy(iam, names: Names, account: str, region: str, providers: dict[Psp, dict]) -> None:
    """Sets the role's one inline policy, over the credential providers that exist now."""
    policy = permissions_policy(account, region, names, providers)
    iam.put_role_policy(RoleName=names.role, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(policy))
    print(f"  the inline policy {POLICY_NAME} covers: {', '.join(p.label for p in providers) or 'no PSP or wallet'}")


# ---- AWS clients, lookups and waits ----


def upgrade_message(missing: str) -> str:
    """The friendly stop for a Boto3 whose AgentCore Payments model is too old."""
    return (
        f"This version of Boto3 can't create {missing} connectors. Update it with "
        "pip install --upgrade -r requirements.txt, and run the script again."
    )


def connect(args: argparse.Namespace):
    """The account and the clients, after printing the account and Region that every change goes to."""
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"Account {account}, Region {args.region}")
    try:
        cp = session.client("bedrock-agentcore-control")
    except (UnknownServiceError, DataNotFoundError, NoShapeFoundError):
        # A Boto3 with no AgentCore Payments service model at all fails here, before check_model.
        sys.exit(upgrade_message("AgentCore Payments"))
    return account, cp, session.client("iam")


def get_or_none(call, **kwargs) -> dict | None:
    try:
        return call(**kwargs)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("ResourceNotFoundException", "NoSuchEntity"):
            return None
        raise


@dataclass
class Found:
    """What create makes, found by name. A missing resource is None, or absent from its dict."""

    providers: dict[Psp, dict]
    role: dict | None
    manager: dict | None
    connectors: list[dict]  # every connector on the payment manager
    ours: dict[Psp, dict]  # the ones with our names


def find(cp, iam, names: Names) -> Found:
    providers = {}
    for psp in PSPS:
        provider = get_or_none(cp.get_payment_credential_provider, name=names.provider(psp))
        if provider:
            providers[psp] = provider
    role = get_or_none(iam.get_role, RoleName=names.role)
    pages = cp.get_paginator("list_payment_managers").paginate()
    managers = [m for page in pages for m in page["paymentManagers"] if m["name"] == names.manager]
    if len(managers) > 1:  # IDs get a random suffix, so the script doesn't guess which one is ours
        sys.exit(f"More than one payment manager is named {names.manager}. Nothing was changed.")
    manager = managers[0] if managers else None
    connectors = []
    if manager:
        pages = cp.get_paginator("list_payment_connectors").paginate(paymentManagerId=manager["paymentManagerId"])
        connectors = [c for page in pages for c in page["paymentConnectors"]]
    ours = {psp: c for psp in PSPS for c in connectors if c["name"] == names.connector(psp)}
    return Found(providers, role["Role"] if role else None, manager, connectors, ours)


def wait(get, label: str, until: str = "READY") -> dict | None:
    """Polls get() until the resource's status is READY, or, with until="gone", until it no longer exists."""
    start = time.monotonic()
    while time.monotonic() - start < TIMEOUT_SECONDS:
        item = get_or_none(get)
        if item is None and until == "gone":
            print(f"  deleted after {time.monotonic() - start:.0f} s")
            return None
        status = item["status"] if item else "not found"
        if status == until:
            print(f"  {until} after {time.monotonic() - start:.0f} s")
            return item
        if until == "gone":  # a resource from a failed create can show CREATE_FAILED while it's being deleted
            failed = status == "DELETE_FAILED"
        else:
            failed = status not in (
                "CREATING",
                "UPDATING",
                "PROVISIONING",
                "PENDING_AUTHENTICATION",
            )
        if failed:
            sys.exit(f"The {label} is {status}.")
        time.sleep(POLL_SECONDS)
    sys.exit(f"The {label} isn't {until} after {TIMEOUT_SECONDS // 60} minutes.")


# ---- create ----


def ask(prompt: str, value: str | None = None, hidden: bool = False) -> str:
    """A value from its option, else from a prompt. When stdin isn't a terminal, each prompt reads one line of it."""
    if value is None:
        try:
            if hidden and sys.stdin.isatty():
                value = getpass.getpass(f"{prompt} (input is hidden): ")
            else:
                value = input(f"{prompt}: ")
        except EOFError:
            value = ""
    if not value.strip():
        sys.exit(f"The {prompt} is empty.")
    return value.strip()


def read_inputs(psp: Psp, args: argparse.Namespace) -> dict:
    """The provider configuration for one PSP or wallet. Its secret goes only to AgentCore, which keeps it (MANAGED)."""
    if psp is STRIPE:
        key = ask("Stripe sandbox restricted key", hidden=True)
        if not key.startswith("rk_test_"):  # a Stripe credential provider has no environment: the key decides
            sys.exit("Use a Stripe sandbox restricted key, which starts with rk_test_.")
        return {"restrictedKey": key}
    if psp is PAYPAL:
        return {
            "clientId": ask("PayPal sandbox client ID", args.paypal_client_id),
            "clientSecret": ask("PayPal sandbox app secret", hidden=True),
            "environment": "SANDBOX",
        }
    return {
        "merchantId": ask("Amazon Pay merchant ID", args.amazon_pay_merchant_id),
        "storeId": ask("Amazon Pay store ID", args.amazon_pay_store_id),
        "authorizationToken": ask("Amazon Pay MWS auth token", hidden=True),
        "amazonPayRegion": AMAZON_PAY_REGION,
        "environment": "SANDBOX",
    }


def check_model(cp, psps: tuple[Psp, ...]) -> None:
    """Stops before any call if this Boto3 has no connector type for a chosen PSP or wallet."""
    try:
        types = cp.meta.service_model.shape_for("CredentialsProviderConfiguration").members
    except (UnknownServiceError, DataNotFoundError, NoShapeFoundError):
        types = {}
    missing = [psp.label for psp in psps if psp.connector_key not in types]
    if missing:
        sys.exit(upgrade_message(" or ".join(missing)))


def create_payment_manager(cp, names: Names, role_arn: str, role_is_new: bool) -> dict:
    """
    Creates the payment manager. A role created seconds ago may not be usable yet, so a validation
    or access error that names it is retried with a short backoff. Any other error, or the last
    attempt, is raised as before.
    """
    for attempt in range(ROLE_RETRY_ATTEMPTS if role_is_new else 1):
        try:
            return cp.create_payment_manager(name=names.manager, authorizerType="AWS_IAM", roleArn=role_arn)
        except ClientError as e:
            error = e.response["Error"]
            code = error.get("Code", "")
            message = error.get("Message", "")
            last = attempt == ROLE_RETRY_ATTEMPTS - 1
            if (
                not role_is_new
                or last
                or code not in ("ValidationException", "AccessDeniedException")
                or names.role.lower() not in message.lower()
            ):
                raise
            time.sleep(ROLE_RETRY_SECONDS * (attempt + 1))
    raise AssertionError("unreachable")


def create(args: argparse.Namespace) -> None:
    names = Names(args.prefix)
    account, cp, iam = connect(args)
    check_model(cp, chosen(args))
    found = find(cp, iam, names)

    print("1. Credential providers")
    providers = dict(found.providers)
    for psp in chosen(args):
        if psp in providers:
            print(f"  {names.provider(psp)}: already there, reused")
            continue
        providers[psp] = cp.create_payment_credential_provider(
            name=names.provider(psp),
            credentialProviderVendor=psp.vendor,
            providerConfigurationInput={psp.config: read_inputs(psp, args)},
        )
        print(f"  {names.provider(psp)}: created")

    print(f"2. Service role {names.role}")
    role_is_new = False
    if found.role:
        role_arn = found.role["Arn"]
        print("  already there, reused")
    else:
        role_arn = iam.create_role(
            RoleName=names.role,
            AssumeRolePolicyDocument=json.dumps(trust_policy(account, args.region, names)),
            Description="Lets AgentCore Payments read the multiple PSPs and wallets demo's credentials",
        )["Role"]["Arn"]
        role_is_new = True
        print(f"  created {role_arn}")
    put_policy(iam, names, account, args.region, providers)

    print(f"3. Payment manager {names.manager}")
    if found.manager:
        manager_id = found.manager["paymentManagerId"]
        print(f"  already there, reused: {manager_id}")
    else:
        created = create_payment_manager(cp, names, role_arn, role_is_new)
        manager_id = created["paymentManagerId"]
        print(f"  created {manager_id}")
    manager = wait(lambda: cp.get_payment_manager(paymentManagerId=manager_id), "payment manager")

    print("4. Payment connectors")
    connectors = {psp: c["paymentConnectorId"] for psp, c in found.ours.items()}
    for psp in chosen(args):
        name = names.connector(psp)
        if psp in connectors:
            print(f"  {name}: already there, reused: {connectors[psp]}")
        else:
            try:
                connectors[psp] = cp.create_payment_connector(
                    paymentManagerId=manager_id,
                    name=name,
                    type=psp.vendor,
                    credentialProviderConfigurations=[
                        {psp.connector_key: {"credentialProviderArn": providers[psp]["credentialProviderArn"]}}
                    ],
                )["paymentConnectorId"]
            except ClientError as e:
                message = e.response["Error"].get("Message", "")
                if e.response["Error"]["Code"] != "AccessDeniedException" or NOT_ENABLED not in message.lower():
                    raise
                print(f"  {name}: not created: {message} The other PSPs and wallets work without it.")
                continue
            print(f"  {name}: created {connectors[psp]}")
        ids = {"paymentManagerId": manager_id, "paymentConnectorId": connectors[psp]}
        wait(functools.partial(cp.get_payment_connector, **ids), name)

    write_env(env_values(args, manager["paymentManagerArn"], connectors, providers))
    print(f"\nDone. {RESTART}")


# ---- .env ----


def env_values(args, manager_arn: str, connectors: dict[Psp, str], providers: dict[Psp, dict]) -> dict[str, str]:
    """The .env values: an empty connector ID for each PSP or wallet with no connector, and the browser-safe values."""
    values = {"AWS_REGION": args.region, "AGENTCORE_PAYMENT_MANAGER_ARN": manager_arn}
    values |= {psp.env_connector: connectors.get(psp, "") for psp in PSPS}
    if PAYPAL in connectors:
        values["PAYPAL_CLIENT_ID"] = providers[PAYPAL]["providerConfigurationOutput"][PAYPAL.config]["clientId"]
    if AMAZON_PAY in connectors:
        values["AMAZON_PAY_REGION"] = AMAZON_PAY_REGION
    if getattr(args, "stripe_publishable_key", None):
        values["STRIPE_PUBLISHABLE_KEY"] = args.stripe_publishable_key
    return values


def write_env(values: dict[str, str]) -> None:
    """Sets these keys in this folder's .env, and keeps every other line. An existing .env is copied to .env.bak."""
    for key, value in values.items():
        if not ENV_VALUE_RULE.fullmatch(value):
            sys.exit(f"{key} has a character that .env can't hold. .env wasn't changed.")  # never shows the value
    existed = os.path.exists(ENV_FILE)
    with open(ENV_FILE if existed else ENV_SAMPLE, encoding="utf-8") as file:
        lines = file.read().splitlines()
    done = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0]
        if "=" in line and key in values:
            lines[i] = f"{key}={values[key]}"
            done.add(key)
    lines += [f"{key}={value}" for key, value in values.items() if key not in done]
    if existed:
        shutil.copyfile(ENV_FILE, ENV_FILE + ".bak")
    with open(ENV_FILE, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
    print(f"\n{'Updated .env (the old one is .env.bak)' if existed else 'Wrote .env'}: set {', '.join(values)}")


# ---- remove and delete ----


def confirm(word: str, yes: bool) -> None:
    if yes:
        return
    try:
        answer = input(f"This can't be undone. Type {word} to confirm: ")
    except EOFError:
        answer = ""
    if answer.strip() != word:
        sys.exit("Not confirmed. Nothing was changed.")


def delete_connector(cp, manager_id: str, connector: dict) -> None:
    print(f"  connector {connector['name']} ({connector['paymentConnectorId']})")
    ids = {
        "paymentManagerId": manager_id,
        "paymentConnectorId": connector["paymentConnectorId"],
    }
    cp.delete_payment_connector(**ids)
    wait(
        lambda: cp.get_payment_connector(**ids),
        f"connector {connector['name']}",
        until="gone",
    )


def remove(args: argparse.Namespace) -> None:
    """Takes PSPs and wallets off: their connectors, the role's access to them, and their credential providers."""
    names = Names(args.prefix)
    account, cp, iam = connect(args)
    found = find(cp, iam, names)
    targets = [psp for psp in chosen(args) if psp in found.ours or psp in found.providers]
    for psp in chosen(args):
        if psp not in targets:
            print(f"{psp.label}: not found, so nothing to remove")
    if not targets:
        return
    print("To remove:")
    for psp in targets:
        if psp in found.ours:
            print(f"  connector {names.connector(psp)} ({found.ours[psp]['paymentConnectorId']})")
        if psp in found.providers:
            print(f"  credential provider {names.provider(psp)}, with the secret AgentCore keeps for it")
    confirm("remove", args.yes)

    for psp in targets:
        if psp in found.ours:
            delete_connector(cp, found.manager["paymentManagerId"], found.ours[psp])
    keep = {psp: p for psp, p in found.providers.items() if psp not in targets}
    if found.role:
        put_policy(iam, names, account, args.region, keep)
    for psp in targets:
        if psp in found.providers:
            cp.delete_payment_credential_provider(name=names.provider(psp))
            print(f"  credential provider {names.provider(psp)}: deleted")

    if found.manager:
        left = {psp: c["paymentConnectorId"] for psp, c in found.ours.items() if psp not in targets}
        write_env(env_values(args, found.manager["paymentManagerArn"], left, keep))
    print(f"\nDone. The payment manager and the other connectors keep their IDs. {RESTART}")


def delete(args: argparse.Namespace) -> None:
    """Deletes every connector on the payment manager, the manager, the role, and the credential providers."""
    names = Names(args.prefix)
    _, cp, iam = connect(args)
    found = find(cp, iam, names)
    listed = [f"connector {c['name']} ({c['paymentConnectorId']})" for c in found.connectors]
    if found.manager:
        listed.append(f"payment manager {names.manager} ({found.manager['paymentManagerId']})")
    if found.role:
        listed.append(f"service role {names.role}, with the inline policy {POLICY_NAME}")
    listed += [f"credential provider {names.provider(psp)}" for psp in found.providers]
    if not listed:
        print("Nothing to delete: none of the resources that create makes exists.")
        return
    print("Found:\n" + "\n".join(f"  {item}" for item in listed))
    confirm("delete", args.yes)

    for connector in found.connectors:
        delete_connector(cp, found.manager["paymentManagerId"], connector)
    if found.manager:  # only once its connectors are gone: deletes are asynchronous
        print(f"  payment manager {names.manager}")
        manager_id = found.manager["paymentManagerId"]
        cp.delete_payment_manager(paymentManagerId=manager_id)
        wait(
            lambda: cp.get_payment_manager(paymentManagerId=manager_id),
            "payment manager",
            until="gone",
        )
    if found.role:
        get_or_none(iam.delete_role_policy, RoleName=names.role, PolicyName=POLICY_NAME)
        iam.delete_role(RoleName=names.role)
        print(f"  service role {names.role}: deleted")
    for psp in found.providers:
        cp.delete_payment_credential_provider(name=names.provider(psp))
        print(f"  credential provider {names.provider(psp)}: deleted")
    print("\nDone. AgentCore deletes the secrets it keeps with their credential providers.")


# ---- command line ----


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--region", required=True, help="the AWS Region, for example us-west-2")
    common.add_argument(
        "--prefix",
        default="AnyCompany",
        help="starts every resource name, so that two people can share an account (default: %(default)s)",
    )
    choose = argparse.ArgumentParser(add_help=False)
    for psp in PSPS:
        choose.add_argument(f"--{psp.flag}", action="store_true", help=psp.label)
    yes = argparse.ArgumentParser(add_help=False)
    yes.add_argument("--yes", action="store_true", help="don't ask for confirmation")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    create_parser = commands.add_parser(
        "create",
        parents=[common, choose],
        help="create what's missing for the PSPs and wallets you choose, or add a PSP or wallet",
    )
    create_parser.add_argument(
        "--paypal-client-id",
        help="your PayPal sandbox app's client ID (default: a prompt)",
    )
    create_parser.add_argument("--amazon-pay-merchant-id", help="your US (NA) merchant ID (default: a prompt)")
    create_parser.add_argument("--amazon-pay-store-id", help="your Amazon Pay store ID (default: a prompt)")
    create_parser.add_argument("--stripe-publishable-key", help="your pk_test_ key, for .env only")
    create_parser.set_defaults(func=create)
    commands.add_parser("remove", parents=[common, choose, yes], help="remove PSPs and wallets").set_defaults(
        func=remove
    )
    commands.add_parser("delete", parents=[common, yes], help="delete what create made").set_defaults(func=delete)
    args = parser.parse_args(argv)
    if args.command != "delete" and not chosen(args):
        parser.error("choose at least one PSP or wallet: --stripe, --paypal, --amazon-pay")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        args.func(args)
    except (ClientError, BotoCoreError) as e:
        sys.exit(f"{e}\nFix the cause, then run {args.command} again. It skips what's already done.")


if __name__ == "__main__":
    main()
