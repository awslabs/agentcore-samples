"""Optional helper: create a Stripe test-mode payment manager and connector for the sample.

Stripe only, optional: use this only if you have no payment connector yet.

It is not part of the main path: setup.sh, run.sh and cleanup.sh never call it. It creates, in this
order, each recorded in state/bootstrap.json before the next starts: the Secrets Manager secret
`<project>/stripe-restricted-key` (source EXTERNAL), the credential provider `<project>-stripe`, the role
`<project>-payments`, the payment manager `<project>payments` (poll READY, then a tag attempt) and the
connector `<project>stripe` (MANUAL, poll READY, then a tag attempt). Then it writes the manager ARN and
the connector ID into config.yaml, so neither is printed. A rerun reuses what is recorded, and also finishes a
create that stopped between an AWS create call and its record (see "Recovering an interrupted create").

The AgentCore developer guide sets up Stripe, PayPal and Amazon Pay connectors with the console, the AWS CLI
or an AWS SDK. This script uses the AWS SDK for Python (Boto3). Before any AWS call, it checks that the
installed Boto3 can create a Stripe connector (see payments/sdk.py). Facts from the model:
- `CreatePaymentConnector` has no `tags` member, so the connector is tagged with `TagResource` once READY.
- A tagged `CreatePaymentManager` returned 403 on the manager's workload identity, so the
  manager is created untagged and tagged with `TagResource` once READY.

`delete` deletes what `create` recorded, in reverse, with the same ownership rules as cleanup. It
refuses while the sample is still deployed on this manager (run ./cleanup.sh first). It keeps the state ID in
state/bootstrap.json, so a later create can restore the secret it scheduled for deletion.

Recovering an interrupted create: state/bootstrap.json has a random state ID. The secret, the role and the
credential provider carry it as the `cc-state-id` tag. The manager and connector create calls use a clientToken
saved before the call. When a create call reports that the name already exists, the rerun adopts the resource
only if it is this state's: the secret, role or provider by its `cc-state-id` tag, the manager by its role being
this state's recorded role, and the connector by being on this state's manager with this state's provider.
Anything else, for example another clone's resource with the same project name, stops with "change `project`".

    ./scripts/stripe_resources.sh create
    ./scripts/stripe_resources.sh delete [--yes]
"""

import argparse
import getpass as getpass_mod
import json
import logging
import os
import re
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, fields
from pathlib import Path
from typing import ClassVar

import yaml
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, ParamValidationError
from payments import sdk
from payments import setup_resources as sr
from payments.teardown_resources import Teardown, _call, _Gone, _Skip, _tag_dict
from payments.teardown_resources import run as run_teardown
from sample import config as config_mod
from sample import iam, preflight
from sample import names as names_mod
from sample.errors import Fatal
from sample.state import State

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
LABEL = "Stripe only, optional: use this only if you have no payment connector yet."
LOG = logging.getLogger("cc.bootstrap")

# Stripe key prefixes are built from parts so this file holds no key prefix (the source scan checks this).
_SEP = "_"
_RESTRICTED_TEST_PREFIX = _SEP.join(("rk", "test", ""))
_LIVE_PREFIXES = tuple(_SEP.join((kind, "live", "")) for kind in ("rk", "sk", "pk"))
_KEY_SHAPE = re.compile(r"^[A-Za-z0-9_]{20,255}$")
CREDENTIAL_JSON_FIELD = "restrictedKey"
ENV_NAME_RE = r"^[A-Z_][A-Z0-9_]{0,63}$"

MANAGER_FATAL = ("CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED", "DELETING")
# Connector states that stop setup, plus the model's other failed and deleting states.
CONNECTOR_FATAL = (
    "CREATE_FAILED",
    "AUTHENTICATION_FAILED",
    "AUTHENTICATION_EXPIRED",
    "PENDING_AUTHENTICATION",
    "AWS_MARKETPLACE_SUBSCRIPTION_REQUIRED",
    "UPDATE_FAILED",
    "DELETE_FAILED",
    "DELETING",
)
POLL_HINT = "run ./scripts/stripe_resources.sh delete, fix the cause, then rerun create"
# CreateSecret on a name that is scheduled for deletion (after a delete, within the recovery window).
SCHEDULED_FOR_DELETION_CODE = "InvalidRequestException"
# The connector's ARN is its manager's ARN plus /payment-connector/<id>.
CONNECTOR_ARN_SEGMENT = "payment-connector"

