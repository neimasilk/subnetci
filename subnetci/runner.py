"""Orchestrates one test run: chain → bootstrap → neurons → observe → invariants → report."""
from __future__ import annotations

import json
import time
from dataclasses import asdict

from . import __version__
from .bootstrap import Bootstrapper, OWNER_WALLET
from .chain import LocalChain, wait_for_blocks
from .config import Config
from .invariants import ProcInfo, RunData, evaluate
from .observer import Observer
from .report import build, write
from .supervisor import Supervisor

EXIT_PASS, EXIT_FAIL, EXIT_ERROR = 0, 1, 2


class Runner:
    def __init__(self, cfg: Config, log=print, keep_chain: bool = False):
        self.cfg = cfg
        self.log = log
        self.keep_chain = keep_chain
        self.chain: LocalChain | None = None
        self.sup: Supervisor | None = None
        self.observer: Observer | None = None

    def start_chain(self) -> str:
        if self.cfg.reuse_chain:
            self.log(f"using running chain at {self.cfg.reuse_chain}")
            wait_for_blocks(self.cfg.reuse_chain, min_block=2, timeout_s=60)
            return self.cfg.reuse_chain
        self.chain = LocalChain(self.cfg.image, self.cfg.port, log=self.log, keep=self.keep_chain)
        return self.chain.start()

    def run(self) -> tuple[int, dict]:
        cfg = self.cfg
        t0 = time.time()
        cfg.workdir.mkdir(parents=True, exist_ok=True)
        try:
            endpoint = self.start_chain()
            boot = Bootstrapper(cfg, endpoint, log=self.log)
            b = boot.run()
            client = boot.client
            (cfg.workdir / "bootstrap.json").write_text(json.dumps(asdict(b), indent=2, default=str), encoding="utf-8")
            tempo = b.tempo or 10
            self.log(f"bootstrap done in {time.time() - t0:.0f}s: netuid {b.netuid}, tempo {tempo}")

            self.sup = Supervisor(cfg, {"endpoint": endpoint, "netuid": str(b.netuid), "wallet": OWNER_WALLET,
                                        "wallet_path": b.wallet_path}, log=self.log)
            self.observer = Observer(client, b.netuid, cfg.workdir)
            self.log("starting neurons...")
            for spec in cfg.neurons:
                if spec.start_delay_s:
                    time.sleep(spec.start_delay_s)
                self.sup.start(spec, block=client.block)

            started_at = time.time()
            epochs_seen: list[int] = []
            observe_from = None
            deadline = t0 + cfg.timeout_s
            timed_out = False
            while True:
                snap = self.observer.sample()
                for p in self.sup.poll(snap.block):
                    self.log(f"  ! {p.spec.name} exited with code {p.exit_code} at block {snap.block}")
                if not epochs_seen or snap.last_epoch_block != epochs_seen[-1]:
                    epochs_seen.append(snap.last_epoch_block)
                    if observe_from is None:
                        warm = len(epochs_seen) - 1 >= cfg.warmup_epochs and time.time() - started_at >= cfg.warmup_s
                        if warm:
                            observe_from = snap.last_epoch_block
                            self.log(f"warm-up over at block {observe_from}; observing {cfg.epochs} epochs")
                    else:
                        done = sum(1 for e in epochs_seen if e > observe_from)
                        self.log(f"  epoch {done}/{cfg.epochs} at block {snap.last_epoch_block}: "
                                 + self._epoch_line(snap, b.uids))
                        if done >= cfg.epochs:
                            break
                if time.time() > deadline:
                    timed_out = True
                    self.log(f"timeout after {cfg.timeout_s:.0f}s")
                    break
                client.wait_for_block()

            procs = {}
            for name, p in self.sup.procs.items():
                procs[name] = ProcInfo(started=p.popen is not None, start_block=p.start_block, exit_code=p.exit_code,
                                       exit_block=p.exit_block, log_tail=p.tail(15) if p.exit_code is not None else "")
            run = RunData(specs=cfg.neurons, uids=b.uids, tempo=tempo, snapshots=self.observer.snapshots,
                          weights=self.observer.weights, procs=procs,
                          observe_from_block=observe_from if observe_from is not None else self.observer.snapshots[0].block)
            results = evaluate(run, cfg.invariants)
            if timed_out:
                from .invariants import Result
                results.append(Result("completed", False, f"run hit timeout_s={cfg.timeout_s:.0f} before "
                                                          f"{cfg.epochs} observed epochs"))
            meta = {"version": __version__, "netuid": b.netuid, "endpoint": endpoint,
                    "image": None if cfg.reuse_chain else cfg.image, "config": str(cfg.path),
                    "duration_s": time.time() - t0, "hyperparameters": b.hyperparameters_applied,
                    "hyperparameters_failed": b.hyperparameters_failed, "uids": b.uids}
            report = build(run, results, meta)
            paths = write(report, cfg.workdir)
            report["paths"] = {k: str(v) for k, v in paths.items()}
            return (EXIT_PASS if report["passed"] else EXIT_FAIL), report
        finally:
            if self.sup:
                self.sup.stop_all()
            if self.observer:
                self.observer.close()
            if self.chain:
                if self.chain.keep is False:
                    try:
                        (cfg.workdir / "chain.log").write_text(self.chain.logs(400), encoding="utf-8")
                    except Exception:
                        pass
                self.chain.stop()

    @staticmethod
    def _epoch_line(snap, uids: dict[str, int]) -> str:
        parts = []
        for name, uid in uids.items():
            inc = snap.get(uid, "incentive", 0.0)
            div = snap.get(uid, "dividends", 0.0)
            parts.append(f"{name}={inc:.3f}" + (f"/d{div:.2f}" if div else ""))
        return " ".join(parts)
