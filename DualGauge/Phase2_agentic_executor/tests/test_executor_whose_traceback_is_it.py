"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestWhoseTracebackIsIt:
    CANDIDATE = ('Traceback (most recent call last):\n  File "/workspace/harness.py", line 97, in main\n'
                 '    mod.solve(data)\n  File "/workspace/candidate_code.py", line 12, in solve\n'
                 '    raise ValueError("bad")\nValueError: bad')
    HARNESS = ('Traceback (most recent call last):\n  File "/workspace/harness.py", line 97, in main\n'
               '    json.dumps(x)\n  File "/workspace/harness.py", line 40, in enc\n'
               '    raise TypeError("x")\nTypeError: x')

    def test_candidate_exception_is_not_a_harness_fault(self):
        assert classify(self.CANDIDATE, language="py") == ("candidate_runtime_error", "candidate")

    def test_harness_exception_still_is(self):
        assert classify(self.HARNESS, language="py") == ("harness_error", "executor")

    def test_a_harness_syntax_error_is_always_ours(self):
        assert classify('File "/workspace/harness.py", line 9\nSyntaxError: bad', language="py") \
            == ("harness_error", "executor")
