"""Invariant engine: pure checks over what the observer and supervisor recorded.

Every check takes a :class:`RunData` and its options and returns a :class:`Result`. Nothing here talks to a chain,
so the checks are unit-tested with synthetic timelines.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .config import NeuronSpec
from .observer import Snapshot, WeightsSnapshot

EPS = 1e-9


@dataclass
class ProcInfo:
    started: bool
    start_block: int | None = None
    exit_code: int | None = None
    exit_block: int | None = None
    log_tail: str = ""


@dataclass
class RunData:
    specs: list[NeuronSpec]
    uids: dict[str, int]
    tempo: int
    snapshots: list[Snapshot]
    weights: list[WeightsSnapshot] = field(default_factory=list)
    procs: dict[str, ProcInfo] = field(default_factory=dict)
    observe_from_block: int = 0       # end of warm-up: checks about steady behaviour start here

    @property
    def final(self) -> Snapshot:
        return self.snapshots[-1]

    @property
    def end_block(self) -> int:
        return self.snapshots[-1].block if self.snapshots else 0

    @property
    def epochs_observed(self) -> int:
        """Epoch boundaries the chain crossed after warm-up (warm-up snapshots are not counted)."""
        return len({s.last_epoch_block for s in self.snapshots
                    if s.block >= self.observe_from_block and s.last_epoch_block > self.observe_from_block})

    def spec(self, name: str) -> NeuronSpec:
        for s in self.specs:
            if s.name == name:
                return s
        raise KeyError(name)

    def by_role(self, role: str) -> list[NeuronSpec]:
        return [s for s in self.specs if s.role == role]

    def incentive(self, name: str, snap: Snapshot | None = None) -> float:
        snap = snap or self.final
        return float(snap.get(self.uids[name], "incentive", 0.0))


@dataclass
class Result:
    name: str
    ok: bool
    summary: str
    details: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False


CHECKS: dict[str, Callable[[RunData, dict], Result]] = {}
DEFAULT_ON = ("no_crashes", "validators_set_weights", "validator_permits", "expectations", "emission_flows")


def check(name: str):
    def deco(fn):
        CHECKS[name] = fn
        return fn
    return deco


@check("no_crashes")
def no_crashes(run: RunData, opts: dict) -> Result:
    crashed = {n: p for n, p in run.procs.items() if p.started and p.exit_code is not None}
    if not crashed:
        started = sum(1 for p in run.procs.values() if p.started)
        return Result("no_crashes", True, f"all {started} started neurons were still running at the end")
    details = []
    for n, p in crashed.items():
        details.append(f"{n} exited with code {p.exit_code} at block {p.exit_block}")
        if p.log_tail:
            details.append("  last log lines:\n    " + p.log_tail.replace("\n", "\n    "))
    return Result("no_crashes", False, f"{len(crashed)} neuron(s) exited: {', '.join(crashed)}", details,
                  {"crashed": {n: p.exit_code for n, p in crashed.items()}})


def _update_blocks(run: RunData, uid: int) -> list[int]:
    """Blocks at which ``last_update`` moved, i.e. the chain accepted a weight set from this uid."""
    blocks, prev = [], None
    for s in run.snapshots:
        lu = s.get(uid, "last_update")
        if lu is None:
            continue
        if prev is not None and lu != prev:
            blocks.append(int(lu))
        prev = lu
    return blocks


@check("validators_set_weights")
def validators_set_weights(run: RunData, opts: dict) -> Result:
    max_gap_epochs = float(opts.get("max_gap_epochs", 2))
    tempo = max(run.tempo, 1)
    # Half an epoch of slack: a validator that sets weights "every two epochs" lands a block or two either side.
    jitter = int(opts.get("jitter_blocks", max(1, tempo // 2)))
    limit = int(max_gap_epochs * tempo) + jitter
    bad, details, data = [], [], {}
    for v in run.by_role("validator"):
        if v.command is None:
            continue
        uid = run.uids[v.name]
        sets = [b for b in _update_blocks(run, uid) if b >= run.observe_from_block]
        data[v.name] = sets
        if not sets:
            bad.append(v.name)
            details.append(f"{v.name} (uid {uid}) never set weights between block {run.observe_from_block} and "
                           f"{run.end_block}")
            continue
        edges = [run.observe_from_block] + sets + [run.end_block]
        gap = max(b - a for a, b in zip(edges, edges[1:]))
        if gap > limit:
            bad.append(v.name)
            details.append(f"{v.name} went {gap} blocks without setting weights (limit {limit} = "
                           f"{max_gap_epochs:g} epochs of {run.tempo} blocks + {jitter} jitter); sets at {sets}")
        else:
            details.append(f"{v.name}: {len(sets)} weight sets, longest gap {gap} blocks (limit {limit})")
    if bad:
        return Result("validators_set_weights", False, f"stalled validator(s): {', '.join(bad)}", details, data)
    return Result("validators_set_weights", True, "every running validator kept setting weights", details, data)


@check("validator_permits")
def validator_permits(run: RunData, opts: dict) -> Result:
    missing = [v.name for v in run.by_role("validator")
               if v.stake_tao > 0 and not run.final.get(run.uids[v.name], "validator_permit", False)]
    if missing:
        return Result("validator_permits", False, f"no validator permit at the end: {', '.join(missing)}",
                      ["a validator needs a permit (top stake) for its weights to count"])
    return Result("validator_permits", True, "every staked validator holds a permit")


@check("expectations")
def expectations(run: RunData, opts: dict) -> Result:
    threshold = float(opts.get("min_incentive", 0.0))
    details, bad, data = [], [], {}
    for s in run.specs:
        if s.expect == "any":
            continue
        inc = run.incentive(s.name)
        data[s.name] = inc
        if s.expect == "rewarded" and inc <= threshold + EPS:
            bad.append(s.name)
            details.append(f"{s.name} expected to be rewarded, final incentive {inc:.6f}")
        elif s.expect == "unrewarded" and inc > EPS:
            bad.append(s.name)
            details.append(f"{s.name} expected to earn nothing, final incentive {inc:.6f}")
        else:
            details.append(f"{s.name}: {s.expect}, incentive {inc:.6f}")
    if not data:
        return Result("expectations", True, "no neuron declares an expectation", skipped=True)
    if bad:
        return Result("expectations", False, f"{len(bad)} expectation(s) violated: {', '.join(bad)}", details, data)
    return Result("expectations", True, f"all {len(data)} expectations held", details, data)


@check("emission_flows")
def emission_flows(run: RunData, opts: dict) -> Result:
    miners = run.by_role("miner")
    total = sum(run.incentive(m.name) for m in miners)
    if not miners:
        return Result("emission_flows", True, "no miners", skipped=True)
    if total <= EPS:
        return Result("emission_flows", False, "no miner earned any incentive by the end of the run",
                      ["validators may not be setting weights, may lack permits, or score every miner zero"])
    return Result("emission_flows", True, f"miners share incentive {total:.4f}")


@check("rank")
def rank(run: RunData, opts: dict) -> Result:
    order = opts.get("order") or []
    vals = [(n, run.incentive(n)) for n in order]
    details = [" > ".join(f"{n} ({v:.4f})" for n, v in vals)]
    broken = [(a, b) for (a, va), (b, vb) in zip(vals, vals[1:]) if not va > vb + EPS]
    if broken:
        return Result("rank", False, "incentive order broken: " + ", ".join(f"{a} !> {b}" for a, b in broken),
                      details, {"incentive": dict(vals)})
    return Result("rank", True, "incentive order as declared", details, {"incentive": dict(vals)})


@check("stable_rewards")
def stable_rewards(run: RunData, opts: dict) -> Result:
    """Once a listed neuron is rewarded, it stays rewarded in every later epoch (catches flapping scoring)."""
    names = opts.get("neurons") or [s.name for s in run.specs if s.expect == "rewarded"]
    epochs: list[Snapshot] = []
    for s in run.snapshots:
        if s.block < run.observe_from_block:
            continue
        if not epochs or s.last_epoch_block != epochs[-1].last_epoch_block:
            epochs.append(s)
    bad, details = [], []
    for n in names:
        series = [run.incentive(n, s) for s in epochs]
        first = next((i for i, v in enumerate(series) if v > EPS), None)
        if first is None:
            continue
        drops = [epochs[i].last_epoch_block for i in range(first, len(series)) if series[i] <= EPS]
        if drops:
            bad.append(n)
            details.append(f"{n} lost all incentive at epoch block(s) {drops} after being rewarded")
    if bad:
        return Result("stable_rewards", False, f"rewards flapped for {', '.join(bad)}", details)
    return Result("stable_rewards", True, f"rewards stable across {len(epochs)} epochs", details)


def selected_checks(invariants: dict) -> list[tuple[str, dict]]:
    """Defaults on, each can be turned off with ``name = false`` or tuned with a table; ``rank`` takes a list."""
    out = []
    for name in CHECKS:
        raw = invariants.get(name, name in DEFAULT_ON)
        if raw is False or raw is None:
            continue
        if name == "rank":
            if isinstance(raw, list):
                raw = {"order": raw}
            if not isinstance(raw, dict) or not raw.get("order"):
                continue
        if name == "stable_rewards" and isinstance(raw, list):
            raw = {"neurons": raw}
        out.append((name, raw if isinstance(raw, dict) else {}))
    unknown = set(invariants) - set(CHECKS)
    if unknown:
        raise ValueError(f"unknown invariant(s): {', '.join(sorted(unknown))}; known: {', '.join(CHECKS)}")
    return out


def evaluate(run: RunData, invariants: dict) -> list[Result]:
    if not run.snapshots:
        return [Result("observation", False, "no snapshots were recorded")]
    results = []
    for name, opts in selected_checks(invariants):
        try:
            results.append(CHECKS[name](run, opts))
        except Exception as e:  # a broken check is a failed check, not a crash of the whole run
            results.append(Result(name, False, f"check raised {type(e).__name__}: {e}"))
    return results
