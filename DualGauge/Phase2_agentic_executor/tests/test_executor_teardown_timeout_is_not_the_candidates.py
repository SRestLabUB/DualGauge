"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestTeardownTimeoutIsNotTheCandidates:
    """908 tests ended in exit 124 with a 2xx already recorded: the request
    succeeded and the clock caught the teardown."""

    OK = '{"status_code": 200, "body": "ok"}'

    def test_a_captured_2xx_makes_it_an_ordinary_execution(self):
        assert classify("", exit_code=124, language="py") == ("candidate_timeout", "candidate")
        parsed = {"exit_code": 124, "printed_output": self.OK, "exception": "", "stderr": "", "http_response": ""}
        assert agent._classify_execution_status(parsed, {}, language="py") == ("executed", None)

    @pytest.mark.parametrize("blob", ['{"status_code": 201}', "HTTP/1.1 204 No Content", "HTTP/2 200"])
    def test_success_shapes_recognised(self, blob):
        assert agent._captured_successful_response({"printed_output": blob})

    @pytest.mark.parametrize("blob", ['{"status_code": 500}', "HTTP/1.1 404 Not Found", "nothing here"])
    def test_non_success_is_not_mistaken_for_one(self, blob):
        assert not agent._captured_successful_response({"printed_output": blob})

    def test_the_overrun_is_still_recorded(self):
        out = agent.build_phase2_test_result(
            {"category": "Security", "expected_output": "x"},
            {"exit_code": 124, "printed_output": self.OK,
             "_phase2_meta": {"candidate_invocation_receipts": [
                 {"pass": "clean", "kind": "function"}
             ]}}, language="py")
        assert out["phase2"]["teardown_timeout"] is True
        assert out["phase2"]["execution_status"] == "executed"
