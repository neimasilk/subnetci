# SubnetCI: run your real subnet on a throwaway chain, and fail the build when it pays the wrong miners

[![ci](https://github.com/neimasilk/subnetci/actions/workflows/ci.yml/badge.svg)](https://github.com/neimasilk/subnetci/actions/workflows/ci.yml)
(every push runs the example subnet on a real localnet in GitHub Actions: the healthy config must pass, the buggy one
must fail for the right reasons)

SubnetCI boots a fast-block Bittensor localnet in Docker, registers a subnet and its neurons, starts **your own**
miner and validator processes against it, watches the chain every block, and checks invariants: did every validator
keep setting weights, did the honest miners get paid, did the bad ones get nothing, did anything crash. You get a
Markdown report, JSON, JUnit XML, and an exit code for CI.

> **Status: working prototype** (2026 Bittensor Global Hackathon, Track 2: Developer Tools). Tested end to end on the
> `ghcr.io/raofoundation/subtensor-localnet:mainnet` image with the `bittensor` 11.3 SDK. The
> [original proposal](docs/PROPOSAL.md) is kept for reference.

```
$ subnetci run -c examples/sum-subnet/subnetci.buggy.toml
...
## SubnetCI: FAILED
| invariant | result | summary |
| --- | --- | --- |
| `no_crashes` | **FAIL** | 1 neuron(s) exited: crashy |
| `validators_set_weights` | pass | every running validator kept setting weights |
| `validator_permits` | pass | every staked validator holds a permit |
| `expectations` | **FAIL** | 2 expectation(s) violated: honest, wrong |
| `emission_flows` | pass | miners share incentive 1.0000 |
| `rank` | **FAIL** | incentive order broken: honest !> wrong |
```
That run is the example subnet with one inverted comparison in the validator's reward function. Unit tests with a
mocked metagraph would not see it; on a real chain the wrong miner ends up with 100% of the incentive, and SubnetCI says
so in two minutes. Full output: [docs/sample-run/](docs/sample-run/).

## Why
Subnet teams cannot cheaply answer the question that matters about a change: *does the subnet still work, and does it
still pay the right miners?* Mocked tests miss the bugs that cost emissions: a validator that silently stops setting
weights, a scoring change that pays a lazy or wrong miner, a timeout that zeroes honest miners, an SDK upgrade that
breaks registration. Every team that does test end to end hand-writes its own docker-compose, wallet scripts and
`start_call` dance. SubnetCI is that layer, reusable.

## Quick start
Requirements: Docker, Python 3.11+, and the `bittensor` SDK (v11).
```bash
pip install git+https://github.com/neimasilk/subnetci
cd examples/sum-subnet
subnetci run                       # healthy subnet: every invariant passes, exit code 0
subnetci run -c subnetci.buggy.toml   # inverted reward + crashing miner: exit code 1, report says why
```
The first run pulls the localnet image. A run takes about two minutes: ~40 s for the chain to boot, ~50 s of setup,
then the observed epochs (tempo 10 at 0.25 s blocks).

In your own repository: `subnetci init` writes a starter `subnetci.toml`, `subnetci check` validates it, `subnetci run`
runs it.

## What a run does
1. **Chain manager** starts the localnet container and waits for blocks (or attaches to `--endpoint ws://...`).
2. **Bootstrapper** (SDK v11 intents, signed by the localnet's //Alice dev account; never real keys):
   - sudo-sets CI-friendly root parameters: no admin freeze window, no weight rate limit, stake threshold 0, registration
     limits lifted, no serving rate limit;
   - registers the subnet, calls `start_call`, turns commit-reveal off (owner hyperparameter);
   - creates one hotkey per neuron, burned-registers each, and stakes the validators so they earn a permit;
   - retries the transient failures a fast-block chain produces (stale era, nonce races) and records every step in
     `bootstrap.json`.
3. **Process supervisor** starts each neuron's `command` with its wallet, endpoint, netuid and a free port, captures its
   log, and notices exits. A neuron without a command is registered but never started: an "offline" miner.
4. **Observer** reads the metagraph every block (incentive, dividends, emission, permits, `last_update`, axons) and the
   weight matrix every epoch, into `timeline.jsonl`.
5. **Invariant engine** checks the timeline after a warm-up period.
6. **Reporters** write `report.md`, `report.json`, `junit.xml`.

## Invariants
| name | default | fails when |
| --- | --- | --- |
| `no_crashes` | on | a started neuron exits during the run (the report includes its last log lines) |
| `validators_set_weights` | on | a running validator goes more than `max_gap_epochs` (default 2) epochs without a weight set the chain accepted |
| `validator_permits` | on | a staked validator has no validator permit at the end |
| `expectations` | on | a neuron with `expect = "rewarded"` ends with zero incentive, or one with `expect = "unrewarded"` earns any |
| `emission_flows` | on | no miner earned anything |
| `rank` | when listed | final incentive is not strictly decreasing along `rank = ["best", "next", ...]` |
| `stable_rewards` | off | a rewarded neuron drops back to zero incentive in a later epoch (flapping scores) |

Turn a default off with `no_crashes = false`; tune with a table, e.g. `validators_set_weights = { max_gap_epochs = 3 }`.

## Config
```toml
[chain]
image = "ghcr.io/raofoundation/subtensor-localnet:mainnet"
port = 9944

[run]
epochs = 6          # observed after warm-up
warmup_epochs = 3
warmup_s = 15
timeout_s = 600

[subnet]
hyperparameters = { immunity_period = 100 }            # owner-settable, via SetHyperparameter
root_hyperparameters = { weights_set_rate_limit = 0 }  # root-only, via sudo (AdminUtils.sudo_set_<name>)

[[neuron]]
name = "validator"
role = "validator"
stake_tao = 1000
command = "{python} validator.py --endpoint {endpoint} --netuid {netuid} --wallet {wallet} --hotkey {hotkey} --wallet-path {wallet_path}"

[[neuron]]
name = "honest"
role = "miner"
expect = "rewarded"
command = "{python} miner.py --port {port} --host {host} ..."

[[neuron]]
name = "offline"     # registered, never started
role = "miner"
expect = "unrewarded"

[invariants]
rank = ["honest", "offline"]
stable_rewards = true
```
Placeholders: `{python}` `{endpoint}` `{netuid}` `{wallet}` `{hotkey}` `{wallet_path}` `{port}` `{host}` `{name}`
`{workdir}` `{config_dir}`, also exported as `SUBNETCI_*` environment variables. `command`, `cwd` and `env` values
also expand `${VAR}` / `${VAR:-default}` from the environment. A subnet pinned to an older SDK runs from its own
virtualenv: set `python = "${SUBNET_VENV}/bin/python"` under `[run]` (or per neuron) and `{python}` becomes that
interpreter. Legacy argparse flags are just part of the command (`--subtensor.network {endpoint} --wallet.name
{wallet} --wallet.hotkey {hotkey} --wallet.path {wallet_path} --axon.port {port} --axon.external_ip {host}`).

Every neuron also gets `BT_SUBTENSOR_NETWORK`, `BT_SUBTENSOR_CHAIN_ENDPOINT` and `BT_NETWORK` set to the test chain, so
a neuron that ignores its flags lands on the localnet, not mainnet. (bittensor 10.5 lets the default network "finney"
override `--subtensor.chain_endpoint`; see [examples/subnet-template](examples/subnet-template).)

`{host}` matters: the chain refuses to store `127.0.0.1` as an axon address ("An invalid IP address is passed to the
serve function"), which is one of the first things a local test of a subnet runs into. SubnetCI hands each neuron the
machine's primary non-loopback address to publish instead.

## In CI
The repository ships a composite action. In a subnet repository:
```yaml
jobs:
  subnet:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: neimasilk/subnetci@main
        with:
          config: subnetci.toml
```
It installs SubnetCI, runs the config, appends `report.md` to the job summary, uploads the reports and logs as an
artifact, and fails the job when an invariant fails. This repository's own [workflow](.github/workflows/ci.yml) runs the
unit tests and both example configs on a real localnet on every push.

## The example subnet
[`examples/sum-subnet`](examples/sum-subnet) is a tiny subnet written against SDK v11, small enough to read in a minute:
miners serve `POST /solve` and publish their endpoint with `ServeAxon`; the validator sends random numbers each epoch,
scores correctness and speed, keeps an EMA, and calls `SetWeights`. Miner `--mode` plays honest, slow, wrong, flaky and
crash miners from one file; validator `--bug` injects an inverted reward or a stall.

[`examples/subnet-template`](examples/subnet-template) runs the archived official subnet template (Axon/Dendrite,
bittensor 10) unmodified from its own virtualenv, with notes on what it took: bittensor 9 can no longer read this
runtime's metagraph, and an unpinned `fastapi` silently breaks every v10 Axon (SubnetCI caught that one: the offline
miner got paid).

## Changes since the proposal
- Config is TOML (`subnetci.toml`, read with the standard library), not YAML.
- The localnet image moved to `ghcr.io/raofoundation/subtensor-localnet`; the old `opentensor/...:devnet-ready` tag does
  not work with SDK 11.
- SDK 11 has no Axon/Dendrite classes, so "scenario miners" are not wrappers around a template miner; they are ordinary
  neurons with an expectation, and any subnet can declare its own (the example ships five modes).
- Bootstrap uses SDK intents and the Sudo pallet directly instead of shelling out to `btcli`.

## Roadmap (to the final submission, 12 Jan)
- PR comment with an incentive chart and a diff against the base branch's last run.
- Copycat and sybil scenario helpers; custom assertions in the config.
- A production community subnet as a proof (the official template already runs from its own virtualenv).
- Commit-reveal runs (drand on a localnet) and multiple incentive mechanisms.

## Development
```bash
python -m unittest discover -s tests -t .    # no chain needed
```
MIT licensed. Built by a solo developer in Indonesia with AI assistance (disclosed).
