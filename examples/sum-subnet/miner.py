"""Example miner for the "sum" subnet: answers POST /solve {"numbers": [...]} with their sum.

Scenario modes let one codebase play every kind of miner a validator must handle:
  honest  correct answers, fast
  slow    correct answers after a delay (should earn less than honest)
  wrong   wrong answers (should earn nothing)
  flaky   alternates correct / wrong
  crash   serves a few requests, then exits (SubnetCI's no_crashes check should flag it)
"""
import argparse
import json
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bittensor as bt

ap = argparse.ArgumentParser()
ap.add_argument("--endpoint", required=True)
ap.add_argument("--netuid", type=int, required=True)
ap.add_argument("--wallet", required=True)
ap.add_argument("--hotkey", required=True)
ap.add_argument("--wallet-path", required=True)
ap.add_argument("--port", type=int, required=True)
ap.add_argument("--host", required=True, help="address to publish on chain (the chain refuses 127.0.0.1)")
ap.add_argument("--mode", default="honest", choices=["honest", "slow", "wrong", "flaky", "crash"])
ap.add_argument("--delay", type=float, default=0.6, help="seconds of delay in slow mode")
ap.add_argument("--crash-after", type=int, default=3)
args = ap.parse_args()

served = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        global served
        if self.path != "/solve":
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        numbers = body.get("numbers", [])
        answer = sum(numbers)
        served += 1
        if args.mode == "slow":
            time.sleep(args.delay)
        elif args.mode == "wrong" or (args.mode == "flaky" and served % 2 == 0):
            answer += random.randint(1, 9)
        out = json.dumps({"answer": answer}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
        print(f"request {served}: {len(numbers)} numbers -> {answer}", flush=True)
        if args.mode == "crash" and served >= args.crash_after:
            print("crash mode: exiting", flush=True)
            sys.stdout.flush()
            import os
            os._exit(3)


client = bt.Subtensor(args.endpoint)
wallet = bt.Wallet(args.wallet, args.hotkey, args.wallet_path)
server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
res = client.execute(bt.ServeAxon(netuid=args.netuid, ip=args.host, port=args.port), wallet)
print(f"serve_axon {args.host}:{args.port}: success={res.success} {res.message}", flush=True)
if not res.success:
    sys.exit(f"could not publish axon: {res.message} {res.error}")
print(f"miner ({args.mode}) listening on {args.port}", flush=True)
server.serve_forever()
