"""Setup step 1: the resources the AgentCore CLI does not create, made with Boto3.

Order, each recorded in state/resources.json before the next starts:
gateway role, agent role (after resolving the model resources), tool role, Lambda log group,
per-buyer table (only when `limits.per_buyer_daily_usd` is set), cart table, Lambda.

The payment manager and payment connector are not created here: config names an existing READY
pair (`payments.payment_manager_arn`, `payments.payment_connector_id`), and the connector decides the
payment provider. Preflight checks both with read-only Get calls.

A rerun reuses everything recorded and makes no IAM call for a hot-key change:
turning the per-buyer limit on creates the table and updates the Lambda configuration only.

A rerun also finishes a setup that stopped between a create call and its record. state/resources.json holds a
random state ID, and every resource created here is tagged `cc-state-id` with it. When a create call reports
that the name already exists, the resource is adopted only if it carries this state's ID; anything else (for
example another clone's resource with the same project name) is fatal: change `project`.

    python -m payments.setup_resources     # preflight, then this step only
"""

import argparse
import base64
import hashlib
import importlib.metadata
import json
import logging
import re
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass, fields
from pathlib import Path

from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from sample import iam
from sample.config import Config
from sample.errors import Fatal
from sample.redact import BUNDLE_FILES, redact_text
from sample.state import State, plan_hot_changes

from payments import sdk

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
LOG = logging.getLogger("cc.setup")

LAMBDA_TIMEOUT_S = 30  # 1 + 2 + 4 s of retries plus the Payments call exceed the 3 s default
LAMBDA_MEMORY_MB = 256
LAMBDA_SETTINGS = {"timeoutS": LAMBDA_TIMEOUT_S, "memoryMb": LAMBDA_MEMORY_MB}
LAMBDA_RUNTIME = "python3.12"
LAMBDA_HANDLER = "handler.lambda_handler"
LAMBDA_MAX_ZIP_BYTES = 50 * 1024 * 1024  # direct-upload limit

POLL_INTERVAL_S = 5
POLL_TIMEOUT_S = 300
IAM_RETRIES = 6
IAM_RETRY_WAIT_S = 10
CONFLICT_CODES = frozenset(
    {
        "EntityAlreadyExists",
        "ResourceExistsException",
        "ConflictException",
        "ResourceAlreadyExistsException",
        "ResourceInUseException",
        "ResourceConflictException",
    }
)
ROLE_POLICY_NAME = "controlled-commerce"
STATE_ID_TAG = "cc-state-id"

# What goes into the Lambda zip. Nothing else: never config.yaml or state/.
TOOL_FILES = ("handler.py", "catalog.json", "tools.json")
SHARED_FILES = ("awslog.py", *BUNDLE_FILES)
BUNDLED_DISTRIBUTIONS = ("boto3", "botocore", "s3transfer", "jmespath", "python-dateutil", "six", "urllib3")
_ZIP_TIME = (2020, 1, 1, 0, 0, 0)
_PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.-]+)$")


@dataclass(frozen=True)
class Clients:
    iam: object
    control: object  # bedrock-agentcore-control: preflight Get calls and resolving deployed IDs
    lambda_: object
    logs: object
    dynamodb: object
    bedrock: object


def make_clients(sess) -> Clients:
    """Clients from one session. 429 and 500 are retried by botocore (standard mode, 5 tries)."""
    retry = BotoConfig(retries={"mode": "standard", "max_attempts": 5})

    def c(name):
        return sdk.client(sess, name, config=retry)

    return Clients(
        iam=c("iam"),
        control=c(sdk.CONTROL_PLANE),
        lambda_=c("lambda"),
        logs=c("logs"),
        dynamodb=c("dynamodb"),
        bedrock=c("bedrock"),
    )


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _tag_list(tags: dict) -> list[dict]:
    return [{"Key": k, "Value": v} for k, v in sorted(tags.items())]


def _create(label: str, call):
    """Run a create call; a name conflict with a resource this sample did not record is fatal."""
    try:
        return call()
    except ClientError as e:
        if _code(e) in CONFLICT_CODES:
            raise _not_ours(label) from None
        raise


def _not_ours(label: str) -> Fatal:
    return Fatal(2, f"{label} exists and was not created by this sample; change `project`")


