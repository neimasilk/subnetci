"""Run a neuron written against bittensor <= 9 on bittensor 10.

bittensor 10 removed the lowercase aliases (``bt.subtensor``, ``bt.wallet``, ``bt.axon``, ``bt.dendrite``,
``bt.metagraph``, ``bt.config``) in favour of the class names. The archived official subnet template still uses
them, and bittensor 9 itself can no longer read a metagraph from the current runtime, so this shim maps the
aliases to the v10 classes and then runs the given script unchanged:

    python legacy_aliases.py neurons/miner.py --netuid 2 ...
"""
import os
import runpy
import sys

import bittensor as bt

for old, new in (("subtensor", "Subtensor"), ("wallet", "Wallet"), ("axon", "Axon"), ("dendrite", "Dendrite"),
                 ("metagraph", "Metagraph"), ("config", "Config")):
    if not hasattr(bt, old):
        setattr(bt, old, getattr(bt, new))

if len(sys.argv) < 2:
    sys.exit("usage: legacy_aliases.py <script.py> [args...]")
script = os.path.abspath(sys.argv[1])
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(script))
runpy.run_path(script, run_name="__main__")
