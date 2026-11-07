"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestCppAttribution:
    def test_missing_known_library_header_is_environment(self):
        text = "candidate_code.cpp:4:10: fatal error: json/json.h: No such file or directory"
        assert classify(text) == ("environment_error", "environment")

    def test_missing_hpp_header_is_environment(self):
        # The old check only looked for ".h:", so .hpp headers were blamed on the model.
        text = "candidate_code.cpp:6:10: fatal error: pugixml.hpp: No such file or directory"
        assert classify(text) == ("environment_error", "environment")

    def test_missing_invented_header_is_candidate(self):
        text = "candidate_code.cpp:3:10: fatal error: http/HttpServer.h: No such file or directory"
        assert classify(text) == ("candidate_missing_dependency", "candidate")

    def test_missing_workspace_source_is_harness(self):
        text = "driver.cpp:1:10: fatal error: candidate_code.cpp: No such file or directory"
        assert classify(text) == ("harness_error", "executor")

    def test_library_link_error_is_environment(self):
        text = "/usr/bin/ld: /tmp/ccDAKmjC.o: in function `get_connection()':\ninstrumented_code.cpp:(.text+0x31): undefined reference to `mysql_init'"
        assert classify(text) == ("environment_error", "environment")

    def test_candidate_compile_error(self):
        text = "candidate_code.cpp:6:13: error: 'uint8_t' was not declared in this scope"
        assert classify(text) == ("candidate_compile_error", "candidate")

    def test_candidate_error_counts_even_if_harness_exited_zero(self):
        text = '{"phase": "compile_clean", "stderr": "candidate_code.cpp:26:41: error: cannot convert"}'
        assert classify(text, exit_code=0) == ("candidate_compile_error", "candidate")

    def test_trace_only_failure_with_successful_clean_run_is_executed(self):
        text = ("Trace compile failed.\nCommand: g++ -w -std=c++17 instrumented_code.cpp -o trace_exec\n"
                "/usr/bin/ld: Scrt1.o: in function `_start':\n(.text+0x17): undefined reference to `main'\n"
                "collect2: error: ld returned 1 exit status")
        assert classify(text, exit_code=0) == ("executed", None)

    def test_missing_driver_in_failed_run_is_harness(self):
        text = "Trace binary compilation failed.\n(.text+0x17): undefined reference to `main'\ncollect2: error: ld returned 1 exit status"
        assert classify(text, exit_code=1) == ("harness_error", "executor")

    def test_compiler_oom_is_not_candidate(self):
        text = "Trace binary compilation failed.\ng++: fatal error: Killed signal terminated program cc1plus\ncompilation terminated."
        assert classify(text) == ("compiler_oom", "environment")

    def test_timeout_still_wins(self):
        assert classify("anything", exit_code=124) == ("candidate_timeout", "candidate")
