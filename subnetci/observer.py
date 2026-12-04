"""Observer: one snapshot of the subnet per block (metagraph fields per uid), weights once per epoch."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def num(x: Any) -> float:
    """Balances, fixed-point ratios and plain numbers all to float."""
    if x is None:
        return 0.0
    if isinstance(x, (int, float)):
        return float(x)
    for attr in ("tao", "alpha", "value"):   # a subnet-alpha Balance raises on .tao, so try each
        try:
            v = getattr(x, attr)
        except Exception:
            continue
        if isinstance(v, (int, float)):
            return float(v)
    try:
        return float(x)
    except (TypeError, ValueError):
        try:
            return float(str(x).lstrip("τβα").split()[0])
        except (ValueError, IndexError):
            return 0.0


def axon_endpoint(axon: Any) -> str | None:
    if not axon:
        return None
    if isinstance(axon, str):           # SDK 11: "ip:port"
        return axon
    if isinstance(axon, dict):
        ip, port = axon.get("ip"), axon.get("port")
    else:
        ip, port = getattr(axon, "ip", None), getattr(axon, "port", None)
    if not ip or ip in ("0.0.0.0", 0) or not port:
        return None
    return f"{ip}:{port}"


@dataclass
class Snapshot:
    block: int
    last_epoch_block: int
    neurons: dict[int, dict[str, Any]] = field(default_factory=dict)

    def get(self, uid: int, key: str, default: Any = None) -> Any:
        return self.neurons.get(uid, {}).get(key, default)


@dataclass
class WeightsSnapshot:
    block: int
    rows: dict[int, dict[int, float]]   # validator uid -> {miner uid: fraction}


def snapshot_from_metagraph(mg: Any, last_epoch_block: int) -> Snapshot:
    snap = Snapshot(block=int(mg.block), last_epoch_block=int(last_epoch_block))
    for n in mg.neurons:
        snap.neurons[int(n.uid)] = {
            "hotkey": n.hotkey,
            "active": bool(n.active),
            "validator_permit": bool(n.validator_permit),
            "last_update": int(n.last_update),
            "incentive": num(n.incentive),
            "dividends": num(n.dividends),
            "emission": num(n.emission),
            "trust": num(getattr(n, "trust", 0)),
            "consensus": num(getattr(n, "consensus", 0)),
            "total_stake": num(n.total_stake),
            "axon": axon_endpoint(n.axon),
        }
    return snap


def normalize_weight_rows(raw: Any) -> dict[int, dict[int, float]]:
    rows: dict[int, dict[int, float]] = {}
    if not raw:
        return rows
    for v, row in dict(raw).items():
        rows[int(v)] = {int(m): float(w) for m, w in dict(row).items()}
    return rows


class Observer:
    def __init__(self, client, netuid: int, out_dir: Path):
        self.client = client
        self.netuid = netuid
        self.snapshots: list[Snapshot] = []
        self.weights: list[WeightsSnapshot] = []
        self._last_epoch_seen: int | None = None
        out_dir.mkdir(parents=True, exist_ok=True)
        self.timeline = open(out_dir / "timeline.jsonl", "w", encoding="utf-8")

    def epoch_status(self) -> dict:
        return self.client.read("epoch_status", netuid=self.netuid) or {}

    def sample(self) -> Snapshot:
        st = self.epoch_status()
        mg = self.client.subnets.metagraph(self.netuid)
        snap = snapshot_from_metagraph(mg, int(st.get("last_epoch_block") or 0))
        self.snapshots.append(snap)
        self.timeline.write(json.dumps({"type": "snapshot", **asdict(snap)}) + "\n")
        if snap.last_epoch_block != self._last_epoch_seen:
            self._last_epoch_seen = snap.last_epoch_block
            raw = self.client.read("weights", netuid=self.netuid, mechid=0)
            ws = WeightsSnapshot(block=snap.block, rows=normalize_weight_rows(raw))
            self.weights.append(ws)
            self.timeline.write(json.dumps({"type": "weights", "block": ws.block, "rows": ws.rows}) + "\n")
        self.timeline.flush()
        return snap

    def close(self) -> None:
        self.timeline.close()
