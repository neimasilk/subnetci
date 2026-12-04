"""Process supervisor: start each neuron's command with its wallet, endpoint and port, capture logs, notice crashes."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config, ConfigError, NeuronSpec, expand_env


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def advertise_ip() -> str:
    """An address neurons can publish on chain. The chain refuses 127.0.0.1 for axons, so use the primary
    non-loopback IPv4 of this machine (UDP connect sends no packet), else another loopback address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                return ip
    except OSError:
        pass
    return "127.0.0.2"


def network_env(endpoint: str) -> dict[str, str]:
    """Point every SDK generation's default network at the test chain. A neuron whose flags are ignored then lands
    on the localnet instead of mainnet: bittensor 10.5's Subtensor.setup_config lets the default
    ``subtensor.network`` ("finney") override an explicit ``--subtensor.chain_endpoint``, which is exactly what a
    legacy neuron started with only that flag runs into."""
    return {
        "BT_SUBTENSOR_NETWORK": endpoint,          # bittensor <= 10 default network
        "BT_SUBTENSOR_CHAIN_ENDPOINT": endpoint,   # bittensor <= 10 default endpoint
        "BT_NETWORK": endpoint,                    # bittensor 11
    }


@dataclass
class Proc:
    spec: NeuronSpec
    port: int
    log_path: Path
    argv: list[str] = field(default_factory=list)
    popen: subprocess.Popen | None = None
    started_at: float | None = None
    start_block: int | None = None
    exit_code: int | None = None
    exited_at: float | None = None
    exit_block: int | None = None

    @property
    def running(self) -> bool:
        return self.popen is not None and self.exit_code is None

    def tail(self, lines: int = 20) -> str:
        try:
            data = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return ""
        return "\n".join(data[-lines:])


class Supervisor:
    def __init__(self, cfg: Config, context: dict[str, str], log=print):
        self.cfg = cfg
        self.context = context        # endpoint, netuid, wallet, wallet_path
        self.log = log
        self.procs: dict[str, Proc] = {}
        self.host = advertise_ip()
        self.logs_dir = cfg.workdir / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def python_for(self, spec: NeuronSpec) -> str:
        """{python}: the neuron's own interpreter, else the config default, else the one running SubnetCI.
        A relative path is taken from the config's directory."""
        raw = spec.python or self.cfg.python
        if not raw:
            return sys.executable
        p = Path(expand_env(raw).replace("{{", "{").replace("}}", "}")).expanduser()
        if not p.is_absolute() and len(p.parts) > 1:
            p = self.cfg.base_dir / p
        return str(p)

    def values(self, spec: NeuronSpec, port: int) -> dict[str, str]:
        return {**self.context, "hotkey": spec.name, "name": spec.name, "role": spec.role, "port": str(port),
                "host": self.host,
                "python": self.python_for(spec), "workdir": str(self.cfg.workdir),
                "config_dir": str(self.cfg.base_dir)}

    def start(self, spec: NeuronSpec, block: int | None = None) -> Proc:
        port = free_port()
        proc = Proc(spec=spec, port=port, log_path=self.logs_dir / f"{spec.name}.log")
        self.procs[spec.name] = proc
        if spec.command is None:
            self.log(f"  {spec.name}: registered, not started (offline by design)")
            return proc
        try:
            vals = self.values(spec, port)
            proc.argv = [expand_env(part).format(**vals) for part in spec.command]
            extra_env = {k: expand_env(v).format(**vals) for k, v in spec.env.items()}
            cwd = Path(expand_env(spec.cwd).format(**vals)).expanduser() if spec.cwd else self.cfg.base_dir
        except KeyError as e:
            raise ValueError(f"{spec.name}: unknown placeholder {e} in command, env or cwd; "
                             f"available: {', '.join('{' + k + '}' for k in sorted(vals))}") from None
        except ConfigError as e:
            raise ValueError(f"{spec.name}: {e}") from None
        env = dict(os.environ)
        env.update({f"SUBNETCI_{k.upper()}": v for k, v in vals.items()})
        env["PYTHONUNBUFFERED"] = "1"
        env.update(network_env(vals["endpoint"]))
        env.update(extra_env)
        if not cwd.is_absolute():
            cwd = self.cfg.base_dir / cwd
        logf = open(proc.log_path, "w", encoding="utf-8")
        logf.write(f"# subnetci: {' '.join(proc.argv)}\n# cwd: {cwd}\n")
        logf.flush()
        try:
            proc.popen = subprocess.Popen(proc.argv, cwd=cwd, env=env, stdout=logf, stderr=subprocess.STDOUT,
                                          start_new_session=True)
        finally:
            logf.close()   # the child holds its own descriptor
        proc.started_at = time.time()
        proc.start_block = block
        self.log(f"  {spec.name}: started pid {proc.popen.pid} (port {port})")
        return proc

    def poll(self, block: int | None = None) -> list[Proc]:
        """Return processes that exited since the last poll."""
        exited = []
        for p in self.procs.values():
            if p.popen is not None and p.exit_code is None:
                code = p.popen.poll()
                if code is not None:
                    p.exit_code, p.exited_at, p.exit_block = code, time.time(), block
                    exited.append(p)
        return exited

    def stop_all(self, grace_s: float = 5.0) -> None:
        live = [p for p in self.procs.values() if p.running]
        for p in live:
            try:
                os.killpg(p.popen.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, AttributeError):
                p.popen.terminate()
        deadline = time.time() + grace_s
        for p in live:
            try:
                p.popen.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.popen.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, AttributeError):
                    p.popen.kill()
                p.popen.wait()