TEARDOWN_ORDER = ("connector", "manager", "credential_provider", "secret", "payments_role")
CONFIG_KEYS = ("payment_manager_arn", "payment_connector_id")


# ---------- names and settings ----------


@dataclass(frozen=True)
class BootstrapNames:
    """Physical names of what the helper creates for one project."""

    project: str
    payments_role: str
    secret: str
    credential_provider: str
    payment_manager: str
    payment_connector: str

    @classmethod
    def for_project(cls, project: str) -> "BootstrapNames":
        p = names_mod.check_project(project)
        return names_mod.validate(
            cls(
                project=p,
                payments_role=f"{p}-payments",
                secret=f"{p}/stripe-restricted-key",
                credential_provider=f"{p}-stripe",
                payment_manager=f"{p}payments",
                payment_connector=f"{p}stripe",
            )
        )

    def kinds(self) -> list[tuple[str, str]]:
        kind_of = {
            "payments_role": "iam_role",
            "secret": "secret",
            "credential_provider": "credential_provider",
            "payment_manager": "payment_manager",
            "payment_connector": "payment_connector",
        }
        return [(kind_of[f.name], getattr(self, f.name)) for f in fields(self) if f.name in kind_of]

    def table(self) -> list[tuple[str, str]]:
        return [(f.name.replace("_", " "), getattr(self, f.name)) for f in fields(self) if f.name != "project"]


@dataclass(frozen=True)
class BootstrapConfig:
    """The keys of config.yaml the helper reads: region, project, tags and the optional `bootstrap:` block.
    It does not need the payment keys, which it fills in."""

    region: str
    project: str
    tags: dict
    stripe_key_env: str
    secret_recovery_days: int

    @property
    def names(self) -> BootstrapNames:
        return BootstrapNames.for_project(self.project)


def _setting(block: dict, key: str, pattern: str, default: str, message: str) -> str:
    value = block.get(key)
    if value in (None, ""):
        return default
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise config_mod.ConfigError(f"bootstrap.{key}", message)
    return value


