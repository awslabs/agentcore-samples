"""What ./setup.sh runs: one idempotent command.

0 preflight -> 1 Boto3 resources -> 2 CLI transactionSearch setting -> 3 CLI project (generate or set
the mode) -> 4 agentcore deploy -> 5 resolve deployed IDs, check the Runtime role and tags ->
6 Cedar policies -> 7 unsigned gateway call must get 401 -> 8 summary.
Rerunning after a hot-key change applies only that change; a cold-key change stops at preflight.
AWS call logs (operation, HTTP status, request ID, latency; never parameters) go to logs/.
"""

import argparse
import sys
from pathlib import Path

from payments import sdk, setup_resources

from sample import cli_project, logfile, policies, preflight
from sample import config as config_mod
from sample.errors import Fatal
from sample.state import State

SAMPLE_ROOT = Path(__file__).resolve().parent.parent


def summary(cfg) -> str:
    rows = "\n".join(f"  {resource:<22} {name}" for resource, name in cfg.names.table())
    ts = "may turn on" if cfg.transaction_search else "leaves alone"
    return (
        f"\nSetup complete (policy mode {cfg.policy_mode}, cart cap {cfg.cart_limit_usd} USD, per-buyer daily limit "
        f"{cfg.per_buyer_daily_usd or 'off'}).\nResources:\n{rows}\n"
        "Account-level changes: `agentcore deploy` creates the CDK bootstrap stack if it is missing, and "
        f"{ts} CloudWatch Transaction Search for the account and region (observability.transaction_search).\n"
        "Next: ./run.sh"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Set up the controlled-commerce sample")
    parser.add_argument("--config", default=str(SAMPLE_ROOT / "config.yaml"))
    parser.add_argument("--state", default=str(SAMPLE_ROOT / "state" / "resources.json"))
    args = parser.parse_args(argv)
    try:
        cfg = config_mod.load(args.config)
        state = State(args.state)
        logfile.configure("setup")
        sess = sdk.session(cfg.region)
        clients = setup_resources.make_clients(sess)
        pre = preflight.check(cfg, state, sts=sdk.client(sess, "sts"), control=clients.control)
        print("preflight: ok")
        setup_resources.run(cfg, state, clients, pre)
        cli = cli_project.Cli(cfg)
        cli_project.transaction_search_record(cfg, state, cli)
        cli_project.generate(cfg, state, cli)
        cli_project.deploy(cli)
        cli_project.resolve(cfg, state, cli, clients.control)
        code = policies.main(["apply", "--config", args.config, "--state", args.state])
        if code:
            return code
        preflight.verify_gateway_auth((State(args.state).get("gateway") or {}).get("url", ""))
        print(summary(cfg))
        return 0
    except Fatal as e:
        print(e.message, file=sys.stderr)
        return int(e.code)


if __name__ == "__main__":
    sys.exit(main())
