"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestParseTimeVersusRuntimeSyntaxError:
    JS_RUNTIME = ("/workspace/instrumented_code.js:10\n    let r = new RegExp(s, 'g');\n"
                  "SyntaxError: Invalid regular expression\n    at new RegExp (<anonymous>)\n"
                  "    at f (/workspace/instrumented_code.js:10:17)")
    JS_PARSE = ("/workspace/candidate_code.js:4\n  const x = ;\n            ^\n\n"
                "SyntaxError: Unexpected token ';'\n    at wrapSafe (node:internal/modules/cjs/loader:1472:18)")
    PY_PARSE = 'File "/workspace/instrumented_code.py", line 3\n    def f(:\n          ^\nSyntaxError: invalid syntax'
    PY_RUNTIME = ('Traceback (most recent call last):\n  File "/workspace/candidate_code.py", line 7, in build\n'
                  '    re.compile(pat)\nSyntaxError: bad pattern')

    def test_a_runtime_syntax_error_is_not_a_build_failure(self):
        assert classify(self.JS_RUNTIME, language="js")[0] == "candidate_runtime_error"
        assert classify(self.PY_RUNTIME, language="py")[0] == "candidate_runtime_error"

    def test_a_parse_time_failure_still_is(self):
        assert classify(self.JS_PARSE, language="js") == ("candidate_compile_error", "candidate")
        assert classify(self.PY_PARSE, language="py") == ("candidate_compile_error", "candidate")

    def test_the_instrumented_file_counts_as_the_candidate(self):
        """The trace pass runs instrumented_code.*, so a candidate that does not
        parse is reported against that name."""
        assert agent._candidate_syntax_error(self.PY_PARSE)

    def test_candidate_syntax_captured_in_trace_diagnostic_is_build_failure(self):
        parsed = {"exit_code": 0, "exception": "", "printed_output": "",
                  "http_response": "", "stderr": ""}
        diagnostic = ("/workspace/instrumented_code.js:46\n"
                      "  if (rep[b'ip']) {\n"
                      "SyntaxError: Unexpected token '['\n")
        status = agent._classify_execution_status(
            parsed, {"harness_error": True,
                     "trace_collection_error": diagnostic}, language="js")
        assert status == ("candidate_compile_error", "candidate")
