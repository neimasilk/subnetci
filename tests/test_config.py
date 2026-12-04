import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from subnetci.config import DEFAULT_ROOT_HYPERPARAMETERS, ConfigError, expand_env, load, parse
from subnetci.supervisor import Supervisor
from subnetci.report import build, junit, markdown
from subnetci.invariants import Result, RunData
from subnetci.observer import Snapshot

ROOT = Path(__file__).resolve().parent.parent


def base(**extra):
    data = {"neuron": [{"name": "v", "role": "validator", "command": "python v.py"},
                       {"name": "m", "role": "miner", "command": ["python", "m.py"], "expect": "rewarded"}]}
    data.update(extra)
    return data


class ConfigTests(unittest.TestCase):
    def test_minimal(self):
        cfg = parse(base(), Path("/tmp/subnetci.toml"))
        self.assertEqual([n.name for n in cfg.neurons], ["v", "m"])
        self.assertEqual(cfg.neurons[0].command, ["python", "v.py"])
        self.assertEqual(cfg.neurons[0].stake_tao, 100.0)   # validators get a default stake
        self.assertEqual(cfg.neurons[1].stake_tao, 0.0)
        self.assertEqual(cfg.endpoint, "ws://127.0.0.1:9944")
        self.assertFalse(cfg.hyperparameters["commit_reveal_weights_enabled"])
        self.assertEqual(cfg.root_hyperparameters, DEFAULT_ROOT_HYPERPARAMETERS)

    def test_overrides_and_dropping_defaults(self):
        cfg = parse(base(subnet={"hyperparameters": {"commit_reveal_weights_enabled": "default", "immunity_period": 10},
                                 "root_hyperparameters": {"weights_set_rate_limit": 5, "stake_threshold": None}}),
                    Path("/tmp/x.toml"))
        self.assertNotIn("commit_reveal_weights_enabled", cfg.hyperparameters)
        self.assertEqual(cfg.hyperparameters["immunity_period"], 10)
        self.assertEqual(cfg.root_hyperparameters["weights_set_rate_limit"], 5)
        self.assertNotIn("stake_threshold", cfg.root_hyperparameters)

    def test_errors(self):
        bad = [
            {"neuron": []},
            {"neuron": [{"name": "m", "role": "miner"}]},                       # no validator
            {"neuron": [{"name": "v", "role": "boss"}]},
            {"neuron": [{"name": "v", "role": "validator"}, {"name": "v", "role": "miner"}]},
            {"neuron": [{"name": "bad name", "role": "validator"}]},
            {"neuron": [{"name": "v", "role": "validator", "expect": "maybe"}]},
            base(invariants={"rank": ["m"]}),
            base(invariants={"rank": ["m", "ghost"]}),
            base(run={"epochs": 0}),
        ]
        for data in bad:
            with self.assertRaises(ConfigError, msg=str(data)):
                parse(data, Path("/tmp/x.toml"))

    def test_example_configs_load(self):
        for name in ("subnetci.toml", "subnetci.buggy.toml"):
            cfg = load(ROOT / "examples" / "sum-subnet" / name)
            self.assertTrue(any(n.role == "validator" for n in cfg.neurons))
            self.assertTrue(cfg.workdir.is_absolute())
        healthy = load(ROOT / "examples" / "sum-subnet" / "subnetci.toml")
        self.assertIsNone(healthy.neuron("offline").command)
        tpl = load(ROOT / "examples" / "subnet-template" / "subnetci.toml")
        self.assertEqual(tpl.python, "${TEMPLATE_PYTHON}")      # expanded at start, not at load
        self.assertEqual(tpl.neuron("miner1").cwd, "${TEMPLATE_DIR}")

    def test_python_override(self):
        data = base(run={"python": "/venv/bin/python"})
        data["neuron"][1]["python"] = "/other/bin/python"
        cfg = parse(data, Path("/tmp/x.toml"))
        self.assertEqual(cfg.python, "/venv/bin/python")
        self.assertIsNone(cfg.neuron("v").python)
        self.assertEqual(cfg.neuron("m").python, "/other/bin/python")