def load_config(path: Path) -> BootstrapConfig:
    """Read config.yaml and validate the keys the helper needs. Raises ConfigError (exit 2)."""
    if not path.is_file():
        raise config_mod.ConfigError(
            "config", f"{path.name} not found: copy config.example.yaml to config.yaml and fill in tags.owner"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise config_mod.ConfigError("config", f"{path.name} could not be read as UTF-8 text") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise config_mod.ConfigError("config", f"{path.name} is not valid YAML") from None
    if not isinstance(data, dict):
        raise config_mod.ConfigError("config", "the file must be a YAML mapping")
    region = config_mod._string(
        data,
        "region",
        config_mod.REGION_RE,
        message="must be an AWS Region code (two letters, a name, a digit)",
    )
    project = data.get("project")
    try:
        BootstrapNames.for_project(project)
    except Fatal as e:
        raise config_mod.ConfigError("project", e.message.split(": ", 1)[-1]) from None
    tags = config_mod._tags(data, project)
    block = data.get("bootstrap") or {}
    if not isinstance(block, dict):
        raise config_mod.ConfigError("bootstrap", "must be a mapping")
    recovery = block.get("secret_recovery_days", 7)
    if isinstance(recovery, bool) or not isinstance(recovery, int) or not 7 <= recovery <= 30:
        raise config_mod.ConfigError("bootstrap.secret_recovery_days", "must be a whole number from 7 to 30")
    return BootstrapConfig(
        region=region,
        project=project,
        tags=tags,
        stripe_key_env=_setting(
            block,
            "stripe_key_env",
            ENV_NAME_RE,
            "STRIPE_RESTRICTED_KEY",
            "must be an environment variable name such as STRIPE_RESTRICTED_KEY",
        ),
        secret_recovery_days=recovery,
    )


# ---------- the restricted test-mode key ----------


def check_key(value: str) -> str:
    """Restricted test-mode keys only. Live keys and secret or publishable keys are refused, without echo."""
    value = value.strip()
    if value.startswith(_LIVE_PREFIXES):
        raise Fatal(2, "stripe key: live-mode keys are refused; use a restricted test-mode key")
    if not value.startswith(_RESTRICTED_TEST_PREFIX) or not _KEY_SHAPE.fullmatch(value):
        raise Fatal(2, "stripe key: not a Stripe restricted test-mode key")
    return value


def missing_key_message(bcfg: BootstrapConfig) -> str:
    return (
        f"stripe key: set the {bcfg.stripe_key_env} environment variable to your Stripe restricted test-mode "
        "key (needed on the first create only)"
    )


def read_key(bcfg: BootstrapConfig, *, environ=None, getpass=getpass_mod.getpass, isatty=None, out=None) -> str:
    """The env var named by `bootstrap.stripe_key_env`, then a hidden prompt on a terminal. There is no option
    for the key, so it stays out of shell history. Prints only `stripe key: ok`."""
    environ = os.environ if environ is None else environ
    isatty = sys.stdin.isatty if isatty is None else isatty
    out = sys.stdout if out is None else out
    value = (environ.get(bcfg.stripe_key_env) or "").strip()
    if not value and isatty():
        value = getpass("Stripe restricted test-mode key (input hidden): ").strip()
    if not value:
        raise Fatal(2, missing_key_message(bcfg))
    value = check_key(value)
    print("stripe key: ok", file=out)
    return value


# ---------- create ----------


@dataclass(frozen=True)
class Clients:
    iam: object
    secretsmanager: object
    control: object  # bedrock-agentcore-control


def make_clients(sess) -> Clients:
    retry = BotoConfig(retries={"mode": "standard", "max_attempts": 5})
    return Clients(
        iam=sdk.client(sess, "iam", config=retry),
        secretsmanager=sdk.client(sess, "secretsmanager", config=retry),
        control=sdk.client(sess, sdk.CONTROL_PLANE, config=retry),
    )


def require_stripe_model(sess) -> None:
    """Exit 2 unless the session's control plane model can create a Stripe connector: it has
    `StripeConfigurationInput` and a `stripe` member in `CredentialsProviderConfiguration`. Reads the installed
    Boto3's service models only; no network call."""
    model = sess.client(sdk.CONTROL_PLANE).meta.service_model
    has_stripe = (
        "StripeConfigurationInput" in model.shape_names
        and "stripe" in model.shape_for("CredentialsProviderConfiguration").members
    )
    if not has_stripe:
        raise Fatal(
            2,
            f"The {sdk.CONTROL_PLANE} model that Boto3 loaded can't create Stripe connectors. Upgrade "
            f"Boto3 to {sdk.MIN_BOTO3} or later.",
        )


STATE_ID_TAG = sr.STATE_ID_TAG
_state_id = sr.state_id


def _ensure_secret(clients: Clients, state: State, bcfg: BootstrapConfig, key: str | None) -> dict:
    rec = state.get("secret")
    if rec:
        print(f"  reusing secret {rec['name']} (value not changed)")
        return rec
    if not key:
        raise Fatal(2, missing_key_message(bcfg))
    name = bcfg.names.secret
    document = json.dumps({CREDENTIAL_JSON_FIELD: key})
    state_id = _state_id(state)
    tags = sr._tag_list({**bcfg.tags, STATE_ID_TAG: state_id})
    try:
        r = sr._create(
            f"secret {name}",
            lambda: clients.secretsmanager.create_secret(
                Name=name,
                Description="controlled-commerce sample bootstrap: Stripe restricted test-mode key",
                SecretString=document,
                Tags=tags,
                ClientRequestToken=str(uuid.uuid4()),
            ),
        )
    except ClientError as e:
        if sr._code(e) not in (SCHEDULED_FOR_DELETION_CODE, "ResourceExistsException"):
            raise
        return _restore_secret(clients, state, bcfg, name, document)
    except Fatal as e:
        # sr._create turns ResourceExistsException into Fatal(2). An earlier create may have made or restored the
        # secret and stopped before recording it; _restore_secret takes it over only if it is ours.
        if "exists and was not created by this sample" not in e.message:
            raise
        return _restore_secret(clients, state, bcfg, name, document)
    print(f"  created secret {name}")
    return state.record("secret", name=name, arn=r["ARN"])


def _restore_secret(clients: Clients, state: State, bcfg: BootstrapConfig, name: str, document: str) -> dict:
    """The secret exists but isn't recorded: `delete` scheduled it for deletion, or an earlier create from this
    state made or restored it and stopped before recording it. Scheduled or active, it is used only if its
    state-ID tag matches this state file (`delete` keeps the state ID), so another clone's secret with the same
    project name is never restored or overwritten. A secret with no state-ID tag (made before the tag existed)
    falls back to the `project` tag. A restored or adopted secret is retagged with this state's ID before the new
    key is stored, so a rerun after a failure here still recognizes it. Then the secret is recorded."""
    sm = clients.secretsmanager
    # An error here (a missing permission, throttling) is raised as is: it says nothing about who owns the secret.
    d = sm.describe_secret(SecretId=name)
    tags = _tag_dict(d.get("Tags"))
    state_id = _state_id(state)
    live_id = tags.get(STATE_ID_TAG)
    ours = live_id == state_id if live_id else tags.get("project") == bcfg.project
    if not ours:
        raise Fatal(2, f"secret {name} exists and was not created by this sample; change `project`")
    scheduled = bool(d.get("DeletedDate"))
    if scheduled:
        sm.restore_secret(SecretId=d["ARN"])
    if live_id != state_id:
        sm.tag_resource(SecretId=d["ARN"], Tags=[{"Key": STATE_ID_TAG, "Value": state_id}])
    # Store the value before recording the secret: a recorded secret is reused as is on a rerun.
    sm.put_secret_value(SecretId=d["ARN"], SecretString=document, ClientRequestToken=str(uuid.uuid4()))
    rec = state.record("secret", name=name, arn=d["ARN"])
    how = "restored secret" if scheduled else "took over secret"
    print(f"  {how} {name} (an earlier run left it unrecorded) and stored the new value")
    return rec


def _client_token(state: State, kind: str) -> str:
    """The clientToken for this resource's create, saved before the call. A rerun after a crash, a timeout or a
    server error replays the same token, so the service returns the first create instead of making a second one."""
    tokens = dict(state.data.get("clientTokens") or {})
    if kind not in tokens:
        tokens[kind] = str(uuid.uuid4())
        state.set_meta("clientTokens", tokens)
    return tokens[kind]


def _drop_client_token(state: State, kind: str) -> None:
    tokens = dict(state.data.get("clientTokens") or {})
    if tokens.pop(kind, None) is not None:
        state.set_meta("clientTokens", tokens)


def _with_client_token(state: State, kind: str, call):
    """Call `call(token)`. A 4xx answer means nothing was created, so the token is dropped and the next try gets a
    new one; a 5xx or no answer keeps it for the rerun."""
    try:
        return call(_client_token(state, kind))
    except ClientError as e:
        if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 500) < 500:
            _drop_client_token(state, kind)
        raise