def state_id(state: State) -> str:
    """A random ID for this state file, saved before the first create and put on each created resource as the
    `cc-state-id` tag. It tells this deployment's resources apart from another clone's with the same names."""
    value = state.data.get("stateId")
    if not value:
        value = str(uuid.uuid4())
        state.set_meta("stateId", value)
    return value


def state_tags(tags: dict, state: State) -> dict:
    return {**tags, STATE_ID_TAG: state_id(state)}


def is_this_state(tags: dict, state: State) -> bool:
    return bool(state.data.get("stateId")) and tags.get(STATE_ID_TAG) == state.data.get("stateId")


def _create_or_adopt(label: str, call, adopt):
    """Run a create call. When the name already exists, `adopt()` returns this state's resource left by a run
    that stopped before recording it, or None if its tags show it isn't this state's (fatal: change `project`).
    An error reading the resource or its tags (a missing permission, throttling) is raised as is, so it is
    reported as that AWS error rather than as someone else's resource. Returns (response, adopted)."""
    try:
        return call(), False
    except ClientError as e:
        if _code(e) not in CONFLICT_CODES:
            raise
    found = adopt()
    if found is None:
        raise _not_ours(label)
    print(f"  adopted {label} (an earlier run created it and stopped before recording it)")
    return found, True


def _tag_map(tags) -> dict:
    if isinstance(tags, dict):
        return tags
    return {t.get("Key"): t.get("Value") for t in tags or []}


def _iam_propagating(e: ClientError) -> bool:
    """True only for the "new role is not assumable yet" errors: the text names "assume" and also "not
    authorized" (STS AssumeRole) or "cannot be assumed" (Lambda's InvalidParameterValueException "The role
    defined for the function cannot be assumed by Lambda"). A plain permission error such as "is not authorized
    to perform: lambda:CreateFunction" is not retried."""
    err = e.response.get("Error", {})
    text = f"{err.get('Code', '')} {err.get('Message', '')}".lower()
    return "assume" in text and ("not authorized" in text or "cannot be assumed" in text)


def _with_iam_retry(label: str, call, sleep):
    """A role minutes old may not be assumable yet. Retry 6 times, 10 s apart, only when _iam_propagating matches;
    any other error is raised at once."""
    attempt = 0
    while True:
        try:
            return call()
        except ClientError as e:
            if attempt >= IAM_RETRIES or not _iam_propagating(e):
                raise
            attempt += 1
            LOG.warning(json.dumps({"event": "iam_propagation_retry", "for": label, "attempt": attempt}))
            print(f"  IAM is still propagating for {label}, retrying in {IAM_RETRY_WAIT_S} s ({attempt}/{IAM_RETRIES})")
            sleep(IAM_RETRY_WAIT_S)


def _poll_ready(
    get, label: str, fatal: tuple, sleep, hint: str = "run ./cleanup.sh, fix the cause, then rerun ./setup.sh"
) -> dict:
    waited = 0
    while True:
        r = get()
        status = r.get("status")
        if status == "READY":
            return r
        if status in fatal:
            raise Fatal(1, f"{label} reached {status}; {hint}")
        if waited >= POLL_TIMEOUT_S:
            raise Fatal(1, f"{label} is not READY after {POLL_TIMEOUT_S} s (status {status}); {hint}")
        sleep(POLL_INTERVAL_S)
        waited += POLL_INTERVAL_S


# ---------- IAM roles ----------


def _ensure_role(
    clients: Clients, state: State, kind: str, name: str, trust: dict, permissions: dict, cfg: Config
) -> dict:
    rec = state.get(kind)
    if rec and rec.get("policyApplied"):
        print(f"  reusing role {name}")
        return rec
    if not rec:
        label = f"IAM role {name}"

        def adopt():
            tags = _tag_map(clients.iam.list_role_tags(RoleName=name).get("Tags"))
            return clients.iam.get_role(RoleName=name) if is_this_state(tags, state) else None

        r, adopted = _create_or_adopt(
            label,
            lambda: clients.iam.create_role(
                RoleName=name,
                AssumeRolePolicyDocument=json.dumps(trust),
                Description=f"controlled-commerce sample ({cfg.project})",
                Tags=_tag_list(state_tags(cfg.tags, state)),
            ),
            adopt,
        )
        if adopted:
            # The stopped run may have used another trust policy (an older version of the sample), so set it.
            clients.iam.update_assume_role_policy(RoleName=name, PolicyDocument=json.dumps(trust))
        rec = state.record(kind, name=name, arn=r["Role"]["Arn"])
        if not adopted:
            print(f"  created role {name}")
    clients.iam.put_role_policy(RoleName=name, PolicyName=ROLE_POLICY_NAME, PolicyDocument=json.dumps(permissions))
    return state.record(kind, policyApplied=True)


