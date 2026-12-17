"""Build the code-zip version of the agent for AgentCore's managed Python runtime (PYTHON_3_13).

    python agent/package_zip.py                    # -> build/agent-x86_64.zip
    python agent/package_zip.py --arch aarch64     # -> build/agent-aarch64.zip (the ARM64 baseline)

A managed runtime installs nothing: the zip carries the agent, its dependencies, and the x86-only tool.
Dependencies with native code ship one wheel per architecture, so they're downloaded for the target
(--platform manylinux2014_<arch>), not for the machine that builds the zip. The x86-only tool is always
the same x86-64 binary: an aarch64 zip installs and starts, but can't run it.
"""

import argparse
import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON_VERSION = "3.13"


def build(arch: str) -> Path:
    stage = ROOT / "build" / f"zip-{arch}"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    req = str(ROOT / "agent" / "requirements.txt")
    if importlib.util.find_spec("pip"):
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--target",
            str(stage),
            "--platform",
            f"manylinux2014_{arch}",
            "--implementation",
            "cp",
            "--python-version",
            PYTHON_VERSION,
            "--only-binary=:all:",
            "-r",
            req,
        ]
    elif shutil.which("uv"):  # a venv made by uv has no pip
        cmd = [
            "uv",
            "pip",
            "install",
            "--quiet",
            "--target",
            str(stage),
            "--python-platform",
            f"{arch}-manylinux2014",
            "--python-version",
            PYTHON_VERSION,
            "--only-binary",
            ":all:",
            "-r",
            req,
        ]
    else:
        raise SystemExit("needs pip or uv to download the dependencies for the target")
    subprocess.run(cmd, check=True)
    shutil.copy(ROOT / "agent" / "app.py", stage / "app.py")
    (stage / "ratecalc" / "bin").mkdir(parents=True)  # same layout as /opt/ratecalc in the container image
    shutil.copy(ROOT / "x86-tool" / "bin" / "ratecalc", stage / "ratecalc" / "bin" / "ratecalc")
    shutil.copy(ROOT / "x86-tool" / "sample-leases.csv", stage / "ratecalc" / "sample-leases.csv")
    out = ROOT / "build" / f"agent-{arch}.zip"
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, p.relative_to(stage))
    print(f"{out.relative_to(ROOT)}: {out.stat().st_size / 1e6:.1f} MB", file=sys.stderr)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--arch", choices=["x86_64", "aarch64"], default="x86_64")
    build(ap.parse_args().arch)
