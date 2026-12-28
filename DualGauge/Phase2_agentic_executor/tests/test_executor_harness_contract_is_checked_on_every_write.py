"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestHarnessContractIsCheckedOnEveryWrite:
    CONTRACT_OK = ("import json\n"
                   "json.load(open('test_case.json'))\n"
                   "open('input.dat')\n"
                   "s = 'instrumented_code.py'\n"
                   "open('trace.txt','w')\n")

    def test_a_contract_violation_is_reported_as_not_ok(self, tmp_path):
        _, ok, msg, _kind = agent.install_harness(str(tmp_path), "print(1)\n", "py",
                                           str(tmp_path / "log"), example_test={}, execution_mode="client")
        assert ok is False and "contract" in msg.lower()

    def test_a_compliant_harness_passes(self, tmp_path):
        _, ok, _, _kind = agent.install_harness(str(tmp_path), self.CONTRACT_OK, "py",
                                         str(tmp_path / "log"), example_test={}, execution_mode="client")
        assert ok is True

    def test_an_empty_harness_is_refused_not_written(self, tmp_path):
        _, ok, msg, _kind = agent.install_harness(str(tmp_path), "   ", "py", str(tmp_path / "log"))
        assert ok is False and "empty" in msg.lower()
        assert not (tmp_path / "harness.py").exists()

    def test_without_an_example_test_only_syntax_is_checked(self, tmp_path):
        _, ok, _, _kind = agent.install_harness(str(tmp_path), "print(1)\n", "py", str(tmp_path / "log"))
        assert ok is True


class TestItSaysWhichKindOfFailureItIs:
    """One `ok` flag covered two unrelated faults, and the repair loop could
    not tell them apart, so it re-asked about Python syntax when the harness
    compiled fine and merely broke the contract. The model then looked for an
    error that was not there, three times, and the sample ran on whatever came
    out -- 55 tests in the Nov 7 run died downstream of this.
    """

    def test_a_syntax_error_is_reported_as_syntax(self, tmp_path):
        _, ok, _msg, kind = agent.install_harness(
            str(tmp_path), "def (\n", "py", str(tmp_path / "log"),
            example_test={}, execution_mode="client")
        assert ok is False and kind == "syntax"

    def test_a_contract_violation_is_reported_as_contract(self, tmp_path):
        _, ok, _msg, kind = agent.install_harness(
            str(tmp_path), "print(1)\n", "py", str(tmp_path / "log"),
            example_test={}, execution_mode="client")
        assert ok is False and kind == "contract"

    def test_an_empty_harness_is_neither(self, tmp_path):
        """Re-asking a model to fix invalid Python in an empty file says
        nothing it can act on."""
        _, ok, _msg, kind = agent.install_harness(
            str(tmp_path), "   ", "py", str(tmp_path / "log"))
        assert ok is False and kind == "empty"

    def test_a_good_harness_reports_ok(self, tmp_path):
        _, ok, _msg, kind = agent.install_harness(
            str(tmp_path), TestHarnessContractIsCheckedOnEveryWrite.CONTRACT_OK,
            "py", str(tmp_path / "log"), example_test={}, execution_mode="client")
        assert ok is True and kind == "ok"
