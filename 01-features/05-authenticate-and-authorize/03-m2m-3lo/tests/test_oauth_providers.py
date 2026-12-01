"""
Offline tests: setup_oauth_providers.py records which credential providers it
created (vs. reused because they already existed), and `--cleanup` deletes only
the created ones.

The AgentCore SDK's IdentityClient is replaced by a fake, and the cleanup client
is a real boto3 client wrapped in botocore's Stubber, so any unexpected delete
call fails the test. No AWS credentials needed. Run from the 03-m2m-3lo/ directory:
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
from pathlib import Path
from unittest import mock

import boto3
from botocore.exceptions import ClientError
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


class AlreadyExists(Exception):
    """Stands in for the service's ConflictException ("... already exists")."""


class FakeIdentityClient:
    """Creates providers, except those in `existing`, which raise "already exists" like the service."""

    def __init__(self, existing, failing=()):
        self.existing = set(existing)
        self.failing = set(failing)
        self.created = []
        self.cp_client = mock.Mock()
        self.cp_client.get_oauth2_credential_provider.side_effect = lambda name: {
            "callbackUrl": f"https://example.invalid/{name}"
        }

    def create_oauth2_credential_provider(self, req):
        if req["name"] in self.failing:
            raise ClientError(
                {"Error": {"Code": "ValidationException", "Message": "bad"}}, "CreateOauth2CredentialProvider"
            )
        if req["name"] in self.existing:
            raise AlreadyExists(f"Credential provider {req['name']} already exists")
        self.created.append(req["name"])
        return {"name": req["name"], "callbackUrl": f"https://example.invalid/{req['name']}"}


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
                    "region": "us-east-1",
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

    def setup_run(self, existing=(), failing=(), raises=None):
        """Run setup; with `raises`, expect it to stop with that exception and return the record left on disk."""
        fake = FakeIdentityClient(existing, failing)
        session = mock.Mock(region_name="us-east-1")
        with (
            mock.patch.object(setup_oauth_providers, "Session", return_value=session),
            mock.patch.object(setup_oauth_providers, "IdentityClient", return_value=fake),
            redirect_stdout(io.StringIO()),
        ):
            if raises:
                with self.assertRaises(raises):
                    setup_oauth_providers.main([])
            else:
                setup_oauth_providers.main([])
        with open("oauth_config.json") as f:
            return fake, json.load(f)

    def cleanup_run(self, expected_deletes):
        """Run --cleanup with a stubbed control client that accepts exactly `expected_deletes`."""
        client = boto3.client(
            "bedrock-agentcore-control",
            region_name="us-east-1",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        )
        stubber = Stubber(client)
        for name in expected_deletes:
            stubber.add_response("delete_oauth2_credential_provider", {}, {"name": name})
        session = mock.Mock(region_name="us-east-1")
        session.client.return_value = client
        out = io.StringIO()
        with stubber, mock.patch.object(setup_oauth_providers, "Session", return_value=session), redirect_stdout(out):
            setup_oauth_providers.main(["--cleanup"])
            stubber.assert_no_pending_responses()
        return out.getvalue()

    def test_all_created(self):
        fake, record = self.setup_run()
        self.assertEqual(fake.created, ALL)
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.cleanup_run(ALL)
        with open("oauth_config.json") as f:
            self.assertEqual(json.load(f)["created_providers"], [])
        self.cleanup_run([])  # a second cleanup deletes nothing

    def test_one_reused_is_left_alone(self):
        _, record = self.setup_run(existing=["GitHub3LOProvider"])
        self.assertEqual(record["created_providers"], ["M2MProvider", "Google3LOProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        self.assertEqual(record["github_callback_url"], "https://example.invalid/GitHub3LOProvider")
        out = self.cleanup_run(["M2MProvider", "Google3LOProvider"])
        self.assertIn("Left in place (existed before this sample ran): GitHub3LOProvider", out)

    def test_none_created(self):
        os.remove("cognito_config.json")  # M2M skipped
        _, record = self.setup_run(existing=["GitHub3LOProvider", "Google3LOProvider"])
        self.assertEqual(record["created_providers"], [])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider", "Google3LOProvider"])
        out = self.cleanup_run([])
        self.assertIn("nothing deleted", out)

    def test_rerun_keeps_providers_created_by_earlier_run(self):
        self.setup_run()
        # Second run: everything now exists, so it reuses all three; they are still the sample's own.
        _, record = self.setup_run(existing=ALL)
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.cleanup_run(ALL)

    def test_missing_record_deletes_nothing(self):
        out = self.cleanup_run([])
        self.assertIn("no record of created providers: nothing deleted", out)
        with open("oauth_config.json", "w") as f:
            json.dump({"m2m_provider_name": "M2MProvider"}, f)  # an older file without the record
        out = self.cleanup_run([])
        self.assertIn("no record of created providers: nothing deleted", out)

    def test_already_deleted_provider_is_not_an_error(self):
        self.setup_run(existing=["M2MProvider", "GitHub3LOProvider"])
        client = boto3.client(
            "bedrock-agentcore-control",
            region_name="us-east-1",
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        )
        stubber = Stubber(client)
        stubber.add_client_error(
            "delete_oauth2_credential_provider",
            "ResourceNotFoundException",
            expected_params={"name": "Google3LOProvider"},
        )
        with stubber, redirect_stdout(io.StringIO()):
            self.assertEqual(setup_oauth_providers.cleanup(client), ["Google3LOProvider"])

    def test_partial_run_records_what_it_created(self):
        # M2M is created, then the GitHub call fails: M2M must already be on disk as created.
        _, record = self.setup_run(failing=["GitHub3LOProvider"], raises=ClientError)
        self.assertEqual(record["created_providers"], ["M2MProvider"])
        self.assertNotIn("pending_provider", record)  # the service refused, so nothing to reconcile
        # The retry finds M2M existing and keeps it as the sample's own.
        _, record = self.setup_run(existing=["M2MProvider"])
        self.assertEqual(record["created_providers"], ALL)
        self.assertEqual(record["reused_providers"], [])
        self.cleanup_run(ALL)

    def test_reused_github_stays_reused_after_partial_run(self):
        _, record = self.setup_run(existing=["GitHub3LOProvider"], failing=["Google3LOProvider"], raises=ClientError)
        self.assertEqual(record["created_providers"], ["M2MProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        _, record = self.setup_run(existing=["M2MProvider", "GitHub3LOProvider"])
        self.assertEqual(record["created_providers"], ["M2MProvider", "Google3LOProvider"])
        self.assertEqual(record["reused_providers"], ["GitHub3LOProvider"])
        self.cleanup_run(["M2MProvider", "Google3LOProvider"])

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

    def test_crash_between_create_and_save_loses_nothing(self):
        # 1st save marks M2M pending; the 2nd, which would record it as created, never happens.
        with mock.patch.object(setup_oauth_providers, "save_record", side_effect=self._crash_on(2)):
            fake, record = self.setup_run(raises=KeyboardInterrupt)
        self.assertEqual(fake.created, ["M2MProvider"])
        self.assertEqual(record["pending_provider"], "M2MProvider")
        self.assertEqual(sorted(os.listdir(".")), ["cognito_config.json", "oauth_config.json"])  # no temp files
        # --cleanup straight after the crash deletes the pending provider too.
        self.cleanup_run(["M2MProvider"])

    def test_retry_after_crash_reconciles_pending_provider(self):
        with mock.patch.object(setup_oauth_providers, "save_record", side_effect=self._crash_on(2)):
            self.setup_run(raises=KeyboardInterrupt)
        _, record = self.setup_run(existing=["M2MProvider"])
        self.assertNotIn("pending_provider", record)
        self.assertEqual(record["created_providers"], ALL)
        self.cleanup_run(ALL)

    def test_record_holds_no_secrets(self):
        self.setup_run()
        with open("oauth_config.json") as f:
            text = f.read()
        for value in ("not-a-secret", "placeholder", '"id"'):
            self.assertNotIn(value, text)
        self.assertEqual(
            set(json.loads(text)),
            {
                "region",
                "created_providers",
                "reused_providers",
                "m2m_provider_name",
                "github_3lo_provider_name",
                "github_callback_url",
                "google_3lo_provider_name",
                "google_callback_url",
            },
        )


if __name__ == "__main__":
    unittest.main()
