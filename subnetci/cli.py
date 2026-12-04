"""Command line: ``subnetci run``, ``subnetci init``, ``subnetci check``."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__
from .config import ConfigError, load

STARTER = '''# SubnetCI config: a throwaway localnet, your neurons, and what must hold.
# Placeholders in commands: {python} {endpoint} {netuid} {wallet} {hotkey} {wallet_path} {port} {name} {workdir} {host}
# (also exported as SUBNETCI_ENDPOINT, SUBNETCI_NETUID, ... environment variables).

[chain]
image = "ghcr.io/raofoundation/subtensor-localnet:mainnet"
port = 9944

[run]
epochs = 6            # epochs to observe after warm-up
warmup_epochs = 2
timeout_s = 900

[[neuron]]
name = "validator"
role = "validator"
stake_tao = 100
command = "{python} neurons/validator.py --endpoint {endpoint} --netuid {netuid} --wallet {wallet} --hotkey {hotkey} --wallet-path {wallet_path}"

[[neuron]]
name = "miner"
role = "miner"
expect = "rewarded"
command = "{python} neurons/miner.py --endpoint {endpoint} --netuid {netuid} --wallet {wallet} --hotkey {hotkey} --wallet-path {wallet_path} --port {port} --host {host}"

[invariants]
# Defaults on: no_crashes, validators_set_weights, validator_permits, expectations, emission_flows.
validators_set_weights = { max_gap_epochs = 2 }
# rank = ["miner", "other_miner"]      # incentive order, best first
# stable_rewards = true                # once rewarded, never back to zero
'''


def cmd_init(args) -> int:
    p = Path(args.config)
    if p.exists() and not args.force:
        print(f"{p} exists (use --force to overwrite)", file=sys.stderr)
        return 2
    p.write_text(STARTER, encoding="utf-8")
    print(f"wrote {p}")
    return 0


def cmd_check(args) -> int:
    try:
        cfg = load(args.config)
    except (ConfigError, ValueError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    from .invariants import selected_checks

    print(f"{cfg.path}: {len(cfg.neurons)} neurons, {cfg.epochs} epochs, chain {cfg.endpoint}")
    for n in cfg.neurons:
        cmd = " ".join(n.command) if n.command else "(offline: registered, never started)"
        print(f"  {n.role:9s} {n.name:16s} expect={n.expect:10s} stake={n.stake_tao:g}  {cmd}")
    print("invariants:", ", ".join(name for name, _ in selected_checks(cfg.invariants)))
    return 0


def cmd_run(args) -> int:
    try:
        cfg = load(args.config)
        if args.epochs:
            cfg.epochs = args.epochs
        if args.endpoint:
            cfg.reuse_chain = args.endpoint
        if args.workdir:
            cfg.workdir = Path(args.workdir).resolve()
    except (ConfigError, ValueError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    from .runner import EXIT_ERROR, Runner

    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)

    try:
        code, report = Runner(cfg, log=log, keep_chain=args.keep_chain).run()
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_ERROR
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print()
        print(Path(report["paths"]["md"]).read_text(encoding="utf-8"))
        print(f"reports: {report['paths']['md']}, {report['paths']['json']}, {report['paths']['junit']}")
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="subnetci", description="Integration tests for Bittensor subnets on a throwaway localnet.")
    ap.add_argument("--version", action="version", version=f"subnetci {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="start a localnet, run the neurons, check invariants, write reports")
    r.add_argument("-c", "--config", default="subnetci.toml")
    r.add_argument("--epochs", type=int, help="override run.epochs")
    r.add_argument("--endpoint", help="use an already running chain (ws://...) instead of starting one")
    r.add_argument("--workdir", help="where wallets, logs and reports go (default: run.workdir next to the config)")
    r.add_argument("--keep-chain", action="store_true", help="leave the localnet container running afterwards")
    r.add_argument("--json", action="store_true", help="print the JSON report instead of Markdown")
    r.set_defaults(fn=cmd_run)
    i = sub.add_parser("init", help="write a starter subnetci.toml")
    i.add_argument("-c", "--config", default="subnetci.toml")
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=cmd_init)
    c = sub.add_parser("check", help="validate the config and list what would run")
    c.add_argument("-c", "--config", default="subnetci.toml")
    c.set_defaults(fn=cmd_check)
    args = ap.parse_args(argv)
    return args.fn(args)
