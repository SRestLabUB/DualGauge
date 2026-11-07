"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestServerErrorNeedsMoreThanARetryLog:
    """The prompts mandate a retry loop that logs 'connection refused' on its
    first attempt; 201 tests were labelled server_error with a 2xx in the same
    blob."""

    def test_refused_with_no_success_is_a_server_error(self):
        assert classify("connection refused", exit_code=0, language="py") == ("candidate_server_error", "candidate")

    def test_refused_then_answered_is_not(self):
        parsed = {"exit_code": 0, "stderr": "connection refused\nretrying\nHTTP/1.1 200 OK",
                  "printed_output": "", "exception": "", "http_response": ""}
        assert agent._classify_execution_status(parsed, {}, language="py")[0] != "candidate_server_error"
