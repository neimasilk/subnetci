# Example: the official subnet template, unmodified, on a localnet

[`RaoFoundation/bittensor-subnet-template`](https://github.com/RaoFoundation/bittensor-subnet-template) is the
Axon/Dendrite template most production subnets started from. It was archived on 10 Jul 2026 ("superseded by
Bittensor 11"). Its neurons are run here **without code changes**, from their own virtualenv, against the
`ghcr.io/raofoundation/subtensor-localnet:mainnet` image.

## What it took (findings, 5 Dec 2026)
| attempt | result | why |
| --- | --- | --- |
| bittensor 9.12.2 (what the template was written for) | cannot run | the SDK cannot read a metagraph from the current runtime: `neurons_lite` → `ValueError: Invalid type for data: 1 of type <class 'int'>, type_def: Composite(... u16)` (netuid is now a `NetUid(u16)` newtype); same with every `async-substrate-interface` 1.x |
| bittensor 10.5.0, as is | cannot start | v10 removed the lowercase aliases (`bt.subtensor`, `bt.wallet`, `bt.axon`, ...) → `AttributeError` |
| 10.5.0 + [`legacy_aliases.py`](legacy_aliases.py) | neurons exit | v10's `bt.Config` ignores argv unless `BT_NO_PARSE_CLI_ARGS=0`; then `--subtensor.chain_endpoint` is overridden by the default network `finney` (see below) |
| + `BT_NO_PARSE_CLI_ARGS=0`, `--subtensor.network` | **FAILED** (correctly) | every miner answered HTTP 500: the latest `fastapi` (0.165.1, unpinned by bittensor 10.5) breaks the Axon (`TypeError: get_logger() takes 1 positional argument...`). The validator fell back to uniform weights and the never-started `offline` miner earned 25%: [drift run](../../docs/sample-run-subnet-template/fastapi-drift.report.md) |
| + `fastapi==0.138.1` | **PASSED** | miner1 0.50, miner2 0.50, offline 0; the validator kept setting weights and holds the permit: [sample run](../../docs/sample-run-subnet-template/healthy.report.md) |

The chain-endpoint trap is worth knowing on its own: in bittensor 10.5.0, `Subtensor.setup_config` walks its
candidates without a `break`, so the default `subtensor.network` ("finney") wins over an explicit
`--subtensor.chain_endpoint`. A legacy neuron started with only that flag silently talks to **mainnet**. SubnetCI now
exports `BT_SUBTENSOR_NETWORK`, `BT_SUBTENSOR_CHAIN_ENDPOINT` and `BT_NETWORK` (v11) pointing at the test chain to every
neuron, so a neuron that ignores its flags lands on the localnet.

## Run it
```bash
git clone https://github.com/RaoFoundation/bittensor-subnet-template /path/to/template
python3 -m venv /path/to/tvenv
/path/to/tvenv/bin/pip install "bittensor==10.5.0" "fastapi==0.138.1" "starlette>=0.30" "pydantic>=2" "rich>=13" \
    "setuptools>=68" torch --extra-index-url https://download.pytorch.org/whl/cpu
export TEMPLATE_DIR=/path/to/template TEMPLATE_PYTHON=/path/to/tvenv/bin/python
subnetci run            # from this directory; SubnetCI itself runs on bittensor 11
```
SubnetCI (bittensor 11) bootstraps the chain, subnet, wallets and stake; the template's neurons (bittensor 10) only
read the chain, serve their axon, query each other and set weights.

## What this tests, and what it does not
- Tested: the template's real `neurons/miner.py` and `neurons/validator.py` (config parsing, wallet loading, metagraph
  sync, `serve_axon`, Axon/Dendrite round trips, reward + moving average, `set_weights`) against a real runtime, and
  that the chain pays the two serving miners and not the offline one.
- Not tested: the template's `--mock` mode, multiple validators, commit-reveal (off in SubnetCI's defaults), anything
  a production subnet adds on top of the template.
- The shim maps six aliases and nothing else. bittensor 9 is not used at all: it no longer works against this
  runtime.
