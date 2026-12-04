"""Load and validate ``subnetci.toml``."""
from __future__ import annotations

import os
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_IMAGE = "ghcr.io/raofoundation/subtensor-localnet:mainnet"
# //Alice dev seed: the localnet funds this account and makes it sudo. Never use it on a real network.
ALICE_SEED = "0xe5be9a5092b81bca64be81d212e7f2f9eba183bb7a90954f7b76361f6edb5c0a"

# Owner-settable hyperparameters applied right after the subnet is registered. They make a localnet
# test fast and deterministic; a config can override or drop any of them.
DEFAULT_HYPERPARAMETERS: dict[str, Any] = {
    "commit_reveal_weights_enabled": False,  # plain set_weights: no drand round trip on a localnet
}

# Root-only knobs, set through sudo (the localnet's sudo key is //Alice). Each name maps to the AdminUtils
# ``sudo_set_<name>`` call; a ``netuid`` argument, if the call takes one, is filled in with the test subnet.
DEFAULT_ROOT_HYPERPARAMETERS: dict[str, Any] = {
    "admin_freeze_window": 0,      # no "protected weights window" around epochs, so setup never stalls
    "weights_set_rate_limit": 0,   # default is 100 blocks; a test wants weights every epoch
    "stake_threshold": 0,          # any staked validator may set weights
    "tx_rate_limit": 0,            # back-to-back setup transactions from one coldkey
    "max_registrations_per_block": 64,         # default 1: the second registration in a block is rejected
    "target_registrations_per_interval": 64,   # default 2 per interval
    "serving_rate_limit": 0,       # miners may (re)publish their endpoint right away
}

ROLES = ("validator", "miner")
EXPECTS = ("rewarded", "unrewarded", "any")


class ConfigError(ValueError):
    pass


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(value: str, environ: dict[str, str] | None = None) -> str:
    """Replace ``${VAR}`` / ``${VAR:-default}`` with environment values, so a config can point at a subnet checkout
    or its virtualenv without hard-coding paths. Bare ``$VAR`` is left alone. Braces in the substituted value are
    doubled because the result still goes through the ``{placeholder}`` formatter."""
    env = os.environ if environ is None else environ

    def sub(m: re.Match) -> str:
        name, default = m.group(1), m.group(2)
        val = env.get(name)
        if val is None or val == "":
            if default is None:
                raise ConfigError(f"environment variable {name} is not set (referenced as ${{{name}}})")
            val = default
        return val.replace("{", "{{").replace("}", "}}")

    return _ENV_REF.sub(sub, value)


@dataclass
class NeuronSpec:
    name: str
    role: str
    command: list[str] | None = None   # None: registered on chain but never started (an "offline" neuron)
    stake_tao: float = 0.0
    expect: str = "any"
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    start_delay_s: float = 0.0
    python: str | None = None          # interpreter for {python}; e.g. a subnet's own venv pinned to an older SDK


@dataclass
class Config:
    path: Path
    image: str = DEFAULT_IMAGE
    port: int = 9944
    reuse_chain: str | None = None      # ws:// endpoint of an already running chain; skips docker
    hyperparameters: dict[str, Any] = field(default_factory=dict)
    root_hyperparameters: dict[str, Any] = field(default_factory=dict)
    epochs: int = 6
    warmup_epochs: int = 2
    warmup_s: float = 20.0
    timeout_s: float = 900.0
    workdir: Path = Path(".subnetci")
    python: str | None = None           # default interpreter for {python} (else the one running SubnetCI)
    neurons: list[NeuronSpec] = field(default_factory=list)
    invariants: dict[str, Any] = field(default_factory=dict)

    @property
    def base_dir(self) -> Path:
        return self.path.parent

    @property
    def endpoint(self) -> str:
        return self.reuse_chain or f"ws://127.0.0.1:{self.port}"

    def neuron(self, name: str) -> NeuronSpec:
        for n in self.neurons:
            if n.name == name:
                return n
        raise KeyError(name)


