"""Load and validate config.yaml.

Every rule fails with exit code 2 and one message that names the key. The file holds no secret.
The payment manager and payment connector already exist (create them with the getting-started guides,
or with the optional helper in scripts/): config names them with
`payments.payment_manager_arn` and `payments.payment_connector_id`, and the connector decides the payment
provider. Messages never echo the ARN. The optional `bootstrap:` block is read only by that helper and ignored here.
"""

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from sample import names as names_mod
from sample.errors import Fatal

MAX_USD = Decimal("99999.99")
CATALOG_FILE = Path(__file__).resolve().parent.parent / "tool" / "catalog.json"
SKU_RE = r"^[A-Z0-9-]{3,32}$"
MAX_ITEM_CAP = 10
MAX_ALLOWED_ITEMS = 20
RETENTION_DAYS = (
    1,
    3,
    5,
    7,
    14,
    30,
    60,
    90,
    120,
    150,
    180,
    365,
    400,
    545,
    731,
    1096,
    1827,
    2192,
    2557,
    2922,
    3288,
    3653,
)
REGION_RE = r"^[a-z]{2}(-[a-z]+)+-\d$"
MODEL_ID_RE = r"^[A-Za-z0-9.:_-]{1,128}$"
AGENT_NAME_RE = r"^[A-Za-z0-9_-]{1,64}$"
BUYER_ID_RE = r"^[A-Za-z0-9_-]{1,64}$"
# Data plane model (`bedrock-agentcore` 2024-02-28): PaymentManagerArn and PaymentConnectorId.
# The Region group is checked against `region`.
MANAGER_ARN_RE = (
    r"^arn:(aws|aws-[a-z0-9-]+):bedrock-agentcore:([a-z0-9-]+):[0-9]{12}:"
    r"payment-manager/[a-z0-9]([a-z0-9-]{0,47}[a-z0-9])?-[a-z0-9]{10}$"
)
CONNECTOR_ID_RE = names_mod.DATA_PLANE_CONNECTOR_ID


class ConfigError(Fatal):
    """A config rule failed. `key` is the dotted config key."""

    def __init__(self, key: str, message: str):
        super().__init__(2, f"{key}: {message}")
        self.key = key


@dataclass(frozen=True)
class Config:
    region: str
    project: str
    tags: dict
    agent_model_id: str
    agent_name: str
    policy_mode: str
    cart_limit_usd: str
    item_quantity_caps: dict
    per_buyer_daily_usd: str
    merchant_name: str
    payment_manager_arn: str
    payment_connector_id: str
    buyer_ids: tuple
    transaction_search: bool
    log_retention_days: int
    testing_enabled: bool
    cli_telemetry: bool

    @property
    def names(self) -> names_mod.Names:
        return names_mod.for_project(self.project)

    @property
    def payment_manager_id(self) -> str:
        """The manager ID: the last segment of its ARN (GetPaymentManager takes the ID)."""
        return self.payment_manager_arn.rsplit("/", 1)[-1]

    @property
    def limit_enabled(self) -> bool:
        return bool(self.per_buyer_daily_usd)

    def as_dict(self) -> dict:
        """Canonical, JSON-safe values (for the state file and the cold-key hash)."""
        out = asdict(self)
        out["tags"] = dict(sorted(self.tags.items()))
        out["buyer_ids"] = list(self.buyer_ids)
        out["item_quantity_caps"] = dict(sorted(self.item_quantity_caps.items()))
        return out


def _get(data: dict, dotted: str):
    node = data
    for part in dotted.split("."):
        if not isinstance(node, dict):
            raise ConfigError(dotted, "missing (its parent is not a mapping)")
        node = node.get(part)
    return node


def _string(data, key, pattern=None, *, allow_empty=False, message="invalid value") -> str:
    value = _get(data, key)
    if value is None and allow_empty:
        return ""
    if not isinstance(value, str):
        raise ConfigError(key, "must be a string")
    if value == "" and allow_empty:
        return ""
    if pattern and not re.fullmatch(pattern, value):
        raise ConfigError(key, message)
    if not value:
        raise ConfigError(key, "is required")
    return value