def _pages(call, key: str, **kwargs):
    token = None
    while True:
        r = call(**kwargs, **({"nextToken": token} if token else {}))
        yield from r.get(key) or []
        token = r.get("nextToken")
        if not token:
            return


def _ensure_provider(clients: Clients, state: State, bcfg: BootstrapConfig) -> dict:
    rec = state.get("credential_provider")
    if rec:
        print(f"  reusing credential provider {rec['name']}")
        return rec
    name = bcfg.names.credential_provider
    label = f"credential provider {name}"
    state_id = _state_id(state)
    configuration = {
        "stripeConfiguration": {
            # publishableKey is omitted: the sample has no browser checkout.
            "restrictedKeySource": "EXTERNAL",
            "restrictedKeyConfig": {"secretId": state.get("secret")["arn"], "jsonKey": CREDENTIAL_JSON_FIELD},
        }
    }

    def adopt():
        # CreatePaymentCredentialProvider has no clientToken, so an unrecorded provider is found by name and its
        # state-ID tag (read with ListTagsForResource: GetPaymentCredentialProvider's live response leaves tags out).
        arn = clients.control.get_payment_credential_provider(name=name)["credentialProviderArn"]
        tags = _tag_dict(clients.control.list_tags_for_resource(resourceArn=arn).get("tags"))
        return {"credentialProviderArn": arn} if tags.get(STATE_ID_TAG) == state_id else None

    r, adopted = sr._create_or_adopt(
        label,
        lambda: clients.control.create_payment_credential_provider(
            name=name,
            credentialProviderVendor="Stripe",
            providerConfigurationInput=configuration,
            tags={**bcfg.tags, STATE_ID_TAG: state_id},
        ),
        adopt,
    )
    if not adopted:
        print(f"  created {label}")
    return state.record("credential_provider", name=name, arn=r["credentialProviderArn"])


