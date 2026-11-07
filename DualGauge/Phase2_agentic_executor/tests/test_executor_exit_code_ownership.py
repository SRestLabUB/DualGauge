"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestExitCodeOwnership:
    def test_126_is_a_harness_fault(self):
        assert classify("", exit_code=126, language="py") == ("harness_error", "executor")

    def test_ordinary_nonzero_is_still_the_candidates(self):
        assert classify("boom", exit_code=1, language="py") == ("candidate_runtime_error", "candidate")
