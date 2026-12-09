"""
Offline tests: the post-deploy and invoke helpers act only on runtime MyAgent in
project M2MAuthDemo, and configure_inbound_auth.py makes no AWS call (IAM or
otherwise) unless exactly one deployed runtime matches.

`agentcore status --json` and boto3 are stubbed; no AWS credentials or CLI needed.
Run from the 03-m2m-3lo/ directory:
    python -m unittest discover -s tests -v
"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SAMPLE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SAMPLE_DIR))

import agentcore_project
import configure_inbound_auth

ARN = "arn:aws:bedrock-agentcore:us-east-1:ACCOUNT:runtime"


def runtime(name: str, runtime_id: str, state: str = "deployed") -> dict:
    row = {"resourceType": "runtime", "name": name, "deploymentState": state}
    if state == "deployed":
        row["arn"] = f"{ARN}/{runtime_id}"
    return row


def status(*resources, project: str = "M2MAuthDemo") -> dict:
    return {"projectName": project, "target": "default", "region": "us-east-1", "resources": list(resources)}


# Another runtime listed first, so "first deployed runtime" would pick the wrong one.
TWO_REVERSED = status(runtime("OtherAgent", "OtherAgent-aaaa"), runtime("MyAgent", "MyAgent-bbbb"))
MISSING = status(runtime("OtherAgent", "OtherAgent-aaaa"))
DUPLICATE = status(runtime("MyAgent", "MyAgent-cccc"), runtime("MyAgent", "MyAgent-dddd"))
NOT_DEPLOYED = status(runtime("OtherAgent", "OtherAgent-aaaa"), runtime("MyAgent", "", state="local-only"))
OTHER_PROJECT = status(runtime("MyAgent", "MyAgent-eeee"), project="SomeOtherDemo")


class SelectRuntimeArnTests(unittest.TestCase):
    def test_picks_named_runtime_not_first(self):
        arn = agentcore_project.select_runtime_arn(TWO_REVERSED, "M2MAuthDemo", "MyAgent")
        self.assertEqual(arn, f"{ARN}/MyAgent-bbbb")

    def test_ignores_non_runtime_resource_with_same_name(self):
        harness = {"resourceType": "harness", "name": "MyAgent", "deploymentState": "deployed", "arn": "x"}
        data = status(harness, runtime("MyAgent", "MyAgent-ffff"))
        self.assertEqual(agentcore_project.select_runtime_arn(data, "M2MAuthDemo", "MyAgent"), f"{ARN}/MyAgent-ffff")

    def test_rejects_missing_duplicate_undeployed_and_other_project(self):
        for name, data in [
            ("missing", MISSING),
            ("duplicate", DUPLICATE),
            ("not deployed", NOT_DEPLOYED),
            ("other project", OTHER_PROJECT),
        ]:
            with self.subTest(name), self.assertRaises(agentcore_project.RuntimeSelectionError):
                agentcore_project.select_runtime_arn(data, "M2MAuthDemo", "MyAgent")

    def test_project_dir_is_the_named_one(self):
        with tempfile.TemporaryDirectory() as base:
            os.makedirs(os.path.join(base, "AAAFirstDemo", "agentcore"))
            os.makedirs(os.path.join(base, "M2MAuthDemo", "agentcore"))
            found = agentcore_project.find_project_dir("M2MAuthDemo", base)
            self.assertEqual(found, os.path.join(base, "M2MAuthDemo"))
            with self.assertRaises(agentcore_project.RuntimeSelectionError):
                agentcore_project.find_project_dir("Missing", base)


class ConfigureInboundAuthTests(unittest.TestCase):
    """configure_inbound_auth.main() against stubbed `agentcore status --json` and boto3."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "M2MAuthDemo", "agentcore"))
        with open(os.path.join(self.tmp.name, "cognito_config.json"), "w") as f:
            json.dump({"region": "us-east-1"}, f)
        cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, cwd)

    def run_main(self, status_json, argv=()):
        completed = mock.Mock(returncode=0, stdout=json.dumps(status_json), stderr="")
        out = io.StringIO()
        with (
            mock.patch.object(agentcore_project, "SAMPLE_DIR", self.tmp.name),
            mock.patch.object(agentcore_project.subprocess, "run", return_value=completed) as run,
            mock.patch.object(configure_inbound_auth, "boto3") as boto3,
            redirect_stdout(out),
        ):
            boto3.client.return_value.get_agent_runtime.return_value = {"roleArn": "arn:aws:iam::ACCOUNT:role/MyRole"}
            boto3.client.return_value.get_token_vault.return_value = {}
            try:
                configure_inbound_auth.main(list(argv))
                code = 0
            except SystemExit as e:
                code = e.code
        return code, boto3, run, out.getvalue()

    def test_two_runtimes_reversed_updates_only_myagent(self):
        code, boto3, run, _ = self.run_main(TWO_REVERSED)
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.kwargs["cwd"], os.path.join(self.tmp.name, "M2MAuthDemo"))
        ctrl = boto3.client.return_value
        ctrl.get_agent_runtime.assert_called_once_with(agentRuntimeId="MyAgent-bbbb")
        ctrl.update_workload_identity.assert_called_once()
        self.assertEqual(ctrl.update_workload_identity.call_args.kwargs["name"], "MyAgent-bbbb")
        self.assertEqual(ctrl.put_role_policy.call_args.kwargs["RoleName"], "MyRole")

    def test_explicit_runtime_argument(self):
        code, boto3, _, _ = self.run_main(TWO_REVERSED, ["--runtime", "OtherAgent"])
        self.assertEqual(code, 0)
        boto3.client.return_value.get_agent_runtime.assert_called_once_with(agentRuntimeId="OtherAgent-aaaa")

    def test_no_unique_match_makes_no_aws_call(self):
        for name, data in [
            ("missing", MISSING),
            ("duplicate", DUPLICATE),
            ("not deployed", NOT_DEPLOYED),
            ("other project", OTHER_PROJECT),
        ]:
            with self.subTest(name):
                code, boto3, _, out = self.run_main(data)
                self.assertEqual(code, 1)
                boto3.client.assert_not_called()  # no IAM, STS or AgentCore client was even created
                self.assertIn("No IAM policies or callback URLs were changed.", out)

    def test_missing_project_dir_makes_no_aws_call(self):
        code, boto3, run, _ = self.run_main(TWO_REVERSED, ["--project", "NotCreatedDemo"])
        self.assertEqual(code, 1)
        run.assert_not_called()
        boto3.client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