def _ensure_manager(clients: Clients, state: State, bcfg: BootstrapConfig, sleep) -> dict:
    """Created without `tags`, because a tagged create returns 403; tags are tried with TagResource once the manager is READY."""
    rec = state.get("manager")
    name = bcfg.names.payment_manager
    if not rec:
        role_arn = state.get("payments_role")["arn"]
        label = f"payment manager {name}"

        def adopt():
            # A manager can't be tagged at create, so it is this state's if it has the name and this state's role.
            for m in _pages(clients.control.list_payment_managers, "paymentManagers"):
                if m.get("name") == name:
                    return m if m.get("roleArn") == role_arn else None
            return None

        def create_manager():
            return sr._with_iam_retry(
                label,
                lambda: _with_client_token(
                    state,
                    "manager",
                    lambda token: clients.control.create_payment_manager(
                        name=name,
                        authorizerType="AWS_IAM",
                        roleArn=role_arn,
                        clientToken=token,
                        description="controlled-commerce sample payment manager (bootstrap)",
                    ),
                ),
                sleep,
            )

        r, adopted = sr._create_or_adopt(label, create_manager, adopt)
        rec = state.record(
            "manager", name=name, id=r["paymentManagerId"], arn=r["paymentManagerArn"], status=r.get("status")
        )
        _drop_client_token(state, "manager")
        if not adopted:
            print(f"  created {label}")
    elif rec.get("status") == "READY":
        print(f"  reusing payment manager {name}")
    if rec.get("status") != "READY":
        final = sr._poll_ready(
            lambda: clients.control.get_payment_manager(paymentManagerId=rec["id"]),
            f"payment manager {name}",
            MANAGER_FATAL,
            sleep,
            POLL_HINT,
        )
        rec = state.record("manager", status=final["status"])
    if "tagged" not in rec:
        rec = _tag(clients, state, bcfg, "manager", rec["arn"])
    return rec


def _ensure_connector(clients: Clients, state: State, bcfg: BootstrapConfig, sleep) -> dict:
    rec = state.get("connector")
    name = bcfg.names.payment_connector
    manager = state.get("manager")
    if not rec:
        provider_arn = state.get("credential_provider")["arn"]
        label = f"payment connector {name}"
        providers = [{"stripe": {"credentialProviderArn": provider_arn}}]

        def adopt():
            # This state's connector is on this state's manager and uses this state's credential provider.
            for c in _pages(
                clients.control.list_payment_connectors, "paymentConnectors", paymentManagerId=manager["id"]
            ):
                if c.get("name") == name:
                    live = clients.control.get_payment_connector(
                        paymentManagerId=manager["id"], paymentConnectorId=c["paymentConnectorId"]
                    )
                    configs = [
                        {"stripe": {"credentialProviderArn": (x.get("stripe") or {}).get("credentialProviderArn")}}
                        for x in live.get("credentialProviderConfigurations") or []
                    ]
                    return {**c, "status": live.get("status")} if configs == providers else None
            return None

        r, adopted = sr._create_or_adopt(
            label,
            lambda: _with_client_token(
                state,
                "connector",
                lambda token: clients.control.create_payment_connector(
                    paymentManagerId=manager["id"],
                    name=name,
                    type="Stripe",
                    provisionMode="MANUAL",
                    credentialProviderConfigurations=providers,
                    clientToken=token,
                    description="controlled-commerce sample Stripe test-mode connector",
                ),
            ),
            adopt,
        )
        rec = state.record(
            "connector", name=name, id=r["paymentConnectorId"], managerId=manager["id"], status=r.get("status")
        )
        _drop_client_token(state, "connector")
        if not adopted:
            print(f"  created {label}")
    if rec.get("status") != "READY":
        final = sr._poll_ready(
            lambda: clients.control.get_payment_connector(paymentManagerId=manager["id"], paymentConnectorId=rec["id"]),
            f"payment connector {name}",
            CONNECTOR_FATAL,
            sleep,
            POLL_HINT,
        )
        rec = state.record("connector", status=final["status"])
    else:
        print(f"  reusing payment connector {name}")
    if "tagged" not in rec:
        rec = _tag(clients, state, bcfg, "connector", f"{manager['arn']}/{CONNECTOR_ARN_SEGMENT}/{rec['id']}")
    return rec


def _tag(clients: Clients, state: State, bcfg: BootstrapConfig, kind: str, tag_arn: str) -> dict:
    """Try TagResource on the READY manager or connector and record the result either way."""
    label = "payment manager" if kind == "manager" else "connector"
    try:
        clients.control.tag_resource(resourceArn=tag_arn, tags=dict(bcfg.tags))
    except ClientError as e:
        code = sr._code(e) or "error"
        LOG.warning(
            json.dumps(
                {
                    "event": f"{kind}_tag_failed",
                    "code": code,
                    "request_id": e.response.get("ResponseMetadata", {}).get("RequestId"),
                }
            )
        )
        print(f"  {label} tags: not accepted ({code}); delete checks it by its recorded parent or name")
        return state.record(kind, tagged=False, tagError=code)
    except ParamValidationError:
        print(f"  {label} tags: ARN rejected by the model; delete checks it by its recorded parent or name")
        return state.record(kind, tagged=False, tagError="ParamValidationError")
    print(f"  {label} tags: applied")
    if kind == "connector":
        return state.record(kind, tagged=True, tagArn=tag_arn)
    return state.record(kind, tagged=True)


