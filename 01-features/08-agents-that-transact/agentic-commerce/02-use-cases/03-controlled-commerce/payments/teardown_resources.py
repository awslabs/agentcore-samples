"""Cleanup step 4: delete the Boto3-created resources, by recorded ID, with an ownership check.

Each resource (Lambda, its log group, the two tables, the three roles) is deleted only if its live
`project` tag equals the recorded project. A role is kept while the resource that uses it is kept
(`KEPT_WHILE`). The CLI-managed gateway and Runtime are not in that rule: if `agentcore remove all`
failed, the Lambda and the gateway and agent roles are still deleted, and a rerun of ./cleanup.sh
retries the CLI removal. NotFound means "already gone". Any other error is reported and the rest
continue; the caller exits 1 and keeps state/.

The payment manager and connector come from config and are never deleted here. The optional bootstrap
helper in scripts/ subclasses `Teardown` for the payment resources it created.

    python -m payments.teardown_resources --yes
"""

import argparse
import sys
import time
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from sample.errors import Fatal
from sample.state import State

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
NOT_FOUND = frozenset({"ResourceNotFoundException", "NoSuchEntity", "NotFoundException"})
ORDER = ("lambda", "lambda_log_group", "spend_table", "cart_table", "gateway_role", "agent_role", "tool_role")
LABELS = {
    "lambda": "Lambda",
    "lambda_log_group": "log group",
    "spend_table": "table",
    "cart_table": "table",
    "gateway_role": "role",
    "agent_role": "role",
    "tool_role": "role",
}
# A resource is kept while the one it serves is kept: deleting it would fail or break that resource.
KEPT_WHILE = {"tool_role": "lambda"}
POLL_INTERVAL_S = 5
POLL_TIMEOUT_S = 300


class _Gone(Exception):
    """The resource no longer exists."""


class _Skip(Exception):
    """Ownership could not be proven; the resource is left in place."""


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _call(fn, **kwargs):
    try:
        return fn(**kwargs)
    except ClientError as e:
        if _code(e) in NOT_FOUND:
            raise _Gone() from None
        raise


def _tag_dict(tags) -> dict:
    if isinstance(tags, dict):
        return tags
    return {t.get("Key"): t.get("Value") for t in tags or []}


