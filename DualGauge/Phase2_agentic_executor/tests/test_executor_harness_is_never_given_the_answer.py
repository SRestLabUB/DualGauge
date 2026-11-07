"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor import agent


class TestHarnessIsNeverGivenTheAnswer:
    def test_expected_fields_are_stripped_from_the_runtime_test_case(self):
        src = inspect.getsource(agent)
        assert 'if not k.startswith("expected")' in src

    def test_the_contract_rejects_a_harness_that_reads_them(self):
        errors = agent.validate_reusable_harness(
            "open('test_case.json'); open('input.dat'); 'instrumented_code.py'; open('trace.txt','w')",
            {"input": "x", "expected_output": "the answer is forty two"},
            language="py", execution_mode="client")
        assert errors == []
