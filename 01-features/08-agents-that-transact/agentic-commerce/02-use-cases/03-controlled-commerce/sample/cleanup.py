"""What ./cleanup.sh runs. Deletes only what state/resources.json recorded.

1 Cedar policies, forbid first, by recorded ID and only with a recorded policy engine (policies
cannot be tagged) -> 2 `agentcore remove all --yes` then `agentcore deploy --yes` (Runtime, gateway,
target, policy engine) -> 3 the Runtime's log groups, by recorded runtime ID -> 4 Boto3 resources
with the per-type ownership rule (payments/teardown_resources.py) -> 5 restore the CLI
transactionSearch setting -> 6 report what is left on purpose -> 7 remove build/, state/resources.json
and state/last-run.json only if every delete succeeded, then state/ if it is empty. The payment manager
and connector come from config and are never deleted; state/bootstrap.json (the optional bootstrap
helper's record) is never touched. The AWS call logs in logs/ are kept.

    python -m sample.cleanup --plan    # print what would be deleted
    python -m sample.cleanup --yes     # delete it
"""

import argparse
import shutil
import sys
import time
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from payments import teardown_resources
from payments.setup_resources import recorded_config

from sample import cli_project, logfile, policies
from sample.errors import Fatal
from sample.state import State

SAMPLE_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_LOG_PREFIX = "/aws/bedrock-agentcore/runtimes/"
STATE_FILES = ("resources.json", "last-run.json")
LEFT_ON_PURPOSE = (
    "the payment manager and payment connector named in config.yaml (this sample never creates or deletes them)",
    "the CDK bootstrap stack (CDKToolkit), which other projects can share",
    "the account's CloudWatch Transaction Search state",
    "workload identities the service created and the sample did not record",
    "test-mode payment intents in CREATED; they never moved money, and CancelPaymentIntent can cancel them",
)


def plan_lines(state: State) -> list[str]:
    lines = []
    for p in sorted((state.get("policies") or {}).get("items") or [], key=lambda e: -e.get("order", 0)):
        lines.append(f"policy {p['name']}")
    if state.has("cli_project"):
        lines.append("AgentCore CLI project: runtime, gateway, gateway target, policy engine")
    if state.has("runtime"):
        lines.append(f"log groups {RUNTIME_LOG_PREFIX}<recorded runtime ID>*")
    for kind in teardown_resources.ORDER:
        rec = state.get(kind)
        if rec:
            lines.append(f"{teardown_resources.LABELS[kind]} {rec.get('name') or rec.get('id')}")
    if state.has("transaction_search"):
        lines.append("restore the CLI transactionSearch setting")
    return lines


def delete_policies(state: State, policy_client, deleted: list, not_deleted: list) -> None:
    items = (state.get("policies") or {}).get("items") or []
    if not items:
        return
    engine = (state.get("policy_engine") or {}).get("id")
    if not engine:
        not_deleted += [(f"policy {p['name']}", "no policy engine is recorded in state") for p in items]
        return
    done, failed = policies.delete_all(policy_client, engine, items)
    deleted += [f"policy {n}" for n in done]
    not_deleted += [(f"policy {n}", reason) for n, reason in failed]
    if failed:
        left = {n for n, _ in failed}
        state.record("policies", items=[p for p in items if p["name"] in left])
    else:
        state.forget("policies")


def remove_cli_project(state: State, cli, deleted: list, not_deleted: list) -> None:
    if not state.has("cli_project"):
        return
    if (state.get("policies") or {}).get("items") and (state.get("policy_engine") or {}).get("id"):
        # Removing the project deletes the policy engine, which would orphan the policies that failed to delete
        # and forget the engine they need. Keep both so a rerun of ./cleanup.sh can finish.
        not_deleted.append(
            (
                "AgentCore CLI project resources (runtime, gateway, target, policy engine)",
                "kept until every Cedar policy is deleted; rerun ./cleanup.sh",
            )
        )
        return
    try:
        cli_project.remove(cli)
    except Fatal as e:
        not_deleted.append(("AgentCore CLI project resources", e.message))
        return
    deleted.append("AgentCore CLI project resources (runtime, gateway, target, policy engine)")
    for kind in ("gateway", "policy_engine", "cli_project"):
        state.forget(kind)


