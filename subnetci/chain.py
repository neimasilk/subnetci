"""Chain manager: start a throwaway subtensor localnet in Docker and wait until it produces blocks."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.request


class ChainError(RuntimeError):
    pass


def rpc(http_url: str, method: str, params: list | None = None, timeout: float = 5.0):
    body = json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params or []}).encode()
    req = urllib.request.Request(http_url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read())
    if "error" in out:
        raise ChainError(f"{method}: {out['error']}")
    return out["result"]


def http_url(ws_endpoint: str) -> str:
    return ws_endpoint.replace("wss://", "https://").replace("ws://", "http://")


def block_number(ws_endpoint: str) -> int | None:
    try:
        return int(rpc(http_url(ws_endpoint), "chain_getHeader")["number"], 16)
    except Exception:
        return None


def wait_for_blocks(ws_endpoint: str, min_block: int = 2, timeout_s: float = 180.0, log=print) -> int:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        n = block_number(ws_endpoint)
        if n is not None and n >= min_block:
            return n
        if n != last:
            last = n
        time.sleep(1.0)
    raise ChainError(f"chain at {ws_endpoint} did not reach block {min_block} within {timeout_s:.0f}s (last seen: {last})")


class LocalChain:
    """A localnet container. ``with LocalChain(...) as chain:`` removes it afterwards."""

    def __init__(self, image: str, port: int = 9944, name: str | None = None, log=print, keep: bool = False):
        self.image = image
        self.port = port
        self.name = name or f"subnetci-{port}"
        self.log = log
        self.keep = keep
        self.endpoint = f"ws://127.0.0.1:{port}"

    def _docker(self, *args: str, check: bool = True, timeout: float = 600) -> subprocess.CompletedProcess:
        if not shutil.which("docker"):
            raise ChainError("docker not found on PATH (SubnetCI runs the localnet in a container)")
        return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=timeout)

    def start(self, boot_timeout_s: float = 180.0) -> str:
        if block_number(self.endpoint) is not None:
            raise ChainError(f"something is already serving {self.endpoint}; stop it or set [chain] port")
        self._docker("rm", "-f", self.name, check=False)
        have = self._docker("image", "inspect", self.image, check=False).returncode == 0
        if not have:
            self.log(f"pulling {self.image} (first run only)...")
            self._docker("pull", "-q", self.image, timeout=900)
        self._docker("run", "-d", "--name", self.name, "-p", f"{self.port}:9944", self.image)
        self.log(f"localnet container {self.name} started; waiting for blocks on {self.endpoint}")
        try:
            n = wait_for_blocks(self.endpoint, min_block=2, timeout_s=boot_timeout_s)
        except ChainError:
            logs = self._docker("logs", "--tail", "30", self.name, check=False).stdout
            raise ChainError(f"localnet did not start producing blocks. Last container logs:\n{logs}")
        self.log(f"chain is live at block {n}")
        return self.endpoint

    def logs(self, tail: int = 200) -> str:
        r = self._docker("logs", "--tail", str(tail), self.name, check=False)
        return r.stdout + r.stderr

    def stop(self) -> None:
        if self.keep:
            self.log(f"leaving container {self.name} running (--keep-chain)")
            return
        self._docker("rm", "-f", self.name, check=False)

    def __enter__(self) -> "LocalChain":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
