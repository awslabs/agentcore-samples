"""
Setup script: Creates AgentCore Identity credential providers for:

  1. M2M  — OAuth2 client credentials (Cognito machine client from cognito_config.json)
  2. GitHub 3LO — Authorization code grant for GitHub repository access
  3. Google 3LO — Authorization code grant for Google Calendar access

Run setup_cognito.py first — M2M credentials are read from cognito_config.json.

Usage:
    python setup_oauth_providers.py                         # create the providers
    python setup_oauth_providers.py --cleanup               # delete only the ones this sample created
    python setup_oauth_providers.py --reconcile             # inspect a provider an interrupted run may have made
    python setup_oauth_providers.py --reconcile --adopt-pending | --discard-pending
    python setup_oauth_providers.py --bind-current-account  # bind a record from an older version of this script

Prerequisites:
    - cognito_config.json (from setup_cognito.py)
    - .env file (or environment variables) with:
        GITHUB_CLIENT_ID        GitHub OAuth App client ID
        GITHUB_CLIENT_SECRET    GitHub OAuth App client secret
        GOOGLE_CLIENT_ID        Google OAuth2 client ID
        GOOGLE_CLIENT_SECRET    Google OAuth2 client secret

Outputs:
    oauth_config.json   Provider names, AgentCore callback URLs, and a journal bound to the
                        AWS account ID and Region that ran setup: `created_providers` (with
                        `created_receipts`, the ARN each successful create call returned),
                        `reused_providers` (already existed; never deleted) and, while a create
                        call is in flight, `pending_provider` (name and UTC start time).
                        --cleanup deletes only confirmed creates, and only when the current
                        account and Region match; a pending entry needs --reconcile. No secrets.
                        The file is gitignored; do not commit it.
"""

import argparse
import contextlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

from boto3.session import Session
from botocore.exceptions import ClientError

try:
    from dotenv import load_dotenv

    load_dotenv(override=True)
except ImportError:
    pass

OAUTH_CONFIG_PATH = "oauth_config.json"
# --reconcile --adopt-pending refuses a provider created this long before setup started creating it.
CLOCK_SKEW = timedelta(minutes=5)

try:
    from bedrock_agentcore.services.identity import IdentityClient
except ImportError:
    raise SystemExit("bedrock-agentcore package not found.\nInstall it with: pip install -r requirements.txt")


def create_m2m_provider(identity_client: IdentityClient) -> dict:
    """Create M2M provider using Cognito machine client from cognito_config.json."""
    try:
        with open("cognito_config.json") as f:
            cognito_config = json.load(f)
    except FileNotFoundError:
        print("  Skipping M2M: cognito_config.json not found. Run setup_cognito.py first.")
        return {"name": "M2MProvider", "skipped": True}

    client_id = cognito_config.get("m2m_client_id", "")
    client_secret = cognito_config.get("m2m_client_secret", "")
    token_endpoint = cognito_config.get("m2m_token_endpoint", "")
    region = cognito_config.get("region", "")
    pool_id = cognito_config.get("pool_id", "")

    if not all([client_id, client_secret, token_endpoint]):
        print("  Skipping M2M: m2m fields missing from cognito_config.json.")
        print("  Re-run setup_cognito.py to regenerate.")
        return {"name": "M2MProvider", "skipped": True}

    print("Creating M2M (client credentials) credential provider...")
    try:
        provider = identity_client.create_oauth2_credential_provider(
            {
                "name": "M2MProvider",
                "credentialProviderVendor": "CustomOauth2",
                "oauth2ProviderConfigInput": {
                    "customOauth2ProviderConfig": {
                        "clientId": client_id,
                        "clientSecret": client_secret,
                        "oauthDiscovery": {
                            "discoveryUrl": f"https://cognito-idp.{region}.amazonaws.com/{pool_id}/.well-known/openid-configuration",
                        },
                    }
                },
            }
        )
        print(f"  Created: {provider.get('name')}")
    except Exception as e:
        if "already exists" in str(e).lower():
            print("  M2MProvider already exists; reusing it.")
            return {"name": "M2MProvider", "created": False}
        raise
    return {"name": "M2MProvider", "arn": provider.get("credentialProviderArn"), "created": True}


