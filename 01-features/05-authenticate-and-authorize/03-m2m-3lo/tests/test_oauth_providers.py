"""
Offline tests: setup_oauth_providers.py keeps a journal (oauth_config.json) of the
credential providers it created, bound to the AWS account and Region that ran it.
`--cleanup` deletes only confirmed creates, and only in that account and Region; a
provider whose create was interrupted stays pending until an explicit `--reconcile`.

The AgentCore SDK's IdentityClient and STS are replaced by fakes, and the control
client is a real boto3 client wrapped in botocore's Stubber, so any unexpected delete
(or get) call fails the test. No AWS credentials needed. Run from the 03-m2m-3lo/ directory:
    python -m unittest discover -s tests -v
"""

import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError
from botocore.stub import Stubber

SAMPLE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SAMPLE_DIR))

# setup_oauth_providers imports bedrock_agentcore at module load; stub it so the tests need only boto3.
_identity = types.ModuleType("bedrock_agentcore.services.identity")
_identity.IdentityClient = object
for _name, _module in {
    "bedrock_agentcore": types.ModuleType("bedrock_agentcore"),
    "bedrock_agentcore.services": types.ModuleType("bedrock_agentcore.services"),
    "bedrock_agentcore.services.identity": _identity,
}.items():
    sys.modules.setdefault(_name, _module)

import setup_oauth_providers

ALL = ["M2MProvider", "GitHub3LOProvider", "Google3LOProvider"]
ACCOUNT = "111122223333"  # documentation-style placeholder account IDs
OTHER_ACCOUNT = "444455556666"
REGION = "us-east-1"
UTC = timezone.utc  # noqa: UP017 (datetime.UTC needs Python 3.11; the sample supports 3.10)


def arn(name, account=ACCOUNT, region=REGION):
    return f"arn:aws:bedrock-agentcore:{region}:{account}:token-vault/default/oauth2credentialprovider/{name}"


class AlreadyExists(Exception):
    """Stands in for the service's ConflictException ("... already exists")."""


class FakeIdentityClient:
    """Creates providers, except those in `existing` ("already exists") and `failing` (raise that error)."""

    def __init__(self, existing, failing=(), error=None, account=ACCOUNT, region=REGION):
        self.existing = set(existing)
        self.failing = set(failing)
        self.error = error
        self.account, self.region = account, region
        self.attempts = []  # every create call, successful or not
        self.created = []
        self.cp_client = mock.Mock()
        self.cp_client.get_oauth2_credential_provider.side_effect = lambda name: {
            "callbackUrl": f"https://example.invalid/{name}"
        }

    def create_oauth2_credential_provider(self, req):
        self.attempts.append(req["name"])
        if req["name"] in self.failing:
            raise self.error or ClientError(
                {"Error": {"Code": "ValidationException", "Message": "bad"}}, "CreateOauth2CredentialProvider"
            )
        if req["name"] in self.existing:
            raise AlreadyExists(f"Credential provider {req['name']} already exists")
        self.created.append(req["name"])
        return {
            "name": req["name"],
            "credentialProviderArn": arn(req["name"], self.account, self.region),
            "callbackUrl": f"https://example.invalid/{req['name']}",
        }


class OAuthProviderRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, cwd)
        with open("cognito_config.json", "w") as f:
            json.dump(
                {
                    "m2m_client_id": "id",
                    "m2m_client_secret": "not-a-secret",
                    "m2m_token_endpoint": "https://example.invalid/token",
                    "region": REGION,
                    "pool_id": "us-east-1_example",
                },
                f,
            )
        env = {k: "placeholder" for k in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET")}
        env.update({k: "placeholder" for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")})
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):  # keep boto3 off any local profile
            os.environ.pop(var, None)

    # --- helpers -------------------------------------------------------------------------

    @staticmethod
    def session(account=ACCOUNT, region=REGION, control_client=None):
        """A fake boto3 Session: STS reports `account`; the control client is `control_client`."""
        sts = mock.Mock()
        sts.get_caller_identity.return_value = {"Account": account}
        session = mock.Mock(region_name=region)
        session.client.side_effect = lambda service, region_name=None: sts if service == "sts" else control_client
        session.sts = sts
        return session

    @staticmethod
    def control_client(region=REGION):
        return boto3.client(
            "bedrock-agentcore-control",
            region_name=region,
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        )

    def record(self):
        try:
            with open("oauth_config.json") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def write_record(self, record):
        with open("oauth_config.json", "w") as f:
            json.dump(record, f)

    def run_main(self, argv, session):
        """Run main(argv); return (stdout, SystemExit message or code, or None)."""
        out = io.StringIO()
        exit_value = None
        with mock.patch.object(setup_oauth_providers, "Session", return_value=session), redirect_stdout(out):
            try:
                setup_oauth_providers.main(argv)
            except SystemExit as e:
                exit_value = e.code
        return out.getvalue(), exit_value

    def setup_run(self, existing=(), failing=(), error=None, raises=None, account=ACCOUNT, region=REGION):
        """Run setup; with `raises`, expect it to stop with that exception. Returns (fake, record, exit)."""
        fake = FakeIdentityClient(existing, failing, error, account, region)
        with mock.patch.object(setup_oauth_providers, "IdentityClient", return_value=fake):
            if raises:
                with self.assertRaises(raises):
                    self.run_main([], self.session(account, region))
                exit_value = None
            else:
                _, exit_value = self.run_main([], self.session(account, region))
        return fake, self.record(), exit_value

    def stubbed_run(self, argv, expected_deletes=(), gets=(), account=ACCOUNT, region=REGION):
        """Run main(argv) with a control client that accepts exactly `gets` then `expected_deletes`."""
        client = self.control_client(region)
        stubber = Stubber(client)
        for name, created_time in gets:
            if created_time is None:
                stubber.add_client_error(
                    "get_oauth2_credential_provider", "ResourceNotFoundException", expected_params={"name": name}
                )
            else:
                stubber.add_response(
                    "get_oauth2_credential_provider",
                    {
                        "clientSecretArn": {"secretArn": "arn:aws:secretsmanager:us-east-1:111122223333:secret:x"},
                        "name": name,
                        "credentialProviderArn": arn(name, account, region),
                        "credentialProviderVendor": "GithubOauth2",
                        "oauth2ProviderConfigOutput": {
                            "githubOauth2ProviderConfig": {
                                "oauthDiscovery": {"discoveryUrl": "https://example.invalid"}
                            }
                        },
                        "createdTime": created_time,
                        "lastUpdatedTime": created_time,
                    },
                    {"name": name},
                )
        for name in expected_deletes:
            stubber.add_response("delete_oauth2_credential_provider", {}, {"name": name})
        with stubber:
            out, exit_value = self.run_main(argv, self.session(account, region, client))
            stubber.assert_no_pending_responses()
        return out, exit_value

    def cleanup_run(self, expected_deletes, **kwargs):
        return self.stubbed_run(["--cleanup"], expected_deletes, **kwargs)

    def pending_record(self, name, started_at, **extra):
        record = {
            "account_id": ACCOUNT,
            "region": REGION,
            "created_providers": [],
            "created_receipts": {},
            "reused_providers": [],
            "pending_provider": {"name": name, "started_at": started_at.isoformat(timespec="seconds")},
        }
        record.update(extra)
        self.write_record(record)

    # --- confirmed creates ------------------------------------------------------------------

    def test_all_created(self):
        fake, record, _ = self.setup_run()
        self.assertEqual(fake.created, ALL)
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.assertEqual((record["account_id"], record["region"]), (ACCOUNT, REGION))
        self.assertEqual({n: r["arn"] for n, r in record["created_receipts"].items()}, {n: arn(n) for n in ALL})
        self.assertNotIn("pending_provider", record)
        # (d) same account and Region: the confirmed creates are deleted.
        self.cleanup_run(ALL)
        self.assertEqual(self.record()["created_providers"], [])
        self.assertEqual(self.record()["created_receipts"], {})
        self.cleanup_run([])  # a second cleanup deletes nothing

    def test_one_reused_is_left_alone(self):
        _, record, _ = self.setup_run(existing=["GitHub3LOProvider"])
        self.assertEqual(record["created_providers"], ["M2MProvider", "Google3LOProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        self.assertNotIn("GitHub3LOProvider", record["created_receipts"])
        self.assertEqual(record["github_callback_url"], "https://example.invalid/GitHub3LOProvider")
        out, _ = self.cleanup_run(["M2MProvider", "Google3LOProvider"])
        self.assertIn("Left in place (existed before this sample ran): GitHub3LOProvider", out)

    def test_none_created(self):
        os.remove("cognito_config.json")  # M2M skipped
        _, record, _ = self.setup_run(existing=["GitHub3LOProvider", "Google3LOProvider"])
        self.assertEqual(record["created_providers"], [])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider", "Google3LOProvider"])
        out, _ = self.cleanup_run([])
        self.assertIn("nothing deleted", out)

    def test_rerun_keeps_providers_created_by_earlier_run(self):
        self.setup_run()
        # Second run, same account and Region: all three exist; they are still the sample's own.
        _, record, _ = self.setup_run(existing=ALL)
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.cleanup_run(ALL)

    def test_missing_record_deletes_nothing(self):
        session = self.session()
        out, _ = self.run_main(["--cleanup"], session)
        self.assertIn("no record of created providers: nothing deleted", out)
        self.write_record({"m2m_provider_name": "M2MProvider"})  # an older file without the record
        out, _ = self.run_main(["--cleanup"], session)
        self.assertIn("no record of created providers: nothing deleted", out)
        session.client.assert_not_called()  # no AWS calls at all

    def test_already_deleted_provider_is_not_an_error(self):
        self.setup_run(existing=["M2MProvider", "GitHub3LOProvider"])
        client = self.control_client()
        stubber = Stubber(client)
        stubber.add_client_error(
            "delete_oauth2_credential_provider",
            "ResourceNotFoundException",
            expected_params={"name": "Google3LOProvider"},
        )
        with stubber, redirect_stdout(io.StringIO()):
            self.assertEqual(setup_oauth_providers.cleanup(client, ACCOUNT, REGION), ["Google3LOProvider"])

    def test_partial_run_records_what_it_created(self):
        # M2M is created, then the GitHub call is rejected: M2M must already be on disk as created.
        _, record, _ = self.setup_run(failing=["GitHub3LOProvider"], raises=ClientError)
        self.assertEqual(record["created_providers"], ["M2MProvider"])
        self.assertNotIn("pending_provider", record)  # the service refused, so nothing to reconcile
        # The retry finds M2M existing and keeps it as the sample's own (it has a receipt).
        _, record, _ = self.setup_run(existing=["M2MProvider"])
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.cleanup_run(ALL)

    def test_reused_github_stays_reused_after_partial_run(self):
        _, record, _ = self.setup_run(existing=["GitHub3LOProvider"], failing=["Google3LOProvider"], raises=ClientError)
        self.assertEqual(record["created_providers"], ["M2MProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        _, record, _ = self.setup_run(existing=["M2MProvider", "GitHub3LOProvider"])
        self.assertEqual(record["created_providers"], ["M2MProvider", "Google3LOProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        self.cleanup_run(["M2MProvider", "Google3LOProvider"])

    # --- pending (unconfirmed) creates --------------------------------------------------------

    @staticmethod
    def _crash_on(n):
        """A save_record stand-in that raises KeyboardInterrupt on its n-th call, as if the user hit Ctrl-C."""
        real_save = setup_oauth_providers.save_record
        calls = []

        def save(record):
            calls.append(record)
            if len(calls) == n:
                raise KeyboardInterrupt
            real_save(record)

        return save

    def test_crash_between_create_and_save_leaves_pending_not_deleted(self):
        # 1st save marks M2M pending; the 2nd, which would confirm it, never happens.
        with mock.patch.object(setup_oauth_providers, "save_record", side_effect=self._crash_on(2)):
            fake, record, _ = self.setup_run(raises=KeyboardInterrupt)
        self.assertEqual(fake.created, ["M2MProvider"])
        self.assertEqual(record["pending_provider"]["name"], "M2MProvider")
        self.assertEqual(record["created_providers"], [])
        self.assertEqual(sorted(os.listdir(".")), ["cognito_config.json", "oauth_config.json"])  # no temp files
        # --cleanup straight after the crash does NOT delete the pending provider; it says how to reconcile.
        out, exit_value = self.cleanup_run([])
        self.assertIn("may or may not have been created by this sample", out)
        self.assertIn("--reconcile", out)
        self.assertEqual(exit_value, 1)
        self.assertEqual(self.record()["pending_provider"]["name"], "M2MProvider")

    def test_retry_after_crash_stops_for_reconcile_then_adopt(self):
        with mock.patch.object(setup_oauth_providers, "save_record", side_effect=self._crash_on(2)):
            self.setup_run(raises=KeyboardInterrupt)
        before = self.record()
        fake, record, exit_value = self.setup_run(existing=["M2MProvider"])
        self.assertEqual(fake.attempts, [])  # stopped before any create call; no auto-adoption
        self.assertIn("--reconcile", exit_value)
        self.assertEqual(record, before)
        # The provider was created after the marker was written, so adopting it is allowed.
        created_time = datetime.fromisoformat(before["pending_provider"]["started_at"]) + timedelta(seconds=1)
        out, _ = self.stubbed_run(["--reconcile", "--adopt-pending"], gets=[("M2MProvider", created_time)])
        self.assertIn("Adopted M2MProvider", out)
        self.assertEqual(self.record()["created_providers"], ["M2MProvider"])
        self.assertNotIn("pending_provider", self.record())
        self.cleanup_run(["M2MProvider"])

    def test_a_pending_marker_for_preexisting_provider_is_never_deleted(self):
        # (a) The marker was saved, then the run stopped before the request was sent;
        # GitHub3LOProvider already existed (someone else's). Cleanup must make ZERO delete calls.
        self.pending_record("GitHub3LOProvider", datetime.now(UTC))
        out, exit_value = self.cleanup_run([])
        self.assertIn("Not deleted: GitHub3LOProvider", out)
        self.assertIn("may or may not have been created by this sample, so it is not deleted", out)
        self.assertEqual(exit_value, 1)
        # Same with the string-form marker an older version of this script wrote.
        self.pending_record("GitHub3LOProvider", datetime.now(UTC), pending_provider="GitHub3LOProvider")
        self.cleanup_run([])

    def test_g_create_fails_before_request_is_sent(self):
        for error in (NoCredentialsError(), EndpointConnectionError(endpoint_url="https://example.invalid")):
            with self.subTest(error=type(error).__name__):
                if os.path.exists("oauth_config.json"):
                    os.remove("oauth_config.json")
                _, record, _ = self.setup_run(failing=["GitHub3LOProvider"], error=error, raises=type(error))
                self.assertEqual(record["created_providers"], ["M2MProvider"])
                self.assertEqual(record["pending_provider"]["name"], "GitHub3LOProvider")
                # A retry stops for reconciliation before any create call.
                fake, _, exit_value = self.setup_run()
                self.assertEqual(fake.attempts, [])
                self.assertIn("--reconcile", exit_value)
                # Cleanup deletes the confirmed M2M create only; the pending GitHub entry stays.
                out, exit_value = self.cleanup_run(["M2MProvider"])
                self.assertIn("Not deleted: GitHub3LOProvider", out)
                self.assertEqual(exit_value, 1)
                self.assertEqual(self.record()["pending_provider"]["name"], "GitHub3LOProvider")

    # --- (e) reconcile ---------------------------------------------------------------------------

    def test_e_reconcile_show_changes_nothing(self):
        started = datetime.now(UTC).replace(microsecond=0)
        self.pending_record("GitHub3LOProvider", started)
        before = self.record()
        out, _ = self.stubbed_run(["--reconcile"], gets=[("GitHub3LOProvider", started - timedelta(days=30))])
        self.assertIn("GitHub3LOProvider exists: created", out)
        self.assertIn("--adopt-pending", out)
        self.assertEqual(self.record(), before)

    def test_e_reconcile_discard_leaves_provider_alone(self):
        started = datetime.now(UTC).replace(microsecond=0)
        self.pending_record("GitHub3LOProvider", started)
        out, _ = self.stubbed_run(
            ["--reconcile", "--discard-pending"], gets=[("GitHub3LOProvider", started - timedelta(days=30))]
        )
        self.assertIn("Discarded the marker", out)
        self.assertNotIn("pending_provider", self.record())
        self.assertEqual(self.record()["created_providers"], [])
        self.cleanup_run([])  # nothing to delete
        # A provider that does not exist can be discarded too.
        self.pending_record("Google3LOProvider", started)
        self.stubbed_run(["--reconcile", "--discard-pending"], gets=[("Google3LOProvider", None)])
        self.assertNotIn("pending_provider", self.record())

    def test_e_reconcile_refuses_to_adopt_older_or_missing_provider(self):
        started = datetime.now(UTC).replace(microsecond=0)
        self.pending_record("GitHub3LOProvider", started)
        before = self.record()
        _, exit_value = self.stubbed_run(
            ["--reconcile", "--adopt-pending"], gets=[("GitHub3LOProvider", started - timedelta(days=30))]
        )
        self.assertIn("created before this sample started creating it", exit_value)
        self.assertEqual(self.record(), before)
        _, exit_value = self.stubbed_run(["--reconcile", "--adopt-pending"], gets=[("GitHub3LOProvider", None)])
        self.assertIn("nothing to adopt", exit_value)
        self.assertEqual(self.record(), before)

    def test_adopt_and_discard_need_reconcile(self):
        for flag in ("--adopt-pending", "--discard-pending"):
            with (
                self.subTest(flag=flag),
                redirect_stdout(io.StringIO()),
                mock.patch("sys.stderr", io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                setup_oauth_providers.main(["--cleanup", flag])

    # --- (b)(c) account and Region binding ----------------------------------------------------

    def test_b_different_account_zero_deletes_and_zero_creates(self):
        self.setup_run(failing=["Google3LOProvider"], raises=ClientError)  # M2M and GitHub confirmed
        before = self.record()
        _, exit_value = self.cleanup_run([], account=OTHER_ACCOUNT)
        self.assertIn(f"written for account {ACCOUNT}", exit_value)
        self.assertIn("Nothing was created or deleted", exit_value)
        fake, _, exit_value = self.setup_run(account=OTHER_ACCOUNT)
        self.assertEqual(fake.attempts, [])
        self.assertIn(f"written for account {ACCOUNT}", exit_value)
        _, exit_value = self.stubbed_run(["--reconcile", "--discard-pending"], account=OTHER_ACCOUNT)
        self.assertIn(f"written for account {ACCOUNT}", exit_value)
        _, exit_value = self.stubbed_run(["--bind-current-account"], account=OTHER_ACCOUNT)
        self.assertIn("cannot be re-bound", exit_value)
        self.assertEqual(self.record(), before)

    def test_c_region_mismatch_zero_calls(self):
        self.setup_run()
        before = self.record()
        _, exit_value = self.cleanup_run([], region="us-west-2")
        self.assertIn(f"Region {REGION}", exit_value)
        fake, _, exit_value = self.setup_run(region="us-west-2")
        self.assertEqual(fake.attempts, [])
        self.assertIn("Nothing was created or deleted", exit_value)
        self.assertEqual(self.record(), before)

    def test_receipt_arn_for_another_account_is_refused(self):
        self.setup_run()
        record = self.record()
        record["created_receipts"]["M2MProvider"]["arn"] = arn("M2MProvider", OTHER_ACCOUNT)
        self.write_record(record)
        _, exit_value = self.cleanup_run([])
        self.assertIn("is inconsistent. Nothing was deleted", exit_value)

    # --- (f) records from the previous version (no account) ------------------------------------

    def test_f_legacy_record_is_refused_until_bound(self):
        legacy = {
            "region": REGION,
            "created_providers": ["M2MProvider"],
            "reused_providers": ["Google3LOProvider"],
            "pending_provider": "GitHub3LOProvider",
            "m2m_provider_name": "M2MProvider",
        }
        self.write_record(legacy)
        _, exit_value = self.cleanup_run([])
        self.assertIn("--bind-current-account", exit_value)
        fake, _, exit_value = self.setup_run()
        self.assertEqual(fake.attempts, [])
        self.assertIn("--bind-current-account", exit_value)
        _, exit_value = self.stubbed_run(["--reconcile", "--discard-pending"])
        self.assertIn("--bind-current-account", exit_value)
        self.assertEqual(self.record(), legacy)
        # Binding from another Region is refused.
        _, exit_value = self.stubbed_run(["--bind-current-account"], region="us-west-2")
        self.assertIn(f"Set AWS_REGION={REGION}", exit_value)
        self.assertEqual(self.record(), legacy)
        # Explicit bind: the confirmed list is kept; the old pending marker still needs --reconcile.
        out, _ = self.stubbed_run(["--bind-current-account"])
        self.assertIn(f"Bound oauth_config.json to account {ACCOUNT}, Region {REGION}", out)
        self.assertEqual(self.record()["account_id"], ACCOUNT)
        self.assertEqual(self.record()["pending_provider"], {"name": "GitHub3LOProvider", "started_at": None})
        out, exit_value = self.cleanup_run(["M2MProvider"])
        self.assertIn("Not deleted: GitHub3LOProvider", out)
        self.assertEqual(exit_value, 1)

    def test_record_holds_no_secrets(self):
        self.setup_run()
        with open("oauth_config.json") as f:
            text = f.read()
        for value in ("not-a-secret", "placeholder", '"id"'):
            self.assertNotIn(value, text)
        record = json.loads(text)
        self.assertEqual(
            set(record),
            {
                "account_id",
                "region",
                "created_providers",
                "created_receipts",
                "reused_providers",
                "m2m_provider_name",
                "github_3lo_provider_name",
                "github_callback_url",
                "google_3lo_provider_name",
                "google_callback_url",
            },
        )
        for receipt in record["created_receipts"].values():
            self.assertEqual(set(receipt), {"arn", "confirmed_at"})


if __name__ == "__main__":
    unittest.main()