def _bool(data, key, message="must be true or false") -> bool:
    value = _get(data, key)
    if not isinstance(value, bool):
        raise ConfigError(key, message)
    return value


def _usd(key: str, value: object) -> Decimal:
    if not isinstance(value, str):
        raise ConfigError(key, 'must be a quoted string such as "500.00"')
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise ConfigError(key, "is not a decimal amount") from None
    if not amount.is_finite() or amount <= 0 or amount > MAX_USD:
        raise ConfigError(key, f"must be greater than 0 and at most {MAX_USD}")
    if amount != amount.quantize(Decimal("0.01")):
        raise ConfigError(key, "must have at most 2 decimal places")
    return amount


def _tags(data, project: str) -> dict:
    tags = _get(data, "tags")
    if not isinstance(tags, dict) or not 1 <= len(tags) <= 40:
        raise ConfigError("tags", "must be a mapping with 1 to 40 entries")
    for k, v in tags.items():
        if not isinstance(k, str) or not isinstance(v, str) or not k or len(k) > 128 or len(v) > 256:
            raise ConfigError("tags", "keys and values must be strings (keys 1-128, values up to 256 characters)")
    if tags.get("project") != project:
        raise ConfigError("tags.project", "must equal `project` (cleanup checks this tag)")
    if not tags.get("owner"):
        raise ConfigError("tags.owner", "is required (your alias)")
    return dict(tags)


def _buyer_ids(data) -> tuple:
    ids = _get(data, "demo.buyer_ids")
    if not isinstance(ids, list) or not 2 <= len(ids) <= 5:
        raise ConfigError("demo.buyer_ids", "must be a list of 2 to 5 buyer IDs")
    for b in ids:
        if not isinstance(b, str) or not re.fullmatch(BUYER_ID_RE, b):
            raise ConfigError("demo.buyer_ids", "each ID must match ^[A-Za-z0-9_-]{1,64}$")
    if len(set(ids)) != len(ids):
        raise ConfigError("demo.buyer_ids", "IDs must be unique")
    return tuple(ids)


def _int_choice(data, key, allowed, message) -> int:
    value = _get(data, key)
    if isinstance(value, bool) or not isinstance(value, int) or value not in allowed:
        raise ConfigError(key, message)
    return value


