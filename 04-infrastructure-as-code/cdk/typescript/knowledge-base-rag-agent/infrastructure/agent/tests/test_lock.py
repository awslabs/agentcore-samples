"""
requirements.lock, the only file the CDK bundler installs the agent from, must
cover requirements.txt: every requirement locked, at a version it allows. The
same holds for requirements-test.lock and requirements-test.txt, which
scripts/test-agent.sh installs. Every pin carries a hash, and a package in both
locks is pinned to one version, since the test run installs them together.
"""

import pathlib
import re

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

AGENT = pathlib.Path(__file__).parents[1]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")
PAIRS = [("requirements.txt", "requirements.lock"), ("requirements-test.txt", "requirements-test.lock")]
FIX = "run scripts/lock-agent-requirements.sh"


def locked(name: str) -> dict[str, tuple[str, bool]]:
    """Each pinned package's version, and whether a hash follows the pin."""
    lines = (AGENT / name).read_text().splitlines()
    pins = {}
    for i, line in enumerate(lines):
        m = PIN.match(line)
        if m:
            hashed = i + 1 < len(lines) and lines[i + 1].strip().startswith("--hash=sha256:")
            pins[canonicalize_name(m.group(1))] = (m.group(2), hashed)
    return pins


def requirements(name: str) -> list[Requirement]:
    lines = (line.split("#", 1)[0].strip() for line in (AGENT / name).read_text().splitlines())
    return [Requirement(line) for line in lines if line]


@pytest.mark.parametrize(("reqs_file", "lock_file"), PAIRS)
def test_every_requirement_is_locked_at_a_version_it_allows(reqs_file, lock_file):
    pins = locked(lock_file)
    reqs = requirements(reqs_file)
    assert pins and reqs
    for req in reqs:
        name = canonicalize_name(req.name)
        assert name in pins, f"{req.name} is not in {lock_file}: {FIX}"
        assert req.specifier.contains(pins[name][0], prereleases=True), (
            f"{lock_file} pins {req.name}=={pins[name][0]}, which {req.specifier} excludes: {FIX}"
        )


@pytest.mark.parametrize("lock_file", [lock for _, lock in PAIRS])
def test_every_pin_has_a_hash(lock_file):
    pins = locked(lock_file)
    assert pins
    assert [name for name, (_, hashed) in pins.items() if not hashed] == []


def test_a_package_in_both_locks_has_one_version():
    app, tests = locked("requirements.lock"), locked("requirements-test.lock")
    shared = set(app) & set(tests)
    assert {name: (app[name][0], tests[name][0]) for name in shared if app[name][0] != tests[name][0]} == {}