def create_github_3lo_provider(identity_client: IdentityClient) -> dict:
    """Create GitHub OAuth2 3LO credential provider."""
    client_id = os.environ.get("GITHUB_CLIENT_ID", "")
    client_secret = os.environ.get("GITHUB_CLIENT_SECRET", "")

    if not all([client_id, client_secret]):
        print("  Skipping GitHub 3LO (GITHUB_CLIENT_ID/SECRET not set).")
        return {"name": "GitHub3LOProvider", "skipped": True}

    print("Creating GitHub OAuth2 (authorization code / 3LO) credential provider...")
    try:
        provider = identity_client.create_oauth2_credential_provider(
            {
                "name": "GitHub3LOProvider",
                "credentialProviderVendor": "GithubOauth2",
                "oauth2ProviderConfigInput": {
                    "githubOauth2ProviderConfig": {
                        "clientId": client_id,
                        "clientSecret": client_secret,
                    }
                },
            }
        )
        callback_url = provider.get("callbackUrl", "")
        arn = provider.get("credentialProviderArn")
        created = True
        print(f"  Created: {provider.get('name')}")
    except Exception as e:
        if "already exists" in str(e).lower():
            print("  GitHub3LOProvider already exists.")
            existing = identity_client.cp_client.get_oauth2_credential_provider(name="GitHub3LOProvider")
            callback_url = existing.get("callbackUrl", "")
            arn = None
            created = False
        else:
            raise
    print("\n  IMPORTANT: Add this callback URL to your GitHub OAuth App:")
    print(f"  {callback_url}")
    print("  (GitHub -> Settings -> Developer settings -> OAuth Apps -> your app -> Authorization callback URL)")
    return {"name": "GitHub3LOProvider", "callback_url": callback_url, "arn": arn, "created": created}


def create_google_3lo_provider(identity_client: IdentityClient) -> dict:
    """Create Google OAuth2 3LO credential provider."""
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "")

    if not all([client_id, client_secret]):
        print("  Skipping Google 3LO (GOOGLE_CLIENT_ID/SECRET not set).")
        return {"name": "Google3LOProvider", "skipped": True}

    print("Creating Google OAuth2 (authorization code / 3LO) credential provider...")
    try:
        provider = identity_client.create_oauth2_credential_provider(
            {
                "name": "Google3LOProvider",
                "credentialProviderVendor": "GoogleOauth2",
                "oauth2ProviderConfigInput": {
                    "googleOauth2ProviderConfig": {
                        "clientId": client_id,
                        "clientSecret": client_secret,
                    }
                },
            }
        )
        callback_url = provider.get("callbackUrl", "")
        arn = provider.get("credentialProviderArn")
        created = True
        print(f"  Created: {provider.get('name')}")
    except Exception as e:
        if "already exists" in str(e).lower():
            print("  Google3LOProvider already exists.")
            existing = identity_client.cp_client.get_oauth2_credential_provider(name="Google3LOProvider")
            callback_url = existing.get("callbackUrl", "")
            arn = None
            created = False
        else:
            raise
    print("\n  IMPORTANT: Add this callback URL to your Google OAuth App:")
    print(f"  {callback_url}")
    print(
        "  (Google Cloud Console -> APIs & Services -> Credentials -> OAuth 2.0 Client IDs -> Authorised redirect URIs)"
    )
    return {"name": "Google3LOProvider", "callback_url": callback_url, "arn": arn, "created": created}


def load_saved_record() -> dict:
    try:
        with open(OAUTH_CONFIG_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_record(record: dict) -> None:
    """Write oauth_config.json atomically, so an interrupt never leaves a half-written record."""
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(OAUTH_CONFIG_PATH)), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(record, f, indent=2)
        os.replace(tmp_path, OAUTH_CONFIG_PATH)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp_path)
        raise


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017 (datetime.UTC needs 3.11)


