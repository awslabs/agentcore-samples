"""Per-run log file for the sample's `cc.*` loggers, including the AWS call lines from sample/awslog.py.

Files go to logs/ in the sample folder (gitignored). Cleanup never removes logs/, so the request IDs
of setup's creates and of cleanup's deletes are still there after a successful cleanup.
"""

import datetime as dt
import logging
import sys
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
ROOT_LOGGER = "cc"
_MARK = "_cc_logfile"


def configure(name: str) -> Path:
    """Send `cc.*` INFO lines to logs/<name>-<UTC time>.log and warnings to stderr.

    Once per process: a later call (setup runs the policies step in-process) returns the same file.
    Prints the path the first time.
    """
    root = logging.getLogger(ROOT_LOGGER)
    for handler in root.handlers:
        if getattr(handler, _MARK, False):
            return Path(handler.baseFilename)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"{name}-{dt.datetime.now(dt.UTC).strftime('%Y%m%dT%H%M%SZ')}.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    setattr(handler, _MARK, True)
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.WARNING)
    root.addHandler(console)
    print(f"AWS call log: {path}")
    return path