def catalog_skus(path: Path = CATALOG_FILE) -> frozenset:
    """The SKUs in tool/catalog.json. A missing, unreadable or malformed catalog exits 2 like any config error."""
    try:
        return frozenset(item["sku"] for item in json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        raise ConfigError("policy.item_quantity_caps", f"could not read the catalog {path.name}") from None


def _item_caps(data) -> dict:
    """policy.item_quantity_caps: {catalog SKU: 1-10}. The keys are the allowed items; Cedar renders them into
    the allowed-item list and the per-call quantity caps, and the backend applies the same caps to the cart."""
    key = "policy.item_quantity_caps"
    caps = _get(data, key)
    if not isinstance(caps, dict) or not 1 <= len(caps) <= MAX_ALLOWED_ITEMS:
        raise ConfigError(
            key, f"must be a mapping of catalog SKU to quantity cap with 1 to {MAX_ALLOWED_ITEMS} entries"
        )
    skus = catalog_skus()
    for sku, cap in caps.items():
        if not isinstance(sku, str) or not re.fullmatch(SKU_RE, sku):
            raise ConfigError(key, "each key must be a catalog SKU (^[A-Z0-9-]{3,32}$)")
        if sku not in skus:
            raise ConfigError(key, f"{sku} is not in tool/catalog.json")
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= MAX_ITEM_CAP:
            raise ConfigError(key, f"the cap for {sku} must be a whole number from 1 to {MAX_ITEM_CAP}")
    return dict(sorted(caps.items()))


def _manager_arn(data, region: str) -> str:
    key = "payments.payment_manager_arn"
    value = _get(data, key)
    if value in (None, ""):
        raise ConfigError(key, "is required: the ARN of an existing READY payment manager (README, Prerequisites)")
    if not isinstance(value, str):
        raise ConfigError(key, "must be a string")
    m = re.fullmatch(MANAGER_ARN_RE, value)
    if not m:
        raise ConfigError(key, "must be a payment manager ARN (...:payment-manager/<name>-<10 characters>)")
    if m.group(2) != region:
        raise ConfigError(key, "must be a payment manager in `region`")
    return value


def _connector_id(data) -> str:
    key = "payments.payment_connector_id"
    value = _get(data, key)
    if value in (None, ""):
        raise ConfigError(key, "is required: the ID of an existing READY payment connector of that manager")
    if not isinstance(value, str) or not re.fullmatch(CONNECTOR_ID_RE, value):
        raise ConfigError(
            key,
            "must be a payment connector ID (<name>-<10 characters>, lowercase letters, digits, "
            "hyphens and underscores)",
        )
    return value


def from_dict(data: object, base_dir: Path, environ=None) -> Config:
    """Validate a parsed config mapping. `base_dir` and `environ` are accepted for callers and unused."""
    if not isinstance(data, dict):
        raise ConfigError("config", "the file must be a YAML mapping")
    region = _string(data, "region", REGION_RE, message="must be an AWS Region code (two letters, a name, a digit)")
    project = _get(data, "project")
    try:
        names_mod.for_project(project)
    except Fatal as e:
        raise ConfigError("project", e.message.split(": ", 1)[-1]) from None
    tags = _tags(data, project)
    model_id = _string(
        data,
        "agent.model_id",
        MODEL_ID_RE,
        message="is required: a Bedrock inference profile ID or foundation model ID",
    )
    agent_name = _string(data, "agent.name", AGENT_NAME_RE, message="must match ^[A-Za-z0-9_-]{1,64}$")
    mode = _get(data, "policy.mode")
    if mode not in ("enforce", "log_only"):
        raise ConfigError("policy.mode", "must be enforce or log_only")
    cap = _usd("policy.cart_limit_usd", _get(data, "policy.cart_limit_usd"))
    caps = _item_caps(data)
    per_buyer = _get(data, "limits.per_buyer_daily_usd")
    if per_buyer in (None, ""):
        per_buyer = ""
    elif _usd("limits.per_buyer_daily_usd", per_buyer) < cap:
        raise ConfigError("limits.per_buyer_daily_usd", "must be empty or at least policy.cart_limit_usd")
    merchant = _get(data, "payments.merchant_name")
    if not isinstance(merchant, str) or not 1 <= len(merchant) <= 100 or not merchant.isprintable():
        raise ConfigError("payments.merchant_name", "must be 1 to 100 printable characters")
    manager_arn = _manager_arn(data, region)
    connector_id = _connector_id(data)
    buyers = _buyer_ids(data)
    ts = _bool(
        data,
        "observability.transaction_search",
        "decide whether deploy may turn on Transaction Search for the account (true or false)",
    )
    retention = _int_choice(
        data,
        "observability.log_retention_days",
        RETENTION_DAYS,
        "must be a CloudWatch Logs retention value such as 14 or 30",
    )
    testing = _bool(data, "testing.enabled")
    telemetry = _bool(data, "cli.telemetry")
    return Config(
        region=region,
        project=project,
        tags=tags,
        agent_model_id=model_id,
        agent_name=agent_name,
        policy_mode=mode,
        cart_limit_usd=f"{cap:.2f}",
        item_quantity_caps=caps,
        per_buyer_daily_usd=per_buyer and f"{Decimal(per_buyer):.2f}",
        merchant_name=merchant,
        payment_manager_arn=manager_arn,
        payment_connector_id=connector_id,
        buyer_ids=buyers,
        transaction_search=ts,
        log_retention_days=retention,
        testing_enabled=testing,
        cli_telemetry=telemetry,
    )


def load(path: str | Path, environ=None) -> Config:
    """Read and validate config.yaml. Raises ConfigError (exit 2)."""
    path = Path(path)
    if not path.is_file():
        raise ConfigError("config", f"{path.name} not found: copy config.example.yaml to config.yaml and fill it in")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise ConfigError("config", f"{path.name} could not be read as UTF-8 text") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ConfigError("config", f"{path.name} is not valid YAML{where}") from None
    return from_dict(data, path.resolve().parent, environ)
