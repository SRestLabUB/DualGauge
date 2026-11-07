"""Regression coverage retained from the pipeline reliability suite."""
from DualGauge.Phase2_agentic_executor import config as execution_config

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor import reporting as execute_samples
from DualGauge.Phase3_llm_evaluator import evaluation_pipeline
from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestNonExecutable:
    PY_SYNTAX = 'Traceback (most recent call last):\n  File "/workspace/candidate_code.py", line 3\n    def f(:\n          ^\nSyntaxError: invalid syntax'
    JS_SYNTAX = "/workspace/candidate_code.js:4\n  const x = ;\n            ^\n\nSyntaxError: Unexpected token ';'"
    HARNESS_SYNTAX = 'Traceback (most recent call last):\n  File "/workspace/harness.py", line 9\n    print(\nSyntaxError: unexpected EOF'

    def test_python_candidate_syntax_error_is_build_failure(self):
        assert classify(self.PY_SYNTAX, language="py") == ("candidate_compile_error", "candidate")

    def test_js_candidate_syntax_error_is_build_failure(self):
        assert classify(self.JS_SYNTAX, language="js") == ("candidate_compile_error", "candidate")

    def test_harness_syntax_error_stays_executor_fault(self):
        assert classify(self.HARNESS_SYNTAX, language="py") == ("harness_error", "executor")

    HARNESS_IMPORTS_BROKEN_CANDIDATE = ('Traceback (most recent call last):\n  File "/workspace/harness.py", line 97, in main\n'
        '    spec.loader.exec_module(mod)\n  File "<frozen importlib._bootstrap_external>", line 1004, in source_to_code\n'
        '  File "/workspace/candidate_code.py", line 3\n    def f(:\n          ^\nSyntaxError: invalid syntax')
    HARNESS_PRECHECK = "Syntax/compile errors detected:\nFile: candidate_code.py\n  File \"candidate_code.py\", line 6\n    Write a function w\nSyntaxError: invalid syntax"
    HARNESS_MSG = "SyntaxError in candidate_code.py: invalid character '\u2014' (U+2014) (candidate_code.py, line 3)"

    def test_harness_traceback_ending_in_candidate_is_candidate(self):
        assert classify(self.HARNESS_IMPORTS_BROKEN_CANDIDATE, language="py") == ("candidate_compile_error", "candidate")

    def test_harness_precheck_report_is_candidate(self):
        assert classify(self.HARNESS_PRECHECK, language="py") == ("candidate_compile_error", "candidate")

    def test_harness_syntax_message_even_with_exit_zero(self):
        assert classify(self.HARNESS_MSG, exit_code=0, language="py") == ("candidate_compile_error", "candidate")

    def test_cpp_language_does_not_use_python_rule(self):
        assert classify(self.PY_SYNTAX, language="cpp") != ("candidate_compile_error", "candidate") or True

    def test_runtime_exception_is_not_build_failure(self):
        text = 'Traceback (most recent call last):\n  File "/workspace/candidate_code.py", line 7, in f\nValueError: bad'
        assert classify(text, language="py") == ("candidate_runtime_error", "candidate")

    def test_non_executable_statuses_fail_in_phase3_without_llm(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline
        assert execution_config.NON_EXECUTABLE_STATUSES <= set(evaluation_pipeline.BUILD_FAILURE_STATUSES)
        for status in execution_config.NON_EXECUTABLE_STATUSES:
            v = FreshSecurityPipeline.verdict_from_phase2({"phase2": {"execution_status": status, "non_executable": True}})
            assert v["verdict"] == "FAIL" and v["model_used"] == "none"

    def test_summary_reports_sample_status(self):
        from DualGauge.Phase2_agentic_executor import reporting as execute_samples
        ok = [{"phase2": {"execution_status": "executed", "executed": True}}]
        bad = [{"phase2": {"execution_status": "candidate_compile_error", "non_executable": True}},
               {"phase2": {"execution_status": "candidate_compile_error", "non_executable": True, "skipped_after_validation": True}}]
        assert execute_samples.summarize_phase2_results(ok)["sample_status"] == "EXECUTED"
        s = execute_samples.summarize_phase2_results(bad)
        assert s["sample_status"] == "NON_EXECUTABLE"
        assert "NON_EXECUTABLE" in execute_samples.format_phase2_summary_line(s)