def current_account(session, region: str) -> str:
    """The AWS account the current credentials belong to (sts get-caller-identity)."""
    return session.client("sts", region_name=region).get_caller_identity()["Account"]


def pending_entry(record: dict):
    """The provider a setup run was creating when it stopped, as {"name", "started_at"}, or None."""
    pending = record.get("pending_provider")
    if isinstance(pending, str):  # written by an earlier version of this script, without a timestamp
        return {"name": pending, "started_at": None}
    return pending or None


def check_binding(record: dict, account: str, region: str) -> None:
    """Refuse (SystemExit, before any create or delete call) unless the record belongs to this account and Region."""
    if "account_id" not in record:
        raise SystemExit(
            f"{OAUTH_CONFIG_PATH} does not say which AWS account it was written for (an older version of this\n"
            "script wrote it). Nothing was created or deleted. If you ran setup with the credentials you are\n"
            f"using now (account {account}, Region {region}), bind the record to them, then run the command again:\n"
            "  python setup_oauth_providers.py --bind-current-account"
        )
    if record["account_id"] != account or record.get("region") != region:
        raise SystemExit(
            f"{OAUTH_CONFIG_PATH} was written for account {record['account_id']}, Region {record.get('region')},\n"
            f"but the current credentials and Region are account {account}, Region {region}.\n"
            "Nothing was created or deleted. Switch to the AWS profile and Region that ran setup\n"
            "(for example AWS_PROFILE=<profile> AWS_REGION=<region>) and run the command again."
        )
    for name, receipt in record.get("created_receipts", {}).items():
        arn_parts = (receipt.get("arn") or "").split(":")
        if len(arn_parts) > 4 and (arn_parts[3], arn_parts[4]) != (region, account):
            raise SystemExit(
                f"The recorded ARN for {name} is not in account {account}, Region {region}: {OAUTH_CONFIG_PATH}\n"
                "is inconsistent. Nothing was deleted; delete the providers by hand after checking them."
            )


def reconcile_message(pending: dict) -> str:
    return (
        f"A setup run stopped while creating {pending['name']} (started {pending['started_at'] or 'unknown'}).\n"
        f"{pending['name']} may or may not have been created by this sample, so it is not deleted or reused.\n"
        "Check it, then choose explicitly:\n"
        "  python setup_oauth_providers.py --reconcile                  # show whether it exists, and when it was created\n"
        "  python setup_oauth_providers.py --reconcile --adopt-pending  # it is this sample's: --cleanup may delete it\n"
        "  python setup_oauth_providers.py --reconcile --discard-pending  # leave it alone and forget the marker"
    )


def bind_current_account(record: dict, account: str, region: str) -> None:
    """Explicitly bind an older (unbound) record to the current account and Region."""
    if not record:
        print(f"No {OAUTH_CONFIG_PATH} to bind: nothing to do.")
        return
    if "account_id" in record:
        if record["account_id"] == account and record.get("region") == region:
            print(f"{OAUTH_CONFIG_PATH} is already bound to account {account}, Region {region}.")
            return
        raise SystemExit(
            f"{OAUTH_CONFIG_PATH} is bound to account {record['account_id']}, Region {record.get('region')}; "
            "it cannot be re-bound to other credentials. Nothing changed."
        )
    if record.get("region") and record["region"] != region:
        raise SystemExit(
            f"{OAUTH_CONFIG_PATH} was written for Region {record['region']}, not {region}. "
            f"Set AWS_REGION={record['region']} and run --bind-current-account again. Nothing changed."
        )
    pending = pending_entry(record)
    if pending:
        record["pending_provider"] = pending
    record.update(account_id=account, region=region)
    save_record(record)
    print(f"Bound {OAUTH_CONFIG_PATH} to account {account}, Region {region}.")
    print(
        f"  Treated as created by this sample (deleted by --cleanup): {', '.join(record.get('created_providers', [])) or 'none'}"
    )
    if pending:
        print(reconcile_message(pending))


