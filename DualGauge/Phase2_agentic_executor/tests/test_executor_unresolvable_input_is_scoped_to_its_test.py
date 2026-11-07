"""Regression coverage retained from the pipeline reliability suite."""
import inspect
import pytest

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestUnresolvableInputIsScopedToItsTest:
    def test_a_missing_input_file_raises_a_typed_error(self, tmp_path):
        with pytest.raises(agent.InputResolutionError):
            agent.resolve_effective_input({"input_file_path": "nope.txt"}, str(tmp_path), str(tmp_path / "log"))

    def test_it_classifies_as_an_executor_fault(self):
        status, origin = agent._classify_execution_status(
            {"exit_code": 1, "exception": "missing"}, {"input_resolution_error": True}, language="py")
        assert (status, origin) == ("input_resolution_error", "executor")

    def test_the_loop_records_it_rather_than_aborting(self):
        src = inspect.getsource(execution_sample.execute_sample)
        assert "except InputResolutionError" in src