def delete_runtime_log_groups(state: State, logs, deleted: list, not_deleted: list) -> None:
    runtime = state.get("runtime")
    if not runtime:
        return
    if state.has("cli_project"):
        not_deleted.append((f"log groups {RUNTIME_LOG_PREFIX}{runtime['id']}*", "the Runtime was not removed"))
        return
    prefix = f"{RUNTIME_LOG_PREFIX}{runtime['id']}"
    try:
        token = None
        while True:
            page = logs.describe_log_groups(logGroupNamePrefix=prefix, **({"nextToken": token} if token else {}))
            for group in page.get("logGroups") or []:
                try:
                    logs.delete_log_group(logGroupName=group["logGroupName"])
                except ClientError as e:
                    if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                        raise
                deleted.append(f"log group {group['logGroupName']}")
            token = page.get("nextToken")
            if not token:
                break
    except ClientError as e:
        not_deleted.append((f"log groups {prefix}*", e.response.get("Error", {}).get("Code", "error")))
        return
    except BotoCoreError as e:
        not_deleted.append((f"log groups {prefix}*", type(e).__name__))
        return
    state.forget("runtime")


def restore_setting(state: State, cli, notes: list, not_deleted: list) -> None:
    if not state.has("transaction_search"):
        return
    try:
        notes.append(cli_project.transaction_search_restore(state, cli))
    except Fatal as e:
        not_deleted.append(("CLI transactionSearch setting", e.message))
        return
    state.forget("transaction_search")


def run(state: State, *, cli, policy_client, logs, clients, sample_root: Path = SAMPLE_ROOT, sleep=time.sleep):
    """Run cleanup steps 1 to 7. Returns (deleted, not_deleted, notes)."""
    deleted: list = []
    not_deleted: list = []
    notes: list = []
    print("Cleanup:")
    delete_policies(state, policy_client, deleted, not_deleted)
    remove_cli_project(state, cli, deleted, not_deleted)
    delete_runtime_log_groups(state, logs, deleted, not_deleted)
    d, nd = teardown_resources.run(state, clients, yes=True, sleep=sleep)
    deleted += d
    not_deleted += nd
    restore_setting(state, cli, notes, not_deleted)
    print("\nLeft in place on purpose:")
    for item in LEFT_ON_PURPOSE:
        print(f"  - {item}")
    for note in notes:
        print(f"  {note}")
    if not_deleted:
        print("\nNot deleted (state/ and build/ are kept so you can rerun ./cleanup.sh):")
        for label, reason in not_deleted:
            print(f"  - {label}: {reason}")
    else:
        if (sample_root / "build").is_dir():
            shutil.rmtree(sample_root / "build")
        folder = state.path.parent
        for name in {state.path.name, *STATE_FILES}:
            (folder / name).unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        print(
            "\nEverything recorded was deleted; build/ and the state files were removed. AWS call logs stay in logs/."
        )
    return deleted, not_deleted, notes


def main(argv=None) -> int:
    import boto3
    from payments.setup_resources import make_clients

    from sample import config as config_mod

    parser = argparse.ArgumentParser(description="Delete everything the sample's setup recorded")
    parser.add_argument("--config", default=str(SAMPLE_ROOT / "config.yaml"))
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", action="store_true", help="print what would be deleted")
    group.add_argument("--yes", action="store_true", help="delete it")
    args = parser.parse_args(argv)
    try:
        state = State(args.state)
        if not state.exists:
            print("nothing to clean up: state/resources.json not found")
            return 0
        if args.plan:
            print("./cleanup.sh will delete, in this order:")
            for line in plan_lines(state) or ["(nothing recorded)"]:
                print(f"  - {line}")
            return 0
        cfg = recorded_config(state) or config_mod.load(args.config)
        logfile.configure("cleanup")
        # No Payments call during cleanup, so a plain session is enough.
        clients = make_clients(boto3.Session(region_name=cfg.region))
        _, not_deleted, _ = run(
            state, cli=cli_project.Cli(cfg), policy_client=policies.make_client(cfg), logs=clients.logs, clients=clients
        )
        return 1 if not_deleted else 0
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
