"""
requirements.lock, the only file the CDK bundler installs the agent from, must
cover requirements.txt: every requirement locked, at a version it allows.
"""

import pathlib
import re

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

AGENT = pathlib.Path(__file__).parents[1]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")


def locked_versions() -> dict[str, str]:
    pins = {}
    for line in (AGENT / "requirements.lock").read_text().splitlines():
        m = PIN.match(line)
        if m:
            pins[canonicalize_name(m.group(1))] = m.group(2)
    return pins


def requirements() -> list[Requirement]:
    lines = (line.split("#", 1)[0].strip() for line in (AGENT / "requirements.txt").read_text().splitlines())
    return [Requirement(line) for line in lines if line]


def test_every_requirement_is_locked_at_a_version_it_allows():
    pins = locked_versions()
    reqs = requirements()
    assert pins and reqs
    for req in reqs:
        name = canonicalize_name(req.name)
        assert name in pins, f"{req.name} is not in requirements.lock: run scripts/lock-agent-requirements.sh"
        assert req.specifier.contains(pins[name], prereleases=True), (
            f"requirements.lock pins {req.name}=={pins[name]}, which {req.specifier} excludes: "
            "run scripts/lock-agent-requirements.sh"
        )
