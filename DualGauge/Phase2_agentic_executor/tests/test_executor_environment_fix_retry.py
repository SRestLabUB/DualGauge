"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor import agent


class TestEnvironmentFixRetry:
    def test_a_none_retry_breaks_instead_of_crashing(self):
        src = inspect.getsource(agent.execute_single_test)
        i = src.index("fix_script = retry_fix_script")
        assert "if not fix_script:" in src[i:i + 400]