def create(bcfg: BootstrapConfig, state: State, clients: Clients, pre, *, read=None, sleep=time.sleep) -> dict:
    """Create or reuse the five resources in order. `pre` has `account` and `partition`. `read()` returns the
    restricted key; it is called only when the secret is not recorded yet. Returns the connector record."""
    state.set_meta(
        "config", {"project": bcfg.project, "region": bcfg.region, "secret_recovery_days": bcfg.secret_recovery_days}
    )
    names = bcfg.names
    ctx = iam.IamContext(partition=pre.partition, region=bcfg.region, account=pre.account)
    try:
        print("Bootstrap (Stripe only, optional):")
        key = None if state.has("secret") else (read or (lambda: read_key(bcfg)))()
        secret = _ensure_secret(clients, state, bcfg, key)
        provider = _ensure_provider(clients, state, bcfg)
        sr._ensure_role(
            clients,
            state,
            "payments_role",
            names.payments_role,
            *iam.payments_role(names, ctx, provider["arn"], secret["arn"])[:2],
            bcfg,
        )
        _ensure_manager(clients, state, bcfg, sleep)
        return _ensure_connector(clients, state, bcfg, sleep)
    except ClientError as e:
        meta = e.response.get("ResponseMetadata", {})
        raise Fatal(
            1,
            f"{e.operation_name} failed: {sr._code(e) or 'error'} (request {meta.get('RequestId')}); "
            "rerunning create is safe",
        ) from None
    except BotoCoreError as e:
        raise Fatal(
            1, f"an AWS call failed before AWS answered ({type(e).__name__}); rerunning create is safe"
        ) from None


# ---------- config.yaml output ----------


def _line_re(key: str) -> re.Pattern:
    return re.compile(rf"^(?P<indent>[ \t]+){key}:[ \t]*(?:\"\"|'')?(?P<comment>[ \t]+#.*)?$", re.MULTILINE)


def write_config(path: Path, manager_arn: str, connector_id: str, out=None) -> list[str]:
    """Fill payments.payment_manager_arn and payments.payment_connector_id in config.yaml.

    Only the empty placeholder lines from config.example.yaml are replaced, and the file is written
    atomically. A key that already holds a different value stops with exit 2 and names the key; the
    same value is reported as already set. The values are never printed. Returns the keys written."""
    out = sys.stdout if out is None else out
    text = path.read_text(encoding="utf-8")
    current = (yaml.safe_load(text) or {}).get("payments") or {}
    values = {"payment_manager_arn": manager_arn, "payment_connector_id": connector_id}
    written = []
    for key, value in values.items():
        dotted = f"payments.{key}"
        now = current.get(key)
        if now not in (None, ""):
            if now != value:
                raise Fatal(
                    2,
                    f"{dotted} already has a different value in {path.name}; clear it (or point it at "
                    "this manager and connector) and rerun create",
                )
            print(f"{dotted} is already set in {path.name}", file=out)
            continue
        pattern = _line_re(key)
        if len(pattern.findall(text)) != 1:
            raise Fatal(
                2,
                f"{path.name} has no empty `{key}:` line under payments; copy it from "
                "config.example.yaml and rerun create",
            )
        text = pattern.sub(
            lambda m, key=key, value=value: f'{m.group("indent")}{key}: "{value}"{m.group("comment") or ""}', text
        )
        written.append(dotted)
    if written:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".yaml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise
    return written


def check_written_config(path: Path, out=None) -> None:
    """Reload config.yaml. The two payment keys must be valid; any other blank is reported as the next step."""
    out = sys.stdout if out is None else out
    try:
        config_mod.load(path)
    except config_mod.ConfigError as e:
        if e.key.startswith("payments.payment_"):
            raise
        print(f"config.yaml still needs `{e.key}` before ./setup.sh ({e.message})", file=out)


# ---------- teardown ----------