def reconcile(cp_client, record: dict, account: str, region: str, choice=None) -> None:
    """Show the pending provider's state; with choice "adopt" or "discard", resolve the marker."""
    check_binding(record, account, region)
    pending = pending_entry(record)
    if not pending:
        print("No pending provider to reconcile.")
        return
    name, started_at = pending["name"], pending["started_at"]
    try:
        provider = cp_client.get_oauth2_credential_provider(name=name)
    except cp_client.exceptions.ResourceNotFoundException:
        provider = None
    if provider is None:
        print(f"{name} does not exist in account {account}, Region {region}: nothing was created.")
    else:
        created_time = provider["createdTime"]
        print(
            f"{name} exists: created {created_time.isoformat()}; setup started creating it {started_at or 'at an unknown time'}."
        )
    if choice is None:
        print(reconcile_message(pending))
        return
    if choice == "discard":
        record.pop("pending_provider", None)
        save_record(record)
        print(f"Discarded the marker. {name} is left alone and --cleanup will not delete it.")
        return
    # choice == "adopt"
    if provider is None:
        raise SystemExit(f"{name} does not exist, so there is nothing to adopt. Use --discard-pending.")
    if started_at:
        started = datetime.fromisoformat(started_at)
        if created_time < started - CLOCK_SKEW:
            raise SystemExit(
                f"{name} was created before this sample started creating it, so it is not this sample's.\n"
                "Not adopted. Use --discard-pending to leave it alone."
            )
    else:
        print("WARNING: the marker has no timestamp (older record), so the creation time cannot be compared.")
    created = record.setdefault("created_providers", [])
    if name not in created:
        created.append(name)
    record.setdefault("created_receipts", {})[name] = {
        "arn": provider.get("credentialProviderArn"),
        "confirmed_at": utc_now(),
        "adopted": True,
    }
    if name in record.get("reused_providers", []):
        record["reused_providers"].remove(name)
    record.pop("pending_provider", None)
    save_record(record)
    print(f"Adopted {name}: it is recorded as created by this sample, and --cleanup will delete it.")


def nothing_recorded(record: dict) -> bool:
    """True (and says so) when the record lists no created or pending providers, so cleanup has nothing to do."""
    if "created_providers" in record or pending_entry(record):
        return False
    print(f"{OAUTH_CONFIG_PATH} has no record of created providers: nothing deleted.")
    print("Delete any providers you created by hand with:")
    print("  aws bedrock-agentcore-control delete-oauth2-credential-provider --name <name>")
    return True