def resolve_model_resources(clients: Clients, cfg: Config, ctx: iam.IamContext) -> list[str]:
    """Inference profile plus the models it routes to; a foundation model ID if it is not a profile."""
    try:
        profile = clients.bedrock.get_inference_profile(inferenceProfileIdentifier=cfg.agent_model_id)
    except ClientError as e:
        if _code(e) in ("ResourceNotFoundException", "ValidationException"):
            print("  agent.model_id is not an inference profile: using foundation model scope")
            return iam.model_resources(ctx, cfg.agent_model_id)
        raise Fatal(1, f"bedrock GetInferenceProfile failed: {_code(e) or 'error'}") from None
    except BotoCoreError as e:
        raise Fatal(1, f"bedrock GetInferenceProfile failed: {type(e).__name__}") from None
    routed = [m["modelArn"] for m in profile.get("models") or [] if m.get("modelArn")]
    return iam.model_resources(ctx, cfg.agent_model_id, routed)


# ---------- Lambda log group, table, Lambda ----------


def _ensure_log_group(clients: Clients, state: State, cfg: Config, hot: dict, ctx: iam.IamContext) -> dict:
    rec = state.get("lambda_log_group")
    name = cfg.names.lambda_log_group
    if rec:
        # Also when the record has no matching retention: a first run that failed after creating the group (for
        # example a throttled PutRetentionPolicy) heals on the rerun.
        if "put_retention" in hot or rec.get("retentionDays") != cfg.log_retention_days:
            clients.logs.put_retention_policy(logGroupName=name, retentionInDays=cfg.log_retention_days)
            print(f"  log group {name}: retention set to {cfg.log_retention_days} days")
            return state.record("lambda_log_group", retentionDays=cfg.log_retention_days)
        print(f"  reusing log group {name}")
        return rec
    # Built from the account and Region rather than read back, so it never depends on DescribeLogGroups seeing
    # the new group yet. Teardown checks ownership with this ARN.
    arn = iam.arn(ctx, "logs", f"log-group:{name}")

    def adopt():
        tags = clients.logs.list_tags_for_resource(resourceArn=arn).get("tags") or {}
        return {} if is_this_state(tags, state) else None

    _create_or_adopt(
        f"log group {name}",
        lambda: clients.logs.create_log_group(logGroupName=name, tags=state_tags(cfg.tags, state)),
        adopt,
    )
    rec = state.record("lambda_log_group", name=name, arn=arn)
    clients.logs.put_retention_policy(logGroupName=name, retentionInDays=cfg.log_retention_days)
    print(f"  created log group {name} ({cfg.log_retention_days} days retention)")
    return state.record("lambda_log_group", retentionDays=cfg.log_retention_days)


def _ensure_table(clients: Clients, state: State, cfg: Config, sleep, kind: str = "spend_table") -> dict | None:
    """On-demand, key pk, TTL on expiresAt, SSE with the AWS managed key.
    spend_table: pk = <buyerId>#<UTC date>, only when the per-buyer limit is on.
    cart_table: pk = <buyerId>#<sessionId>, always (the server-held cart)."""
    rec = state.get(kind)
    if kind == "spend_table" and not cfg.limit_enabled and not rec:
        return None
    name = getattr(cfg.names, kind)
    if not rec:
        label = f"table {name}"

        def adopt():
            table = clients.dynamodb.describe_table(TableName=name)["Table"]
            if not table.get("TableArn") or table.get("TableStatus") not in ("CREATING", "ACTIVE", "UPDATING"):
                return None  # DELETING or unusable: not adopted
            tags = _tag_map(clients.dynamodb.list_tags_of_resource(ResourceArn=table["TableArn"]).get("Tags"))
            return {"TableDescription": table} if is_this_state(tags, state) else None

        r, adopted = _create_or_adopt(
            label,
            lambda: clients.dynamodb.create_table(
                TableName=name,
                AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                BillingMode="PAY_PER_REQUEST",
                SSESpecification={"Enabled": True},
                Tags=_tag_list(state_tags(cfg.tags, state)),
            ),
            adopt,
        )
        rec = state.record(kind, name=name, arn=r["TableDescription"]["TableArn"], ttl=False)
        if not adopted:
            print(f"  created {label}")
    if not rec.get("ttl"):
        waited = 0
        while clients.dynamodb.describe_table(TableName=name)["Table"].get("TableStatus") != "ACTIVE":
            if waited >= POLL_TIMEOUT_S:
                raise Fatal(1, f"table {name} is not ACTIVE after {POLL_TIMEOUT_S} s; rerun ./setup.sh")
            sleep(POLL_INTERVAL_S)
            waited += POLL_INTERVAL_S
        # A run that stopped after enabling TTL and before recording it would get "TimeToLive is already enabled"
        # from a second UpdateTimeToLive, so the current status is read first.
        ttl = clients.dynamodb.describe_time_to_live(TableName=name).get("TimeToLiveDescription") or {}
        if ttl.get("TimeToLiveStatus") not in ("ENABLED", "ENABLING"):
            clients.dynamodb.update_time_to_live(
                TableName=name, TimeToLiveSpecification={"Enabled": True, "AttributeName": "expiresAt"}
            )
        rec = state.record(kind, ttl=True)
    return rec


