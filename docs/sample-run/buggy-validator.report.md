## SubnetCI: FAILED

netuid 2 on `ghcr.io/raofoundation/subtensor-localnet:mainnet` · tempo 10 · observed blocks 173–233 (13 epochs) · 124s

| invariant | result | summary |
| --- | --- | --- |
| `no_crashes` | **FAIL** | 1 neuron(s) exited: crashy |
| `validators_set_weights` | pass | every running validator kept setting weights |
| `validator_permits` | pass | every staked validator holds a permit |
| `expectations` | **FAIL** | 2 expectation(s) violated: honest, wrong |
| `emission_flows` | pass | miners share incentive 1.0000 |
| `rank` | **FAIL** | incentive order broken: honest !> wrong |

| neuron | role | uid | status | expect | incentive | dividends | permit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| validator | validator | 1 | running | any | 0.0000 | 1.0000 | yes |
| honest | miner | 2 | running | rewarded | 0.0000 | 0.0000 | no |
| wrong | miner | 3 | running | unrewarded | 1.0000 | 0.0000 | no |
| crashy | miner | 4 | exited 3 | any | 0.0000 | 0.0000 | no |

### Failures
- **no_crashes**: 1 neuron(s) exited: crashy
  crashy exited with code 3 at block 153
    last log lines:
      # subnetci: /root/sci-venv/bin/python miner.py --mode crash --endpoint ws://127.0.0.1:9944 --netuid 2 --wallet subnetci-owner --hotkey crashy --wallet-path /root/sci-run/wallets --port 51053 --host 10.0.0.5
      # cwd: /mnt/d/subnetci/examples/sum-subnet
      serve_axon 10.0.0.5:51053: success=True Success
      miner (crash) listening on 51053
      request 1: 8 numbers -> -1477
      request 2: 8 numbers -> 2320
      request 3: 8 numbers -> -1987
      crash mode: exiting
- **expectations**: 2 expectation(s) violated: honest, wrong
  honest expected to be rewarded, final incentive 0.000000
  wrong expected to earn nothing, final incentive 1.000000
- **rank**: incentive order broken: honest !> wrong
  honest (0.0000) > wrong (1.0000)