def cleanup(cp_client, account: str, region: str) -> list:
    """Delete only the providers whose create this sample confirmed, in the record's account and Region."""
    config = load_saved_record()
    if nothing_recorded(config):
        return []
    check_binding(config, account, region)
    pending = pending_entry(config)
    names = list(config.get("created_providers", []))
    if not names:
        print("This sample created no credential providers: nothing deleted.")
    deleted = []
    for name in names:
        try:
            cp_client.delete_oauth2_credential_provider(name=name)
            print(f"Deleted credential provider: {name}")
        except cp_client.exceptions.ResourceNotFoundException:
            print(f"Credential provider {name} was already gone.")
        deleted.append(name)
        config["created_providers"].remove(name)
        config.get("created_receipts", {}).pop(name, None)
        save_record(config)
    reused = config.get("reused_providers", [])
    if reused:
        print(f"Left in place (existed before this sample ran): {', '.join(reused)}")
    if pending:
        print(f"\nNot deleted: {pending['name']}.")
        print(reconcile_message(pending))
    return deleted


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create (or, with --cleanup, delete) the sample's providers.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--cleanup",
        action="store_true",
        help="delete only the providers oauth_config.json records as created by this sample",
    )
    mode.add_argument(
        "--reconcile",
        action="store_true",
        help="show the provider an interrupted setup run may have created (with --adopt-pending or --discard-pending, resolve it)",
    )
    mode.add_argument(
        "--bind-current-account",
        action="store_true",
        help="bind an oauth_config.json written by an older version of this script to the current account and Region",
    )
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--adopt-pending", action="store_true", help="with --reconcile: the provider is this sample's")
    choice.add_argument(
        "--discard-pending", action="store_true", help="with --reconcile: leave it alone, drop the marker"
    )
    args = parser.parse_args(argv)
    if (args.adopt_pending or args.discard_pending) and not args.reconcile:
        parser.error("--adopt-pending and --discard-pending need --reconcile")

    session = Session()
    region = session.region_name
    if not region:
        raise SystemExit("No AWS Region is set. Set AWS_REGION (or a Region in your AWS profile) and run again.")
    record = load_saved_record()

    if args.cleanup:
        if nothing_recorded(record):  # no AWS calls at all
            return
        account = current_account(session, region)
        cleanup(session.client("bedrock-agentcore-control", region_name=region), account, region)
        if pending_entry(load_saved_record()):
            raise SystemExit(1)
        return
    account = current_account(session, region)
    if args.bind_current_account:
        bind_current_account(record, account, region)
        return
    if args.reconcile:
        chosen = "adopt" if args.adopt_pending else "discard" if args.discard_pending else None
        reconcile(session.client("bedrock-agentcore-control", region_name=region), record, account, region, chosen)
        return

    # Setup. The record is bound to the account and Region at its first write, and a resumed run
    # must match them. A provider counts as created by this sample only once its create call has
    # returned; the provider being created is saved as pending_provider first, and a run that stops
    # before the result is saved leaves that marker for an explicit --reconcile.
    if record:
        check_binding(record, account, region)
        pending = pending_entry(record)
        if pending:
            raise SystemExit(f"Not resuming setup: nothing was created.\n{reconcile_message(pending)}")
    created = list(record.get("created_providers", []))
    receipts = dict(record.get("created_receipts", {}))
    reused = [n for n in record.get("reused_providers", []) if n not in created]
    record.update(
        account_id=account, region=region, created_providers=created, created_receipts=receipts, reused_providers=reused
    )
    identity_client = IdentityClient(region=region)

    steps = [
        ("m2m", "M2MProvider", "M2M Credential Provider (Cognito client credentials)", create_m2m_provider, None),
        ("github_3lo", "GitHub3LOProvider", "GitHub 3LO Credential Provider", create_github_3lo_provider, "github"),
        ("google_3lo", "Google3LOProvider", "Google 3LO Credential Provider", create_google_3lo_provider, "google"),
    ]
    results = {}
    for key, name, title, create, url_prefix in steps:
        print(f"\n=== {title} ===")
        record["pending_provider"] = {"name": name, "started_at": utc_now()}
        save_record(record)
        try:
            result = results[key] = create(identity_client)
        except ClientError:
            # The service answered with an error, so nothing was created. Any other exit (Ctrl-C,
            # timeout, no credentials, no connection) leaves pending_provider for --reconcile.
            del record["pending_provider"]
            save_record(record)
            raise
        if result.get("created"):
            if name not in created:
                created.append(name)
            receipts[name] = {"arn": result.get("arn"), "confirmed_at": utc_now()}
            if name in reused:
                reused.remove(name)
        elif result.get("created") is False and name not in created and name not in reused:
            # Already existed and this sample has no receipt for it: someone else's, never deleted.
            reused.append(name)
        del record["pending_provider"]
        record[f"{key}_provider_name"] = name
        if url_prefix:
            record[f"{url_prefix}_callback_url"] = result.get("callback_url", "")
        save_record(record)

    print(f"\nOAuth provider configuration saved to {OAUTH_CONFIG_PATH} (account {account}, Region {region})")
    print(f"  Created by this sample (deleted by --cleanup): {', '.join(created) or 'none'}")
    if reused:
        print(f"  Reused, left alone by --cleanup: {', '.join(reused)}")

    github_url = results["github_3lo"].get("callback_url")
    google_url = results["google_3lo"].get("callback_url")
    if github_url or google_url:
        print("\n=== Action Required: Register Callback URLs ===")
        if github_url:
            print("GitHub OAuth App -> Authorization callback URL:")
            print(f"  {github_url}")
        if google_url:
            print("Google Cloud Console -> Authorised redirect URIs:")
            print(f"  {google_url}")


if __name__ == "__main__":
    main()