def lambda_env(cfg: Config, state: State) -> dict:
    """The tool Lambda's environment. Empty values are left out (the handler treats a missing key as empty)."""
    env = {
        "PAYMENT_MANAGER_ARN": cfg.payment_manager_arn,
        "PAYMENT_CONNECTOR_ID": cfg.payment_connector_id,
        "AGENT_NAME": cfg.agent_name,
        "MERCHANT_NAME": cfg.merchant_name,
        "SPEND_TABLE": cfg.names.spend_table,
        "CART_TABLE": cfg.names.cart_table,
        "ITEM_QUANTITY_CAPS": json.dumps(cfg.item_quantity_caps, sort_keys=True, separators=(",", ":")),
    }
    if cfg.per_buyer_daily_usd:
        env["LIMIT_PER_BUYER_DAILY_USD"] = cfg.per_buyer_daily_usd
    return env


def _pins(requirements: Path) -> dict:
    pins = {}
    for line in requirements.read_text(encoding="utf-8").splitlines():
        m = _PIN.match(line.split("#", 1)[0].strip())
        if m:
            pins[m.group(1).lower()] = m.group(2)
    return pins


def _distribution_files(name: str):
    dist = importlib.metadata.distribution(name)
    if dist.files is None:
        # No RECORD file: the zip would silently miss this package and the Lambda would fail at runtime.
        raise Fatal(
            2, f"{name} has no installed-file list (RECORD), so it can't be bundled; delete .venv and rerun ./setup.sh"
        )
    for rel in dist.files:
        parts = Path(str(rel)).parts
        if not parts or parts[0] == ".." or "__pycache__" in parts or str(rel).endswith(".pyc"):
            continue
        path = Path(str(dist.locate_file(rel)))
        if path.is_file():
            yield path, "/".join(parts)