def _command(value: Any, where: str) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return shlex.split(value)
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return list(value)
    raise ConfigError(f"{where}: command must be a string or a list of strings")


def parse(data: dict[str, Any], path: Path) -> Config:
    chain = data.get("chain", {})
    subnet = data.get("subnet", {})
    run = data.get("run", {})
    def merged(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
        out = dict(defaults)
        for k, v in overrides.items():
            if v is None or v == "default":
                out.pop(k, None)
            else:
                out[k] = v
        return out

    hyper = merged(DEFAULT_HYPERPARAMETERS, subnet.get("hyperparameters", {}))
    root_hyper = merged(DEFAULT_ROOT_HYPERPARAMETERS, subnet.get("root_hyperparameters", {}))
    cfg = Config(
        path=path,
        image=chain.get("image", DEFAULT_IMAGE),
        port=int(chain.get("port", 9944)),
        reuse_chain=chain.get("endpoint") or os.environ.get("SUBNETCI_ENDPOINT") or None,
        hyperparameters=hyper,
        root_hyperparameters=root_hyper,
        epochs=int(run.get("epochs", 6)),
        warmup_epochs=int(run.get("warmup_epochs", 2)),
        warmup_s=float(run.get("warmup_s", 20)),
        timeout_s=float(run.get("timeout_s", 900)),
        workdir=Path(run.get("workdir", ".subnetci")),
        python=run.get("python") or None,
        invariants=dict(data.get("invariants", {})),
    )
    seen = set()
    for i, raw in enumerate(data.get("neuron", [])):
        where = f"neuron[{i}]"
        name = raw.get("name")
        if not name or not isinstance(name, str) or not name.replace("-", "").replace("_", "").isalnum():
            raise ConfigError(f"{where}: name must be alphanumeric (with - or _)")
        if name in seen:
            raise ConfigError(f"{where}: duplicate name {name!r}")
        seen.add(name)
        role = raw.get("role", "miner")
        if role not in ROLES:
            raise ConfigError(f"{where} ({name}): role must be one of {ROLES}")
        expect = raw.get("expect", "any")
        if expect not in EXPECTS:
            raise ConfigError(f"{where} ({name}): expect must be one of {EXPECTS}")
        cfg.neurons.append(NeuronSpec(
            name=name,
            role=role,
            command=_command(raw.get("command"), f"{where} ({name})"),
            stake_tao=float(raw.get("stake_tao", 100.0 if role == "validator" else 0.0)),
            expect=expect,
            env={str(k): str(v) for k, v in raw.get("env", {}).items()},
            cwd=raw.get("cwd"),
            start_delay_s=float(raw.get("start_delay_s", 0.0)),
            python=raw.get("python") or None,
        ))
    if not cfg.neurons:
        raise ConfigError("at least one [[neuron]] is required")
    if not any(n.role == "validator" for n in cfg.neurons):
        raise ConfigError("at least one neuron must have role = \"validator\"")
    if cfg.epochs < 1:
        raise ConfigError("run.epochs must be >= 1")
    rank = cfg.invariants.get("rank")
    if rank is not None:
        if not isinstance(rank, list) or len(rank) < 2:
            raise ConfigError("invariants.rank must list at least two neuron names, best first")
        for r in rank:
            if r not in seen:
                raise ConfigError(f"invariants.rank: unknown neuron {r!r}")
    return cfg


def load(path: str | os.PathLike) -> Config:
    p = Path(path).resolve()
    if not p.exists():
        raise ConfigError(f"{p} not found (run `subnetci init` to write a starter config)")
    with open(p, "rb") as f:
        data = tomllib.load(f)
    cfg = parse(data, p)
    if not cfg.workdir.is_absolute():
        cfg.workdir = (p.parent / cfg.workdir).resolve()
    return cfg
