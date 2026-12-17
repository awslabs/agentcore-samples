"""state/resources.json: every ID setup created, the cold-key hash, and the config it last applied.

`record()` writes to disk before it returns, so a crash never loses a created resource.
The file is gitignored; it holds IDs and ARNs, never secret values.
"""

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from sample.config import Config

STATE_VERSION = 1

# A change to any of these means cleanup, then setup.
COLD_KEYS = (
    ("region", "region"),
    ("project", "project"),
    ("tags", "tags"),
    ("agent.model_id", "agent_model_id"),
    ("testing.enabled", "testing_enabled"),
    ("observability.transaction_search", "transaction_search"),
    # Scopes the tool role's CreatePaymentIntent statement, so a change is an IAM change.
    ("payments.payment_manager_arn", "payment_manager_arn"),
)

# The only actions a rerun may take for a hot-key change. None of them touches IAM.
HOT_ACTIONS = (
    "create_table",
    "update_lambda_env",
    "update_lambda_config",
    "put_retention",
    "update_policy",
    "edit_mode_and_deploy",
)

# Config fields that feed the Lambda environment.
LAMBDA_ENV_FIELDS = ("merchant_name", "agent_name", "per_buyer_daily_usd", "payment_connector_id", "item_quantity_caps")


def cold_values(cfg: Config) -> dict:
    values = cfg.as_dict()
    return {dotted: values[attr] for dotted, attr in COLD_KEYS}


def cold_hash(cfg: Config) -> str:
    """SHA-256 of the canonical JSON of the cold keys."""
    canonical = json.dumps(cold_values(cfg), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def changed_cold_keys(recorded: dict, cfg: Config) -> list[str]:
    """Cold keys whose value differs from what setup recorded: current keys in order, then keys only
    the recording has (for example a key an older version of the sample recorded)."""
    now = cold_values(cfg)
    keys = list(now) + [k for k in recorded if k not in now]
    return [k for k in keys if recorded.get(k) != now.get(k)]


@dataclass(frozen=True)
class Action:
    kind: str
    reason: str
    detail: dict = field(default_factory=dict)


class State:
    """Load and save state/resources.json."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data: dict = {"version": STATE_VERSION, "resources": {}}
        if self.path.is_file():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.setdefault("resources", {})

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    def get(self, kind: str) -> dict | None:
        return self.data["resources"].get(kind)

    def has(self, kind: str) -> bool:
        return kind in self.data["resources"]

    def record(self, kind: str, **fields_) -> dict:
        """Merge fields into resources[kind] and write the file before returning."""
        entry = self.data["resources"].setdefault(kind, {})
        entry.update(fields_)
        self.save()
        return entry

    def forget(self, kind: str) -> None:
        self.data["resources"].pop(kind, None)
        self.save()

    def set_meta(self, key: str, value) -> None:
        self.data[key] = value
        self.save()

    def record_config(self, cfg: Config) -> None:
        """Remember the applied config, its cold values and the cold-key hash."""
        self.data["config"] = cfg.as_dict()
        self.data["coldValues"] = cold_values(cfg)
        self.data["coldHash"] = cold_hash(cfg)
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".resources-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2, sort_keys=True, default=str)
                fh.write("\n")
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise


def _lambda_env_inputs(cfg: Config) -> dict:
    values = cfg.as_dict()
    return {k: values[k] for k in LAMBDA_ENV_FIELDS}


def plan_hot_changes(
    old_cfg: Config, new_cfg: Config, state: State, *, lambda_settings: dict | None = None
) -> list[Action]:
    """Actions a rerun of setup must take after hot keys changed.

    Never returns an IAM action: the tool role always carries the BuyerSpend statement,
    so turning the per-buyer limit on only creates the table and updates the
    Lambda environment. `lambda_settings` (timeout and memory from the setup step) is
    compared with what state recorded for the Lambda.
    """
    actions: list[Action] = []
    if new_cfg.limit_enabled and not state.has("spend_table"):
        actions.append(Action("create_table", "limits.per_buyer_daily_usd is set and no table is recorded"))
    old_env, new_env = _lambda_env_inputs(old_cfg), _lambda_env_inputs(new_cfg)
    if old_env != new_env:
        changed = sorted(k for k in new_env if old_env.get(k) != new_env[k])
        actions.append(Action("update_lambda_env", "Lambda environment inputs changed", {"changed": changed}))
    recorded = state.get("lambda") or {}
    if lambda_settings and recorded and any(recorded.get(k) != v for k, v in lambda_settings.items()):
        actions.append(Action("update_lambda_config", "Lambda timeout or memory differs", dict(lambda_settings)))
    if old_cfg.log_retention_days != new_cfg.log_retention_days:
        actions.append(
            Action("put_retention", "observability.log_retention_days changed", {"days": new_cfg.log_retention_days})
        )
    changed_policy = [
        key
        for key, attr in (
            ("policy.cart_limit_usd", "cart_limit_usd"),
            ("policy.item_quantity_caps", "item_quantity_caps"),
        )
        if getattr(old_cfg, attr) != getattr(new_cfg, attr)
    ]
    if changed_policy:
        actions.append(Action("update_policy", f"{', '.join(changed_policy)} changed", {"changed": changed_policy}))
    if old_cfg.policy_mode != new_cfg.policy_mode:
        actions.append(Action("edit_mode_and_deploy", "policy.mode changed", {"mode": new_cfg.policy_mode}))
    return actions