def _add(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    info = zipfile.ZipInfo(arcname, date_time=_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, src.read_bytes())


def build_lambda_zip(
    cfg: Config, out_path: Path, *, sample_root: Path = SAMPLE_ROOT, distributions=None
) -> tuple[Path, str]:
    """Write the tool zip and return (path, sha256). Same inputs give the same bytes. The pinned Boto3 in the
    zip includes the AgentCore Payments APIs, so no model file is bundled."""
    distributions = BUNDLED_DISTRIBUTIONS if distributions is None else distributions
    pins = _pins(sample_root / "tool" / "requirements.txt")
    for dist, version in pins.items():
        try:
            installed = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            installed = None
        if installed != version:
            raise Fatal(
                2,
                f"{dist}=={version} is required for the Lambda bundle (found {installed}); "
                "delete .venv and rerun ./setup.sh",
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    entries = [(sample_root / "tool" / f, f) for f in TOOL_FILES]
    entries += [(sample_root / "sample" / f, f"sample/{f}") for f in SHARED_FILES]
    for dist in distributions:
        entries += list(_distribution_files(dist))
    with zipfile.ZipFile(out_path, "w") as zf:
        for src, arcname in sorted(entries, key=lambda e: e[1]):
            _add(zf, src, arcname)
    data = out_path.read_bytes()
    if len(data) > LAMBDA_MAX_ZIP_BYTES:
        raise Fatal(1, f"the Lambda zip is {len(data)} bytes, over the {LAMBDA_MAX_ZIP_BYTES} byte upload limit")
    return out_path, hashlib.sha256(data).hexdigest()


def _wait_function_active(clients: Clients, name: str, sleep) -> None:
    waited = 0
    while True:
        state_ = clients.lambda_.get_function_configuration(FunctionName=name).get("State")
        if state_ == "Active":
            return
        if state_ == "Failed" or waited >= POLL_TIMEOUT_S:
            raise Fatal(1, f"Lambda {name} is not Active (state {state_}); run ./cleanup.sh, then ./setup.sh")
        sleep(POLL_INTERVAL_S)
        waited += POLL_INTERVAL_S


def _ensure_lambda(
    clients: Clients, state: State, cfg: Config, hot: dict, sleep, build_dir: Path, sample_root: Path
) -> dict:
    rec = state.get("lambda")
    name = cfg.names.lambda_function
    env = lambda_env(cfg, state)
    if rec:
        if "update_lambda_env" in hot or "update_lambda_config" in hot:
            clients.lambda_.update_function_configuration(
                FunctionName=name, Timeout=LAMBDA_TIMEOUT_S, MemorySize=LAMBDA_MEMORY_MB, Environment={"Variables": env}
            )
            # Wait for the update to finish, so a later step or an immediate rerun doesn't hit
            # ResourceConflictException while it is still InProgress.
            _wait_function_updated(clients, name, sleep)
            print(f"  Lambda {name}: configuration updated")
            return state.record("lambda", **LAMBDA_SETTINGS)
        print(f"  reusing Lambda {name}")
        return rec
    zip_path, digest = build_lambda_zip(cfg, build_dir / "lambda" / "tool.zip", sample_root=sample_root)
    role_arn = state.get("tool_role")["arn"]
    code = zip_path.read_bytes()
    label = f"Lambda {name}"

    def adopt():
        fn = clients.lambda_.get_function(FunctionName=name)
        if not is_this_state(_tag_map(fn.get("Tags")), state):
            return None
        return fn["Configuration"]

    r, adopted = _create_or_adopt(
        label,
        lambda: _with_iam_retry(
            label,
            lambda: clients.lambda_.create_function(
                FunctionName=name,
                Runtime=LAMBDA_RUNTIME,
                Role=role_arn,
                Handler=LAMBDA_HANDLER,
                Code={"ZipFile": code},
                Timeout=LAMBDA_TIMEOUT_S,
                MemorySize=LAMBDA_MEMORY_MB,
                Environment={"Variables": env},
                Description="controlled-commerce sample gateway tool",
                Tags=state_tags(cfg.tags, state),
            ),
            sleep,
        ),
        adopt,
    )
    rec = state.record("lambda", name=name, arn=r["FunctionArn"], zipSha256=digest, **LAMBDA_SETTINGS)
    if not adopted:
        print(f"  created {label}")
    _wait_function_active(clients, name, sleep)
    if adopted:
        _converge_adopted_lambda(clients, r, name, role_arn, code, env, sleep)
    return rec


def _wait_function_updated(clients: Clients, name: str, sleep) -> None:
    waited = 0
    while True:
        status = clients.lambda_.get_function_configuration(FunctionName=name).get("LastUpdateStatus")
        if status in (None, "Successful"):
            return
        if status == "Failed" or waited >= POLL_TIMEOUT_S:
            raise Fatal(1, f"Lambda {name} update did not finish (status {status}); rerun ./setup.sh")
        sleep(POLL_INTERVAL_S)
        waited += POLL_INTERVAL_S


def _converge_adopted_lambda(
    clients: Clients, live: dict, name: str, role_arn: str, code: bytes, env: dict, sleep
) -> None:
    """An adopted function was created by a run that stopped early, possibly with other code or settings. Bring
    the code and configuration to what this run would have created."""
    if live.get("CodeSha256") != base64.b64encode(hashlib.sha256(code).digest()).decode():
        clients.lambda_.update_function_code(FunctionName=name, ZipFile=code)
        _wait_function_updated(clients, name, sleep)
        print(f"  Lambda {name}: code updated")
    settings = {"Role": role_arn, "Timeout": LAMBDA_TIMEOUT_S, "MemorySize": LAMBDA_MEMORY_MB}
    live_env = (live.get("Environment") or {}).get("Variables") or {}
    if any(live.get(k) != v for k, v in settings.items()) or live_env != env:
        clients.lambda_.update_function_configuration(FunctionName=name, Environment={"Variables": env}, **settings)
        _wait_function_updated(clients, name, sleep)
        print(f"  Lambda {name}: configuration updated")


# ---------- the step ----------


def recorded_config(state: State) -> Config | None:
    """The config the last setup applied, rebuilt from state (validated when it was recorded). Keys an older
    version of the sample recorded and this one no longer has (such as `endpoint_url`) are ignored."""
    data = state.data.get("config")
    if not isinstance(data, dict):
        return None
    known = {f.name for f in fields(Config)}
    try:
        return Config(
            **{**{k: v for k, v in data.items() if k in known}, "buyer_ids": tuple(data.get("buyer_ids") or ())}
        )
    except TypeError:
        return None


def run(
    cfg: Config,
    state: State,
    clients: Clients,
    pre,
    *,
    sleep=time.sleep,
    build_dir: Path | None = None,
    sample_root: Path = SAMPLE_ROOT,
) -> list[str]:
    """Create or reuse every Boto3 resource. `pre` is the preflight result (account, partition).

    Returns the hot-change action kinds that applied to this rerun.
    """
    build_dir = build_dir or sample_root / "build"
    old = recorded_config(state)
    if old is None:
        state.record_config(cfg)  # cold values and hash first, so a crash still blocks a cold-key change
    actions = plan_hot_changes(old, cfg, state, lambda_settings=LAMBDA_SETTINGS) if old else []
    hot = {a.kind: a for a in actions}
    names = cfg.names
    ctx = iam.IamContext(
        partition=pre.partition,
        region=cfg.region,
        account=pre.account,
        fallback_scopes=bool(state.data.get("fallbackScopes", False)),
    )
    try:
        print("Boto3 resources:")
        _ensure_role(clients, state, "gateway_role", names.gateway_role, *iam.gateway_role(names, ctx)[:2], cfg)
        if not (state.get("agent_role") or {}).get("policyApplied"):
            models = resolve_model_resources(clients, cfg, ctx)
            _ensure_role(clients, state, "agent_role", names.agent_role, *iam.agent_role(names, ctx, models)[:2], cfg)
            state.record("agent_role", modelResources=models)
        else:
            print(f"  reusing role {names.agent_role}")
        _ensure_role(
            clients, state, "tool_role", names.tool_role, *iam.tool_role(names, ctx, cfg.payment_manager_arn)[:2], cfg
        )
        _ensure_log_group(clients, state, cfg, hot, ctx)
        _ensure_table(clients, state, cfg, sleep)
        _ensure_table(clients, state, cfg, sleep, "cart_table")
        _ensure_lambda(clients, state, cfg, hot, sleep, build_dir, sample_root)
    except ClientError as e:
        meta = e.response.get("ResponseMetadata", {})
        message = redact_text(str(e.response.get("Error", {}).get("Message", "")))[:300]
        LOG.error(
            json.dumps(
                {"event": "aws_error", "op": e.operation_name, "code": _code(e), "request_id": meta.get("RequestId")}
            )
        )
        raise Fatal(
            1,
            f"{e.operation_name} failed: {_code(e) or 'error'}: {message} "
            f"(request {meta.get('RequestId')}); rerunning ./setup.sh is safe",
        ) from None
    except BotoCoreError as e:
        # Connection, DNS or timeout errors, and local parameter errors: no AWS response, so no code or request ID.
        LOG.error(json.dumps({"event": "aws_error", "error": type(e).__name__}))
        raise Fatal(
            1, f"an AWS call failed before AWS answered ({type(e).__name__}); rerunning ./setup.sh is safe"
        ) from None
    state.record_config(cfg)
    applied = [
        a.kind
        for a in actions
        if a.kind in ("create_table", "update_lambda_env", "update_lambda_config", "put_retention")
    ]
    return applied


def main(argv=None) -> int:
    from sample import config as config_mod
    from sample import logfile, preflight

    parser = argparse.ArgumentParser(description="Create the sample's Boto3 resources (setup step 1)")
    parser.add_argument("--config", default=str(SAMPLE_ROOT / "config.yaml"))
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    args = parser.parse_args(argv)
    try:
        cfg = config_mod.load(args.config)
        state = State(args.state)
        logfile.configure("setup-resources")
        sess = sdk.session(cfg.region)
        clients = make_clients(sess)
        pre = preflight.check(cfg, state, sts=sdk.client(sess, "sts"), control=clients.control)
        run(cfg, state, clients, pre)
        return 0
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
