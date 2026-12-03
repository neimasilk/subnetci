# SubnetCI — every pull request runs your real subnet on a local chain

> **Status: proposal stage** (Checkpoint #1, 2026 Bittensor Global Hackathon, Track 2). The prototype lands in this
> repository during the core building sprint (Checkpoint #2, by 22 Dec 2026).

**Track:** 2 — Developer Tools & Infrastructure
**Team:** solo builder (Indonesia), AI-assisted development (disclosed)

## Problem
Bittensor subnet teams cannot cheaply answer the most important question about a change: *does the subnet still work, and
does it still pay the right miners?* Unit tests mock the chain, the dendrite and the metagraph, so they miss the bugs that
matter: a validator that silently stops setting weights, a reward change that pays a lazy or copying miner, a timeout that
zeroes honest miners, an SDK upgrade that breaks registration. Teams discover these on testnet or mainnet, where every mistake
costs emissions and reputation.

The plumbing to do better exists but every team rebuilds it by hand. A GitHub code search for the official
`subtensor-localnet` image returns dozens of hand-written `docker-compose` files and one-off workflows (Basilica, RedTeam,
Minotaur, bittensor-church templates, the subtensor repo itself), each wiring wallets, subnet registration, `start-call`,
miners and validators differently. There is no reusable, drop-in end-to-end test harness for subnets.

## Solution
SubnetCI is a CLI plus a reusable GitHub Action that, on every pull request:

1. boots the official fast-block `subtensor-localnet` chain in Docker;
2. creates owner, validator and miner wallets, registers the subnet, starts emissions and registers the neurons;
3. launches the repository's **real** miner and validator processes (any subnet built on the standard template layout, or
   configured with a short `subnetci.yaml`);
4. runs N tempos, optionally with **scenario miners** next to the honest ones (offline, slow, garbage output, copycat that
   replays another miner's answers, sybil clones);
5. reads the metagraph back from the chain and checks **invariants**: the validator set weights within the expected window;
   every honest miner earns non-zero incentive; scenario miners earn less than honest ones; no process crashed; epoch timing
   stays within budget;
6. posts a **PR comment** with a pass/fail table, an incentive-per-miner chart and the diff against the base branch
   ("this PR moves 18% of incentive from honest miners to the copycat").

## Technical architecture
SubnetCI is a Python package (`pip install subnetci`, CLI `subnetci run`) plus a composite GitHub Action that wraps it.

- **Chain manager:** starts `ghcr.io/opentensor/subtensor-localnet` (fast blocks, about 0.3 s per block in our spike, so a
  10-block tempo runs in seconds), waits for block production over RPC, tears it down afterwards.
- **Bootstrapper:** derives owner, validator and miner wallets from deterministic dev seeds, funds them from the localnet
  sudo account, registers the subnet, calls `start_call`, sets CI-friendly hyperparameters (short tempo, no weight rate limit,
  immunity period), burned-registers the neurons and stakes the validators so they get a validator permit.
- **Process supervisor:** launches the repository's own miner and validator entrypoints, each in its own virtualenv with the
  subnet's pinned `bittensor` version, with templated arguments (`--netuid`, `--subtensor.chain_endpoint`, `--wallet.*`,
  `--axon.port`); captures logs and exit codes.
- **Scenario miners:** wrappers around the honest miner that change its behaviour at the response boundary: offline (never
  serves), slow (adds latency past the validator timeout), garbage (randomised payload of the right type), copycat (relays
  another miner's answers), sybil (N registered clones of one miner). Subnets can add custom scenarios as small Python hooks.
- **Observer:** reads the metagraph every block (weights and `last_update`, incentive, dividends, emission, trust) and keeps a
  time series per UID.
- **Invariant engine:** built-in checks plus user assertions in `subnetci.yaml`
  (for example `incentive.honest > 2 * incentive.copycat`).
- **Reporters:** terminal table, JSON, JUnit XML, Markdown PR comment with an SVG chart; the Action compares against the result
  stored for the base branch and comments on the PR.

## Bittensor integration plan
- Runs the **real chain**: official localnet image, so Yuma Consensus, emissions, registration and weight-setting rules are
  computed by subtensor itself, not re-implemented.
- Uses the **official SDK and btcli** for every extrinsic (subnet registration, `start_call`, burned registration, staking,
  sudo hyperparameter updates) and for metagraph reads.
- First target: the **official subnet template**, then one public community subnet as a second proof.
- Later: commit-reveal weights, multiple incentive mechanisms per subnet, child hotkeys, and an optional testnet smoke mode
  that runs the same invariants against already-registered testnet UIDs.

Spike status (4 Dec): the localnet image boots in Docker in under a minute and produces blocks; the current SDK and btcli are
installed and a deterministic owner wallet is derived. Next: subnet registration and the template miner and validator.

## Why it matters (judging fit)
- **Practical utility:** catches the regressions that cost real emissions, before merge, in minutes, for free on GitHub runners.
- **Reliability:** runs the real code against a real chain, not a re-implementation of Yuma or a mocked metagraph.
- **Ease of adoption:** three lines of workflow YAML for template-based subnets; a small config file for everything else.
- **Interoperability:** official localnet image, official Python SDK, btcli; outputs JUnit XML and JSON for any CI system.
- **Differentiation:** existing projects either simulate incentive math offline or hand-roll one subnet's compose file.
  SubnetCI is the reusable layer between them, and its scenario miners make incentive regressions visible in code review.

## Initial roadmap
- **Checkpoint #2 (by 22 Dec):** CLI runs the official subnet template end-to-end on localnet; honest + offline + garbage
  scenario miners; invariant report in the terminal and as JSON.
- **Final (by 12 Jan):** reusable GitHub Action with PR comment and base-branch diff; copycat and sybil scenarios; config file
  for non-template subnets; demo on the official template and one public community subnet; docs and quick start.

## Deliverables
Open-source repository (MIT), quick start, example workflow, demo video, short pitch on adoption (template maintainers,
subnet teams, incubators that review subnets before launch).
