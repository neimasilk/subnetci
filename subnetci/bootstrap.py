"""Bootstrapper: wallets, subnet registration, start call, hyperparameters, neuron registration, stake.

Uses the Bittensor SDK (v11) intents against the localnet. Everything is signed by the //Alice dev account,
which the localnet funds and makes sudo, so a test run never touches real keys or real TAO.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import ALICE_SEED, Config

OWNER_WALLET = "subnetci-owner"


class BootstrapError(RuntimeError):
    pass


@dataclass
class Bootstrapped:
    endpoint: str
    netuid: int
    wallet_path: str
    owner_wallet: str
    owner_coldkey: str
    hotkeys: dict[str, str] = field(default_factory=dict)       # neuron name -> hotkey ss58
    uids: dict[str, int] = field(default_factory=dict)          # neuron name -> uid
    tempo: int = 0
    hyperparameters_applied: dict[str, object] = field(default_factory=dict)
    hyperparameters_failed: dict[str, str] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)


def _bt():
    try:
        import bittensor as bt  # noqa: WPS433 (deferred so `subnetci --help` works without the SDK)
    except ImportError as e:  # pragma: no cover
        raise BootstrapError("the bittensor SDK (>= 11) is required: pip install 'bittensor>=11'") from e
    return bt


def _msg(result) -> str:
    err = getattr(result, "error", None)
    return f"{getattr(result, 'message', '')} {err or ''}".strip()


class Bootstrapper:
    def __init__(self, cfg: Config, endpoint: str, log=print):
        self.cfg = cfg
        self.endpoint = endpoint
        self.log = log
        self.bt = _bt()
        self.client = self.bt.Subtensor(endpoint)
        self.wallet_path = str((cfg.workdir / "wallets").resolve())
        self.steps: list[dict] = []
        self.netuid: int | None = None

    # -- wallets -------------------------------------------------------------------------------------------
    def wallet(self, hotkey: str = "default"):
        return self.bt.Wallet(OWNER_WALLET, hotkey, self.wallet_path)

    def make_wallets(self) -> dict[str, str]:
        Path(self.wallet_path).mkdir(parents=True, exist_ok=True)
        owner = self.wallet("default")
        owner.regenerate_coldkey(seed=ALICE_SEED, use_password=False, overwrite=True, suppress=True)
        hotkeys = {}
        for name in ["default"] + [n.name for n in self.cfg.neurons]:
            w = self.wallet(name)
            try:
                w.get_hotkey()
            except Exception:
                w.create_new_hotkey(use_password=False, overwrite=True, suppress=True)
            hotkeys[name] = w.hotkey.ss58_address
        self.owner_coldkey = owner.coldkeypub.ss58_address
        return hotkeys

    # -- chain calls ----------------------------------------------------------------------------------------
    def execute(self, label: str, intent, wallet, retries: int = 3, fatal: bool = True):
        last = ""
        errors: list[str] = []
        t_start = time.time()
        for attempt in range(1, retries + 1):
            try:
                result = self.client.execute(intent, wallet)
            except Exception as e:  # SDK raises on preflight failures
                result, last = None, f"{type(e).__name__}: {e}"
            else:
                if getattr(result, "success", False):
                    step = {"step": label, "ok": True, "attempt": attempt, "seconds": round(time.time() - t_start, 2)}
                    if errors:
                        step["retried_after"] = errors
                    self.steps.append(step)
                    self.client.wait_for_block()  # let the nonce settle before the next extrinsic from this coldkey
                    return result
                last = _msg(result)
            errors.append(last[:200])
            low = last.lower()
            transient = any(s in low for s in ("signature does not match", "priority is too low", "outdated",
                                                "stale", "future", "temporarily banned", "connection", "rate limit",
                                                "invalid after submission", "too many registrations", "resign",
                                                "era birth", "too old", "nonce"))
            if attempt < retries and "protected weights window" in low and self.netuid is not None:
                self.wait_next_epoch(self.netuid)
                continue
            if attempt < retries and (transient or attempt == 1):
                self.client.wait_for_block()
                continue
            break
        self.steps.append({"step": label, "ok": False, "error": last})
        if fatal:
            raise BootstrapError(f"{label} failed: {last}")
        return None

    def read(self, name: str, **params):
        return self.client.read(name, **params)

    def wait_next_epoch(self, netuid: int) -> None:
        st = self.read("epoch_status", netuid=netuid) or {}
        target = st.get("next_epoch_start_block")
        if target is not None:
            self.client.wait_for_block(int(target) + 1)
        else:
            self.client.wait_for_block()

    def sudo(self, name: str, value, netuid: int | None) -> tuple[bool, str]:
        """Set a root-only parameter through the Sudo pallet. Returns (ok, error)."""
        import inspect

        builder = getattr(self.bt.calls.AdminUtils, f"sudo_set_{name}", None)
        if builder is None:
            return False, f"no AdminUtils.sudo_set_{name} call in this chain's metadata"
        kwargs = {}
        for p in inspect.signature(builder).parameters:
            if p == "netuid":
                if netuid is None:
                    return False, "needs a netuid"
                kwargs[p] = netuid
            else:
                kwargs[p] = value
        last = ""
        for attempt in range(1, 4):
            try:
                inner = self.client.compose(builder(**kwargs))  # nested calls must be composed first
                res = self.client.submit_call(self.bt.calls.Sudo.sudo(call=inner), self.wallet("default"))
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
            else:
                if not getattr(res, "success", False):
                    last = _msg(res)
                else:
                    inner = self._sudid_error(res)
                    if inner is None:
                        return True, ""
                    last = inner
            if "protected weights window" in last.lower() and netuid is not None:
                self.wait_next_epoch(netuid)
            else:
                self.client.wait_for_block()
        return False, last

    @staticmethod
    def _sudid_error(result) -> str | None:
        """Sudo.sudo succeeds as an extrinsic even when the inner call fails; the Sudid event carries the result."""
        for ev in getattr(result, "events", None) or []:
            text = repr(ev)
            if "Sudid" in text and ("Err" in text or "'error'" in text.lower()):
                return f"sudo inner call failed: {text[:300]}"
        return None

    def find_new_netuid(self, before: set[int]) -> int:
        subnets = self.read("subnets") or []
        netuids = set()
        for s in subnets:
            n = s.get("netuid") if isinstance(s, dict) else getattr(s, "netuid", None)
            if n is not None:
                netuids.add(int(n))
        new = sorted(netuids - before)
        if not new:
            raise BootstrapError("subnet registration reported success but no new netuid appeared")
        return new[-1]

    def existing_netuids(self) -> set[int]:
        out = set()
        for s in self.read("subnets") or []:
            n = s.get("netuid") if isinstance(s, dict) else getattr(s, "netuid", None)
            if n is not None:
                out.add(int(n))
        return out

    def run(self) -> Bootstrapped:
        bt = self.bt
        hotkeys = self.make_wallets()
        owner = self.wallet("default")
        applied, failed = {}, {}

        def apply_root(netuid: int | None) -> None:
            import inspect

            for name, value in self.cfg.root_hyperparameters.items():
                if name in applied or name in failed:
                    continue
                builder = getattr(bt.calls.AdminUtils, f"sudo_set_{name}", None)
                takes_netuid = builder is not None and "netuid" in inspect.signature(builder).parameters
                if takes_netuid != (netuid is not None):
                    continue  # global knobs go before registration, per-subnet ones after
                ok, err = self.sudo(name, value, netuid)
                self.steps.append({"step": f"sudo {name}={value}", "ok": ok, **({"error": err} if err else {})})
                if ok:
                    applied[name] = value
                else:
                    failed[name] = err
                    self.log(f"  warning: could not sudo-set {name}: {err}")

        apply_root(None)
        before = self.existing_netuids()
        self.log("registering subnet...")
        res = self.execute("register_subnet", bt.RegisterSubnet(), owner)
        netuid = None
        data = getattr(res, "data", None)
        if isinstance(data, dict) and data.get("netuid") is not None:
            netuid = int(data["netuid"])
        if netuid is None:
            netuid = self.find_new_netuid(before)
        self.log(f"subnet registered: netuid {netuid}")
        self.netuid = netuid
        apply_root(netuid)

        sched = None
        try:
            sched = self.read("subnet_start_schedule", netuid=netuid)
        except Exception:
            pass
        start_at = None
        if isinstance(sched, dict):
            for k in ("can_start_at", "start_block", "earliest_block", "min_block"):
                if sched.get(k) is not None:
                    start_at = int(sched[k])
                    break
        if start_at is not None and self.client.block < start_at:
            self.log(f"waiting for block {start_at} before start_call")
            self.client.wait_for_block(start_at)
        self.execute("start_call", bt.StartCall(netuid=netuid), owner, retries=5)

        for name, value in self.cfg.hyperparameters.items():
            r = self.execute(f"set {name}={value}", bt.SetHyperparameter(netuid=netuid, name=name, value=value), owner,
                             retries=2, fatal=False)
            if r is None:
                failed[name] = self.steps[-1].get("error", "")
                self.log(f"  warning: could not set {name}: {failed[name]}")
            else:
                applied[name] = value

        uids = {}
        for spec in self.cfg.neurons:
            self.execute(f"burned_register {spec.name}", bt.BurnedRegister(netuid=netuid, hotkey_ss58=hotkeys[spec.name]),
                         owner, retries=4)
            uid = self.read("uid", hotkey_ss58=hotkeys[spec.name], netuid=netuid)
            if uid is None:
                raise BootstrapError(f"{spec.name} registered but has no uid on netuid {netuid}")
            uids[spec.name] = int(uid)
            self.log(f"  {spec.role:9s} {spec.name:16s} uid {uid}")
        for spec in self.cfg.neurons:
            if spec.stake_tao > 0:
                self.execute(f"add_stake {spec.name} {spec.stake_tao} TAO",
                             bt.AddStake(hotkey_ss58=hotkeys[spec.name], netuid=netuid, amount_tao=spec.stake_tao,
                                         slippage_protection=False), owner, retries=4)

        tempo = 0
        try:
            info = self.read("subnet", netuid=netuid) or {}
            tempo = int(info.get("tempo", 0) if isinstance(info, dict) else getattr(info, "tempo", 0))
        except Exception:
            pass
        return Bootstrapped(endpoint=self.endpoint, netuid=netuid, wallet_path=self.wallet_path, owner_wallet=OWNER_WALLET,
                            owner_coldkey=self.owner_coldkey, hotkeys=hotkeys, uids=uids, tempo=tempo,
                            hyperparameters_applied=applied, hyperparameters_failed=failed, steps=self.steps)
