## SubnetCI: FAILED

netuid 2 on `ghcr.io/raofoundation/subtensor-localnet:mainnet` · tempo 40 · observed blocks 255–495 (11 epochs) · 196s

| invariant | result | summary |
| --- | --- | --- |
| `no_crashes` | pass | all 3 started neurons were still running at the end |
| `validators_set_weights` | pass | every running validator kept setting weights |
| `validator_permits` | pass | every staked validator holds a permit |
| `expectations` | **FAIL** | 1 expectation(s) violated: offline |
| `emission_flows` | pass | miners share incentive 0.7500 |

| neuron | role | uid | status | expect | incentive | dividends | permit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| validator | validator | 1 | running | any | 0.0000 | 1.0000 | yes |
| miner1 | miner | 2 | running | rewarded | 0.2500 | 0.0000 | no |
| miner2 | miner | 3 | running | rewarded | 0.2500 | 0.0000 | no |
| offline | miner | 4 | offline (by design) | unrewarded | 0.2500 | 0.0000 | no |

### Failures
- **expectations**: 1 expectation(s) violated: offline
  miner1: rewarded, incentive 0.249989
  miner2: rewarded, incentive 0.249989
  offline expected to earn nothing, final incentive 0.249989