class ExpandEnvTests(unittest.TestCase):
    def test_expand(self):
        env = {"A": "/x/y", "B": "", "C": "{odd}"}
        self.assertEqual(expand_env("${A}/bin/python", env), "/x/y/bin/python")
        self.assertEqual(expand_env("${B:-fallback} ${MISSING:-}", env), "fallback ")
        self.assertEqual(expand_env("$A {python} ${C}", env), "$A {python} {{odd}}")   # bare $A untouched
        with self.assertRaises(ConfigError):
            expand_env("${MISSING}", env)


class SupervisorStartTests(unittest.TestCase):
    """Start real (trivial) processes: placeholders, ${VAR}, per-neuron python, cwd."""

    def test_command_env_python_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "sub").mkdir()
            data = base(run={"workdir": str(tmp / "work")})
            data["neuron"][0]["command"] = ("{python} -c \"import os,sys; print(sys.executable, os.getcwd(), "
                                            "os.environ['MARK'], os.environ['BT_SUBTENSOR_NETWORK'], os.environ['BT_NETWORK'], "
                                            "sys.argv[1:])\" {config_dir} ${SCI_TEST_ARG}")
            data["neuron"][0]["cwd"] = "${SCI_TEST_DIR}"
            data["neuron"][0]["env"] = {"MARK": "${SCI_TEST_ARG}-{name}"}
            data["neuron"][0]["python"] = "${SCI_TEST_PY}"
            cfg = parse(data, tmp / "subnetci.toml")
            cfg.workdir = tmp / "work"
            env = {"SCI_TEST_ARG": "hello", "SCI_TEST_DIR": str(tmp / "sub"), "SCI_TEST_PY": sys.executable}
            with mock.patch.dict(os.environ, env):
                sup = Supervisor(cfg, {"endpoint": "ws://x", "netuid": "2", "wallet": "w", "wallet_path": "/w"},
                                 log=lambda *a: None)
                proc = sup.start(cfg.neuron("v"))
                proc.popen.wait(timeout=30)
            out = proc.log_path.read_text(encoding="utf-8")
            self.assertEqual(proc.popen.returncode, 0, out)
            self.assertIn("hello-v", out)
            self.assertIn("ws://x ws://x", out)               # localnet forced as every SDK's default
            self.assertIn(str(tmp), out)                       # {config_dir}
            self.assertIn(os.path.realpath(tmp / "sub"), out)          # cwd from ${SCI_TEST_DIR}
            self.assertEqual(proc.argv[0], sys.executable)

    def test_unset_variable_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = base()
            data["neuron"][0]["command"] = "${SCI_SURELY_UNSET_VAR}/bin/python v.py"
            cfg = parse(data, Path(tmp) / "subnetci.toml")
            cfg.workdir = Path(tmp) / "work"
            os.environ.pop("SCI_SURELY_UNSET_VAR", None)
            sup = Supervisor(cfg, {"endpoint": "ws://x", "netuid": "2", "wallet": "w", "wallet_path": "/w"},
                             log=lambda *a: None)
            with self.assertRaisesRegex(ValueError, "SCI_SURELY_UNSET_VAR"):
                sup.start(cfg.neuron("v"))


class ReportTests(unittest.TestCase):
    def test_markdown_and_junit(self):
        cfg = parse(base(), Path("/tmp/x.toml"))
        snap = Snapshot(block=50, last_epoch_block=50, neurons={1: {"incentive": 0.0, "validator_permit": True},
                                                                2: {"incentive": 1.0}})
        run = RunData(specs=cfg.neurons, uids={"v": 1, "m": 2}, tempo=10, snapshots=[snap])
        results = [Result("a", True, "fine"), Result("b", False, "broken <here>", ["detail & more"]),
                   Result("c", True, "n/a", skipped=True)]
        rep = build(run, results, {"version": "0", "netuid": 2, "duration_s": 3})
        self.assertFalse(rep["passed"])
        md = markdown(rep)
        self.assertIn("SubnetCI: FAILED", md)
        self.assertIn("**FAIL**", md)
        xml = junit(rep)
        self.assertIn('failures="1"', xml)
        self.assertIn('skipped="1"', xml)
        self.assertIn("&lt;here&gt;", xml)
        self.assertIn("detail &amp; more", xml)


if __name__ == "__main__":
    unittest.main()
