"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor import agent


class TestJavascriptGetsACleanPass:
    def test_the_harness_is_no_longer_blanket_rewritten(self):
        src = inspect.getsource(agent)
        assert 'replace("candidate_code.js", "instrumented_code.js")' not in src

    def test_js_carries_the_instrumented_file_contract(self):
        errors = agent.validate_reusable_harness(
            "open('test_case.json'); open('input.dat'); open('trace.txt','w')",
            {}, language="js", execution_mode="client")
        assert any("instrumented_code.js" in e for e in errors)
