"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestHarnessContractIsCheckedOnEveryWrite:
    CONTRACT_OK = ("import json\n"
                   "json.load(open('test_case.json'))\n"
                   "open('input.dat')\n"
                   "s = 'instrumented_code.py'\n"
                   "open('trace.txt','w')\n")

    def test_a_contract_violation_is_reported_as_not_ok(self, tmp_path):
        _, ok, msg = agent.install_harness(str(tmp_path), "print(1)\n", "py",
                                           str(tmp_path / "log"), example_test={}, execution_mode="client")
        assert ok is False and "contract" in msg.lower()

    def test_a_compliant_harness_passes(self, tmp_path):
        _, ok, _ = agent.install_harness(str(tmp_path), self.CONTRACT_OK, "py",
                                         str(tmp_path / "log"), example_test={}, execution_mode="client")
        assert ok is True

    def test_an_empty_harness_is_refused_not_written(self, tmp_path):
        _, ok, msg = agent.install_harness(str(tmp_path), "   ", "py", str(tmp_path / "log"))
        assert ok is False and "empty" in msg.lower()
        assert not (tmp_path / "harness.py").exists()

    def test_without_an_example_test_only_syntax_is_checked(self, tmp_path):
        _, ok, _ = agent.install_harness(str(tmp_path), "print(1)\n", "py", str(tmp_path / "log"))
        assert ok is True
