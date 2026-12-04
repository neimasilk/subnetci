"""Example validator for the "sum" subnet.

Every epoch it reads the metagraph, sends each miner with a published axon a random list of numbers, scores
correctness (and a little speed), keeps an exponential moving average per uid, and sets weights.

``--bug`` injects realistic incentive bugs so you can watch SubnetCI catch them:
  reward-wrong   scores a wrong answer as correct (an inverted comparison)
  stall          stops setting weights after a few epochs (a dead loop after an exception)
"""
import argparse
import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import bittensor as bt

ap = argparse.ArgumentParser()
ap.add_argument("--endpoint", required=True)
ap.add_argument("--netuid", type=int, required=True)
ap.add_argument("--wallet", required=True)
ap.add_argument("--hotkey", required=True)
ap.add_argument("--wallet-path", required=True)
ap.add_argument("--timeout", type=float, default=2.0)
ap.add_argument("--bug", default="none", choices=["none", "reward-wrong", "stall"])
args = ap.parse_args()

client = bt.Subtensor(args.endpoint)
wallet = bt.Wallet(args.wallet, args.hotkey, args.wallet_path)
me = wallet.hotkey.ss58_address
scores: dict[int, float] = {}
ALPHA = 0.5


def endpoint(axon):
    """SDK 11 gives the served axon as "ip:port" (None when nothing is served)."""
    if not axon:
        return None
    if isinstance(axon, str):
        return None if axon.startswith("0.0.0.0") else f"http://{axon}"
    ip = axon.get("ip") if isinstance(axon, dict) else getattr(axon, "ip", None)
    port = axon.get("port") if isinstance(axon, dict) else getattr(axon, "port", None)
    if not ip or str(ip) == "0.0.0.0" or not port:
        return None
    return f"http://{ip}:{port}"


def query(url: str, numbers: list[int]):
    req = urllib.request.Request(url + "/solve", data=json.dumps({"numbers": numbers}).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=args.timeout) as r:
        answer = json.loads(r.read())["answer"]
    return answer, time.time() - t0


def reward(answer, expected, latency: float) -> float:
    correct = answer == expected
    if args.bug == "reward-wrong":
        correct = answer != expected  # the bug: inverted comparison
    if not correct:
        return 0.0
    return 1.0 - 0.5 * min(latency, args.timeout) / args.timeout  # 0.5 .. 1.0, faster is better


round_no = 0
while True:
    round_no += 1
    mg = client.subnets.metagraph(args.netuid)
    miners = [n for n in mg.neurons if n.hotkey != me and n.uid != 0]

    def evaluate(n) -> float:
        url = endpoint(n.axon)
        if not url:
            return 0.0
        numbers = [random.randint(-1000, 1000) for _ in range(8)]
        try:
            answer, latency = query(url, numbers)
        except Exception as e:
            print(f"uid {n.uid}: no answer ({type(e).__name__})", flush=True)
            return 0.0
        return reward(answer, sum(numbers), latency)

    with ThreadPoolExecutor(max_workers=16) as pool:  # query miners concurrently: one slow miner must not stall the round
        rewards = list(pool.map(evaluate, miners))
    for n, r in zip(miners, rewards):
        scores[n.uid] = ALPHA * r + (1 - ALPHA) * scores.get(n.uid, 0.0)
    uids = [u for u, s in sorted(scores.items()) if s > 1e-6]
    if args.bug == "stall" and round_no > 4:
        print("stalled (bug): not setting weights", flush=True)
    elif uids:
        res = client.execute(bt.SetWeights(netuid=args.netuid, uids=uids, weights=[scores[u] for u in uids]), wallet)
        print(f"round {round_no} block {mg.block}: weights {dict((u, round(scores[u], 3)) for u in uids)} "
              f"success={res.success} {'' if res.success else res.message}", flush=True)
    else:
        print(f"round {round_no} block {mg.block}: nobody to reward yet", flush=True)
    client.wait_for_epoch(args.netuid)