class Teardown:
    LABELS = LABELS
    KEPT_WHILE = KEPT_WHILE

    def __init__(self, state: State, clients, *, sleep=time.sleep):
        self.state = state
        self.c = clients
        self.sleep = sleep
        cfg = state.data.get("config") or {}
        self.project = cfg.get("project") or (state.data.get("coldValues") or {}).get("project")
        self.owned: dict[str, bool] = {}

    # ----- ownership -----

    def tags(self, kind: str, rec: dict) -> dict:
        c = self.c
        if kind == "lambda":
            return _tag_dict(_call(c.lambda_.list_tags, Resource=rec["arn"]).get("Tags"))
        if kind == "lambda_log_group":
            return _tag_dict(_call(c.logs.list_tags_for_resource, resourceArn=rec["arn"]).get("tags"))
        if kind in ("spend_table", "cart_table"):
            return _tag_dict(_call(c.dynamodb.list_tags_of_resource, ResourceArn=rec["arn"]).get("Tags"))
        return _tag_dict(_call(c.iam.list_role_tags, RoleName=rec["name"]).get("Tags"))

    def check_tag(self, kind: str, rec: dict) -> None:
        tags = self.tags(kind, rec)
        ok = bool(self.project) and tags.get("project") == self.project
        self.owned[kind] = ok
        if not ok:
            raise _Skip(f"its project tag is not {self.project!r}")

    def check(self, kind: str, rec: dict) -> None:
        """Raise _Skip unless this sample owns the resource. Subclasses add untaggable kinds."""
        self.check_tag(kind, rec)

    # ----- deletes -----

    def _wait_gone(self, get, label: str) -> None:
        waited = 0
        while True:
            try:
                status = get().get("status")
            except _Gone:
                return
            if status == "DELETE_FAILED":
                raise RuntimeError(f"{label} reached DELETE_FAILED")
            if waited >= POLL_TIMEOUT_S:
                raise RuntimeError(f"{label} still exists after {POLL_TIMEOUT_S} s (status {status})")
            self.sleep(POLL_INTERVAL_S)
            waited += POLL_INTERVAL_S

    def delete(self, kind: str, rec: dict) -> None:
        c = self.c
        if kind == "lambda":
            _call(c.lambda_.delete_function, FunctionName=rec["name"])
        elif kind == "lambda_log_group":
            _call(c.logs.delete_log_group, logGroupName=rec["name"])
        elif kind in ("spend_table", "cart_table"):
            _call(c.dynamodb.delete_table, TableName=rec["name"])

            # Wait, so an immediate ./setup.sh does not hit ResourceInUseException on the same name.
            def table_status():
                table = _call(c.dynamodb.describe_table, TableName=rec["name"]).get("Table") or {}
                return {"status": table.get("TableStatus")}

            self._wait_gone(table_status, "table")
        else:
            for policy in _call(c.iam.list_role_policies, RoleName=rec["name"]).get("PolicyNames") or []:
                _call(c.iam.delete_role_policy, RoleName=rec["name"], PolicyName=policy)
            _call(c.iam.delete_role, RoleName=rec["name"])

    def one(self, kind: str, rec: dict, deleted: list, not_deleted: list) -> None:
        label = f"{self.LABELS[kind]} {rec.get('name') or rec.get('id')}"
        user = self.KEPT_WHILE.get(kind)
        if user and self.state.has(user):
            reason = f"the {self.LABELS[user]} that uses it was not deleted"
            not_deleted.append((label, reason))
            print(f"  WARNING: not deleting {label}: {reason}")
            return
        try:
            self.check(kind, rec)
            self.delete(kind, rec)
            deleted.append(label)
            print(f"  deleted {label}")
        except _Gone:
            deleted.append(f"{label} (already gone)")
            print(f"  {label}: already gone")
        except _Skip as e:
            not_deleted.append((label, str(e)))
            print(f"  WARNING: not deleting {label}: {e}")
            return
        except (ClientError, BotoCoreError) as e:
            reason = (_code(e) if isinstance(e, ClientError) else "") or type(e).__name__
            not_deleted.append((label, reason))
            print(f"  ERROR: {label}: {reason}")
            return
        except RuntimeError as e:
            not_deleted.append((label, str(e)))
            print(f"  ERROR: {label}: {e}")
            return
        self.state.forget(kind)


def run(
    state: State, clients, *, yes: bool, sleep=time.sleep, order: tuple = ORDER, teardown_cls=Teardown
) -> tuple[list[str], list[tuple[str, str]]]:
    """Delete in `order` (cleanup step 4). Returns (deleted, not_deleted with reasons)."""
    if not yes:
        raise Fatal(2, "teardown deletes AWS resources; pass --yes (./cleanup.sh asks first)")
    td = teardown_cls(state, clients, sleep=sleep)
    if not td.project:
        raise Fatal(2, "state has no recorded project; nothing can be checked, so nothing is deleted")
    deleted: list[str] = []
    not_deleted: list[tuple[str, str]] = []
    for kind in order:
        rec = state.get(kind)
        if rec:
            td.one(kind, rec, deleted, not_deleted)
    return deleted, not_deleted


def main(argv=None) -> int:
    import boto3
    from sample import logfile

    from payments.setup_resources import make_clients

    parser = argparse.ArgumentParser(description="Delete the sample's Boto3 resources (cleanup step 4)")
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    parser.add_argument("--yes", action="store_true", help="confirm the deletes")
    args = parser.parse_args(argv)
    try:
        state = State(args.state)
        cfg = state.data.get("config") or {}
        if not cfg.get("region"):
            raise Fatal(2, "state has no recorded config; nothing to tear down")
        if not args.yes:
            raise Fatal(2, "teardown deletes AWS resources; pass --yes (./cleanup.sh asks first)")
        logfile.configure("teardown")
        # No Payments call here, so a plain session is enough.
        _, not_deleted = run(state, make_clients(boto3.Session(region_name=cfg["region"])), yes=args.yes)
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)
    return 1 if not_deleted else 0


if __name__ == "__main__":
    sys.exit(main())
