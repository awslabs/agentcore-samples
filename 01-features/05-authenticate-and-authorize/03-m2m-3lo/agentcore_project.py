"""
Shared lookup of this sample's deployed runtime (AgentCore CLI v1).

configure_inbound_auth.py, invoke.py and streamlit_app.py all act on one runtime:
logical runtime `MyAgent` in the CLI project `M2MAuthDemo` (Steps 3 and 5 of the
README). They select it by name rather than taking the first project directory
or the first deployed runtime, so a workspace holding other projects or runtimes
is never modified by mistake. Override the names with the AGENTCORE_PROJECT and
AGENTCORE_RUNTIME environment variables (or the scripts' --project/--runtime
options).
"""

import json
import os
import subprocess

SAMPLE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PROJECT = os.environ.get("AGENTCORE_PROJECT", "M2MAuthDemo")
DEFAULT_RUNTIME = os.environ.get("AGENTCORE_RUNTIME", "MyAgent")


class RuntimeSelectionError(Exception):
    """The named project/runtime could not be matched to exactly one deployed runtime."""


def find_project_dir(project_name: str = DEFAULT_PROJECT, base: str | None = None) -> str:
    """Return the path of the CLI project named `project_name` inside the sample directory."""
    candidate = os.path.join(base or SAMPLE_DIR, project_name)
    if not os.path.isdir(os.path.join(candidate, "agentcore")):
        raise RuntimeSelectionError(
            f"No AgentCore project '{project_name}' found at {candidate}. "
            f"Run 'agentcore create --name {project_name} --skip-git' first, "
            "or set AGENTCORE_PROJECT / --project to the project you created."
        )
    return candidate


def select_runtime_arn(status: dict, project_name: str, runtime_name: str) -> str:
    """Return the ARN of the one deployed runtime `runtime_name` in `status --json` output.

    Raises RuntimeSelectionError unless the status belongs to `project_name` and holds
    exactly one runtime named `runtime_name` that is deployed.
    """
    if status.get("projectName") != project_name:
        raise RuntimeSelectionError(
            f"`agentcore status` reports project '{status.get('projectName')}', expected '{project_name}'."
        )
    matches = [
        r for r in status.get("resources", []) if r.get("resourceType") == "runtime" and r.get("name") == runtime_name
    ]
    if not matches:
        raise RuntimeSelectionError(
            f"No runtime named '{runtime_name}' in project '{project_name}'. "
            "Run 'agentcore add runtime' and 'agentcore deploy' first, "
            "or set AGENTCORE_RUNTIME / --runtime to the runtime you added."
        )
    if len(matches) > 1:
        raise RuntimeSelectionError(
            f"{len(matches)} runtimes named '{runtime_name}' in project '{project_name}'; "
            "refusing to guess which one to use."
        )
    runtime = matches[0]
    if runtime.get("deploymentState") != "deployed" or not runtime.get("arn"):
        raise RuntimeSelectionError(
            f"Runtime '{runtime_name}' in project '{project_name}' is not deployed. Run 'agentcore deploy' first."
        )
    return runtime["arn"]


def get_runtime_arn(project_name: str = DEFAULT_PROJECT, runtime_name: str = DEFAULT_RUNTIME) -> str:
    """Run `agentcore status --json` in the named project and return the named runtime's ARN."""
    project_dir = find_project_dir(project_name)
    result = subprocess.run(
        ["agentcore", "status", "--json"],
        cwd=project_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeSelectionError(f"`agentcore status --json` failed: {result.stderr.strip()}")
    return select_runtime_arn(json.loads(result.stdout), project_name, runtime_name)