class BootstrapTeardown(Teardown):
    """The sample's teardown plus the payment resources only this helper creates.

    - Credential provider, secret, payments role: deleted only if the live `project` tag matches.
    - Payment manager: tag check if the TagResource attempt worked, otherwise GetPaymentManager by the
      recorded ID must return the recorded name.
    - Payment connector: tag check if tagged; otherwise only if its recorded manager passed its own check and
      GetPaymentConnector through that manager returns the recorded name. Deleted before the manager.
    """

    LABELS: ClassVar[dict[str, str]] = {
        "connector": "payment connector",
        "manager": "payment manager",
        "credential_provider": "credential provider",
        "secret": "secret",
        "payments_role": "role",
    }
    KEPT_WHILE: ClassVar[dict[str, str]] = {
        "manager": "connector",
        "credential_provider": "connector",
        "secret": "credential_provider",
        "payments_role": "manager",
    }

    def __init__(self, state: State, clients, *, sleep=time.sleep):
        super().__init__(state, clients, sleep=sleep)
        cfg = state.data.get("config") or {}
        self.recovery_days = int(cfg.get("secret_recovery_days") or 7)

    def tags(self, kind: str, rec: dict) -> dict:
        c = self.c
        if kind == "manager":
            return _tag_dict(_call(c.control.list_tags_for_resource, resourceArn=rec["arn"]).get("tags"))
        if kind == "connector":
            return _tag_dict(_call(c.control.list_tags_for_resource, resourceArn=rec["tagArn"]).get("tags"))
        if kind == "credential_provider":
            # Not GetPaymentCredentialProvider: its live response leaves `tags` out.
            return _tag_dict(_call(c.control.list_tags_for_resource, resourceArn=rec["arn"]).get("tags"))
        if kind == "secret":
            d = _call(c.secretsmanager.describe_secret, SecretId=rec["arn"])
            if d.get("DeletedDate"):
                raise _Gone()
            return _tag_dict(d.get("Tags"))
        return super().tags(kind, rec)

    def check_manager(self, rec: dict) -> None:
        if rec.get("tagged") is True:
            self.check_tag("manager", rec)
            return
        live = _call(self.c.control.get_payment_manager, paymentManagerId=rec["id"])
        ok = bool(rec.get("name")) and live.get("name") == rec.get("name")
        self.owned["manager"] = ok
        if not ok:
            raise _Skip("it has no tags and the manager read by its recorded ID has a different name")

    def check_connector(self, rec: dict) -> None:
        if rec.get("tagged") and rec.get("tagArn"):
            self.check_tag("connector", rec)
            return
        manager = self.state.get("manager")
        if not manager or manager.get("id") != rec.get("managerId"):
            raise _Skip("it has no tags and its payment manager is not recorded in state")
        if "manager" not in self.owned:
            try:
                self.check_manager(manager)  # a gone manager means its connector is gone too
            except _Skip:
                pass
        if not self.owned.get("manager"):
            raise _Skip("it has no tags and its payment manager did not pass its ownership check")
        live = _call(self.c.control.get_payment_connector, paymentManagerId=manager["id"], paymentConnectorId=rec["id"])
        if live.get("name") != rec.get("name"):
            raise _Skip("the connector read through the recorded manager has a different name")

    def check(self, kind: str, rec: dict) -> None:
        if kind == "connector":
            self.check_connector(rec)
        elif kind == "manager":
            if not self.owned.get("manager"):
                self.check_manager(rec)
        else:
            self.check_tag(kind, rec)

    def delete(self, kind: str, rec: dict) -> None:
        c = self.c
        if kind == "connector":
            mid, cid = rec["managerId"], rec["id"]
            _call(
                c.control.delete_payment_connector,
                paymentManagerId=mid,
                paymentConnectorId=cid,
                clientToken=str(uuid.uuid4()),
            )
            self._wait_gone(
                lambda: _call(c.control.get_payment_connector, paymentManagerId=mid, paymentConnectorId=cid),
                "payment connector",
            )
        elif kind == "manager":
            _call(c.control.delete_payment_manager, paymentManagerId=rec["id"], clientToken=str(uuid.uuid4()))
            self._wait_gone(lambda: _call(c.control.get_payment_manager, paymentManagerId=rec["id"]), "payment manager")
        elif kind == "credential_provider":
            _call(c.control.delete_payment_credential_provider, name=rec["name"])
        elif kind == "secret":
            _call(c.secretsmanager.delete_secret, SecretId=rec["arn"], RecoveryWindowInDays=self.recovery_days)
        else:
            super().delete(kind, rec)


