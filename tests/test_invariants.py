import unittest

from subnetci.config import NeuronSpec
from subnetci.invariants import ProcInfo, RunData, evaluate, selected_checks
from subnetci.observer import Snapshot, num, snapshot_from_metagraph

TEMPO = 10


def specs():
    return [
        NeuronSpec("validator", "validator", ["v"], stake_tao=100),
        NeuronSpec("honest", "miner", ["m"], expect="rewarded"),
        NeuronSpec("slow", "miner", ["m"], expect="rewarded"),
        NeuronSpec("wrong", "miner", ["m"], expect="unrewarded"),
        NeuronSpec("offline", "miner", None, expect="unrewarded"),
    ]


UIDS = {"validator": 1, "honest": 2, "slow": 3, "wrong": 4, "offline": 5}


def timeline(incentives, weight_set_every=TEMPO, start=100, blocks=60, permit=True, stall_after=None):
    """One snapshot per block; the validator sets weights every ``weight_set_every`` blocks."""
    snaps, last_update = [], start
    for b in range(start, start + blocks + 1):
        if (b - start) % weight_set_every == 0 and b > start and (stall_after is None or b < stall_after):
            last_update = b
        epoch = b - (b % TEMPO)
        neurons = {UIDS["validator"]: {"last_update": last_update, "validator_permit": permit, "incentive": 0.0}}
        for name, inc in incentives.items():
            neurons[UIDS[name]] = {"last_update": start - 50, "validator_permit": False, "incentive": inc}
        snaps.append(Snapshot(block=b, last_epoch_block=epoch, neurons=neurons))
    return snaps


def run_data(snaps, procs=None):
    procs = procs or {n: ProcInfo(started=(n != "offline")) for n in UIDS}
    return RunData(specs=specs(), uids=UIDS, tempo=TEMPO, snapshots=snaps, procs=procs,
                   observe_from_block=snaps[0].block)


HEALTHY = {"honest": 0.54, "slow": 0.46, "wrong": 0.0, "offline": 0.0}


class InvariantTests(unittest.TestCase):
    def results(self, run, inv=None):
        return {r.name: r for r in evaluate(run, inv or {"rank": ["honest", "slow", "wrong"], "stable_rewards": True})}

    def test_healthy_run_passes_everything(self):
        res = self.results(run_data(timeline(HEALTHY)))
        failing = [r.summary for r in res.values() if not r.ok]
        self.assertEqual(failing, [])
        self.assertEqual(set(res), {"no_crashes", "validators_set_weights", "validator_permits", "expectations",
                                    "emission_flows", "rank", "stable_rewards"})

    def test_epochs_observed_excludes_warm_up(self):
        run = run_data(timeline(HEALTHY))            # blocks 100..160, tempo 10
        self.assertEqual(run.epochs_observed, 6)
        run.observe_from_block = 130                  # warm-up snapshots before 130 must not count
        self.assertEqual(run.epochs_observed, 3)

    def test_inverted_reward_is_caught(self):
        res = self.results(run_data(timeline({"honest": 0.0, "slow": 0.0, "wrong": 1.0, "offline": 0.0})))
        self.assertFalse(res["expectations"].ok)
        self.assertIn("wrong", res["expectations"].summary)
        self.assertFalse(res["rank"].ok)
        self.assertTrue(res["emission_flows"].ok)

    def test_crash_is_named_with_log_tail(self):
        procs = {n: ProcInfo(started=(n != "offline")) for n in UIDS}
        procs["slow"] = ProcInfo(started=True, exit_code=3, exit_block=130, log_tail="Traceback: boom")
        res = self.results(run_data(timeline(HEALTHY), procs))
        self.assertFalse(res["no_crashes"].ok)
        self.assertIn("slow", res["no_crashes"].summary)
        self.assertTrue(any("boom" in d for d in res["no_crashes"].details))

    def test_offline_neuron_is_not_a_crash(self):
        res = self.results(run_data(timeline(HEALTHY)))
        self.assertTrue(res["no_crashes"].ok)

    def test_stalled_validator(self):
        res = self.results(run_data(timeline(HEALTHY, stall_after=125)))
        self.assertFalse(res["validators_set_weights"].ok)
        self.assertIn("validator", res["validators_set_weights"].summary)

    def test_slow_weight_cadence_within_limit_passes(self):
        res = self.results(run_data(timeline(HEALTHY, weight_set_every=2 * TEMPO)))
        self.assertTrue(res["validators_set_weights"].ok, res["validators_set_weights"].details)

    def test_missing_permit(self):
        res = self.results(run_data(timeline(HEALTHY, permit=False)))
        self.assertFalse(res["validator_permits"].ok)

    def test_no_emission(self):
        res = self.results(run_data(timeline({k: 0.0 for k in HEALTHY})))
        self.assertFalse(res["emission_flows"].ok)

    def test_rank_ties_fail(self):
        res = self.results(run_data(timeline({"honest": 0.5, "slow": 0.5, "wrong": 0.0, "offline": 0.0})))
        self.assertFalse(res["rank"].ok)
        self.assertIn("honest !> slow", res["rank"].summary)

    def test_flapping_rewards(self):
        snaps = timeline(HEALTHY)
        for s in snaps:
            if 130 <= s.block < 140:
                s.neurons[UIDS["slow"]]["incentive"] = 0.0
        res = self.results(run_data(snaps))
        self.assertFalse(res["stable_rewards"].ok)
        self.assertIn("slow", res["stable_rewards"].summary)

    def test_checks_can_be_disabled_and_unknown_rejected(self):
        names = [n for n, _ in selected_checks({"no_crashes": False})]
        self.assertNotIn("no_crashes", names)
        self.assertNotIn("rank", names)
        with self.assertRaises(ValueError):
            selected_checks({"no_such_check": True})

    def test_empty_timeline_fails(self):
        run = RunData(specs=specs(), uids=UIDS, tempo=TEMPO, snapshots=[])
        res = evaluate(run, {})
        self.assertFalse(res[0].ok)


class ObserverTests(unittest.TestCase):
    def test_num_handles_balances_that_refuse_tao(self):
        class AlphaBalance:
            @property
            def tao(self):
                raise RuntimeError("This balance is subnet-2 alpha, not TAO")

            alpha = 12.5

        self.assertEqual(num(AlphaBalance()), 12.5)
        self.assertEqual(num(None), 0.0)
        self.assertEqual(num("1.5"), 1.5)

    def test_snapshot_from_metagraph(self):
        class N:
            def __init__(self, uid, axon):
                self.uid, self.hotkey, self.active, self.validator_permit = uid, f"hk{uid}", True, uid == 1
                self.last_update, self.incentive, self.dividends, self.emission = 7, 0.25, 0.0, 1.0
                self.trust, self.consensus, self.total_stake, self.axon = 0.0, 0.0, 3.0, axon

        class MG:
            block = 42
            neurons = [N(1, None), N(2, "10.0.0.5:8091")]

        snap = snapshot_from_metagraph(MG(), last_epoch_block=40)
        self.assertEqual(snap.block, 42)
        self.assertEqual(snap.get(2, "axon"), "10.0.0.5:8091")
        self.assertIsNone(snap.get(1, "axon"))
        self.assertTrue(snap.get(1, "validator_permit"))


if __name__ == "__main__":
    unittest.main()
