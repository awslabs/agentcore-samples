"""What the audit tools read from the controlled commerce sample: its config.yaml and the IDs its setup recorded.

The audit trail follows purchases that controlled commerce creates, so it uses that sample's Region, project
name, tags, payment manager, gateway and tool Lambda. CONTROLLED_COMMERCE_DIR points at it (default
../03-controlled-commerce). Nothing here is printed: ARNs and IDs stay in memory.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CC_DIR = SAMPLE_ROOT.parent / "03-controlled-commerce"


class SettingsError(Exception):
    """A missing or unusable controlled commerce setup. The scripts print it and exit 2."""


@dataclass(frozen=True)
class Settings:
    region: str
    project: str
    tags: dict
    payment_manager_arn: str
    gateway_arn: str
    tool_log_group: str
    controlled_commerce_dir: Path

    @property
    def payment_manager_id(self) -> str:
        return self.payment_manager_arn.rsplit("/", 1)[-1]

    @property
    def payments_log_group(self) -> str:
        return f"/aws/vendedlogs/bedrock-agentcore/payments/{self.project}"

    @property
    def dashboard_name(self) -> str:
        return f"{self.project}-purchase-audit"


def controlled_commerce_dir(environ=None) -> Path:
    environ = os.environ if environ is None else environ
    return Path(environ.get("CONTROLLED_COMMERCE_DIR") or DEFAULT_CC_DIR).resolve()


def load(environ=None) -> Settings:
    root = controlled_commerce_dir(environ)
    config_path, state_path = root / "config.yaml", root / "state" / "resources.json"
    if not config_path.is_file() or not state_path.is_file():
        raise SettingsError(
            f"controlled commerce is not set up in {root}: run its ./setup.sh first, or set CONTROLLED_COMMERCE_DIR"
        )
    try:
        cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        resources = json.loads(state_path.read_text(encoding="utf-8")).get("resources") or {}
    except (OSError, ValueError, yaml.YAMLError):
        raise SettingsError("controlled commerce's config.yaml or state/resources.json could not be read") from None
    gateway = (resources.get("gateway") or {}).get("arn")
    log_group = (resources.get("lambda_log_group") or {}).get("name")
    manager = ((cfg.get("payments") or {}).get("payment_manager_arn") or "").strip()
    if not (cfg.get("region") and cfg.get("project") and gateway and log_group and manager):
        raise SettingsError("controlled commerce's setup is incomplete: rerun its ./setup.sh")
    tags = {str(k): str(v) for k, v in (cfg.get("tags") or {}).items()}
    return Settings(
        region=str(cfg["region"]),
        project=str(cfg["project"]),
        tags=tags,
        payment_manager_arn=manager,
        gateway_arn=str(gateway),
        tool_log_group=str(log_group),
        controlled_commerce_dir=root,
    )