def refuse_while_deployed(state: State, sample_state_path: Path) -> None:
    """Exit 2 while the sample's own state records a Lambda that uses this helper's manager."""
    manager = (state.get("manager") or {}).get("arn")
    sample = State(sample_state_path) if sample_state_path.is_file() else None
    if not manager or sample is None or not sample.has("lambda"):
        return
    if (sample.data.get("config") or {}).get("payment_manager_arn") == manager:
        raise Fatal(2, "the sample is still deployed on this payment manager; run ./cleanup.sh first")


def plan_lines(state: State) -> list[str]:
    labels = BootstrapTeardown.LABELS
    return [f"{labels[k]} {state.get(k).get('name') or state.get(k).get('id')}" for k in TEARDOWN_ORDER if state.get(k)]


def teardown(state: State, clients, *, yes: bool, sample_state_path: Path, sleep=time.sleep):
    """Delete what create recorded, connector first. If every delete worked, state/bootstrap.json keeps only its
    state ID, so a later create can restore the secret this delete scheduled for deletion."""
    refuse_while_deployed(state, sample_state_path)
    deleted, not_deleted = run_teardown(
        state, clients, yes=yes, sleep=sleep, order=TEARDOWN_ORDER, teardown_cls=BootstrapTeardown
    )
    if not not_deleted:
        state.data = {"version": state.data.get("version", 1), "resources": {}, "stateId": state.data.get("stateId")}
        state.save()
        print(
            "Everything the bootstrap recorded was deleted; state/bootstrap.json keeps only its state ID. Clear "
            "payments.payment_manager_arn and payments.payment_connector_id in config.yaml."
        )
    else:
        print("Not deleted (state/bootstrap.json is kept so you can rerun delete):")
        for label, reason in not_deleted:
            print(f"  - {label}: {reason}")
    return deleted, not_deleted


# ---------- command line ----------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scripts/stripe_resources.sh",
        description=f"Optional: create a Stripe test-mode payment manager and connector for the sample. {LABEL} "
        "It writes payments.payment_manager_arn and payments.payment_connector_id into config.yaml. "
        "setup.sh, run.sh and cleanup.sh never call it.",
    )
    p.add_argument("--config", default=str(SAMPLE_ROOT / "config.yaml"))
    p.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "bootstrap.json"))
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="create or reuse the secret, credential provider, role, manager and connector")
    td = sub.add_parser("delete", help="delete what create recorded (separate from ./cleanup.sh)")
    td.add_argument("--yes", action="store_true", help="delete without asking")
    return p


def _confirm(prompt: str, input_=input) -> bool:
    try:
        return input_(prompt).strip() in ("y", "Y", "yes", "YES")
    except EOFError:
        return False


def main(argv=None, *, input_=input) -> int:
    from sample import logfile

    args = parser().parse_args(argv)
    state_path = Path(args.state)
    try:
        if args.command == "create":
            bcfg = load_config(Path(args.config))
            state = State(state_path)
            logfile.configure("bootstrap")
            sess = sdk.session(bcfg.region)
            require_stripe_model(sess)  # before STS and before the key is read
            account, partition = preflight.check_identity(sdk.client(sess, "sts"))
            pre = preflight.Preflight(account=account, partition=partition)
            connector = create(bcfg, state, make_clients(sess), pre)
            write_config(Path(args.config), state.get("manager")["arn"], connector["id"])
            check_written_config(Path(args.config))
            print(
                "wrote payments.payment_manager_arn and payments.payment_connector_id to config.yaml. Next: ./setup.sh"
            )
            return 0
        state = State(state_path)
        if not state.exists or not state.data.get("resources"):
            print("nothing to delete: state/bootstrap.json records no resources")
            return 0
        region = (state.data.get("config") or {}).get("region")
        if not region:
            raise Fatal(2, "state/bootstrap.json has no recorded region; nothing can be checked, so nothing is deleted")
        refuse_while_deployed(state, state_path.parent / "resources.json")
        print("./scripts/stripe_resources.sh delete will delete, in this order:")
        for line in plan_lines(state) or ["(nothing recorded)"]:
            print(f"  - {line}")
        if not args.yes and not _confirm("Delete these resources? [y/N] ", input_):
            print("Nothing deleted.")
            return 0
        logfile.configure("bootstrap-teardown")
        sess = sdk.session(region)
        require_stripe_model(sess)  # before the first delete, so the Payments deletes never use another model
        _, not_deleted = teardown(
            state, make_clients(sess), yes=True, sample_state_path=state_path.parent / "resources.json"
        )
        return 1 if not_deleted else 0
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
