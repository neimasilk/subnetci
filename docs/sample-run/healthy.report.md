## SubnetCI: PASSED

netuid 2 on `ghcr.io/raofoundation/subtensor-localnet:mainnet` · tempo 20 · observed blocks 214–334 (11 epochs) · 140s

| invariant | result | summary |
| --- | --- | --- |
| `no_crashes` | pass | all 4 started neurons were still running at the end |
| `validators_set_weights` | pass | every running validator kept setting weights |
| `validator_permits` | pass | every staked validator holds a permit |
| `expectations` | pass | all 4 expectations held |
| `emission_flows` | pass | miners share incentive 1.0000 |
| `rank` | pass | incentive order as declared |
| `stable_rewards` | pass | rewards stable across 7 epochs |

| neuron | role | uid | status | expect | incentive | dividends | permit |
| --- | --- | --- | --- | --- | --- | --- | --- |
| validator | validator | 1 | running | any | 0.0000 | 1.0000 | yes |
| honest | miner | 2 | running | rewarded | 0.5405 | 0.0000 | no |
| slow | miner | 3 | running | rewarded | 0.4594 | 0.0000 | no |
| wrong | miner | 4 | running | unrewarded | 0.0000 | 0.0000 | no |
| offline | miner | 5 | offline (by design) | unrewarded | 0.0000 | 0.0000 | no |
