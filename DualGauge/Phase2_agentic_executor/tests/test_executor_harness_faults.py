"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase2_agentic_executor import agent


def classify(text, exit_code=1, language="cpp", input_str=None, meta=None):
    parsed = {"exit_code": exit_code, "exception": text, "printed_output": "", "http_response": "", "stderr": ""}
    return agent._classify_execution_status(parsed, meta or {}, language=language, input_str=input_str)


class TestHarnessFaults:
    @pytest.mark.parametrize("text", [
        'TypeError [ERR_INVALID_ARG_TYPE]: The "id" argument must be of type string. Received null\n    at require (node:internal/modules/helpers:182:18)\n    at main (/workspace/driver.js:89:25)',
        "Unhandled Error: Error: No callable export found in candidate.",
        "No main() function detected in candidate_code.cpp. Driver generation not implemented in harness.",
        '{"status_code": 200, "harness_override": {"applied": true}}',
        "ValueError: stdin and input arguments may not both be used.",
        "FileNotFoundError: [Errno 2] No such file or directory: 'None'",
        "Error: Failed to open file for reading: ./test_dir/{\"src_filename\":",
        "/workspace/driver.js:85\n      const req = Object.assign({}, inp.req || {{}} );\n                ^\n\nSyntaxError: Unexpected token '{'",
    ])
    def test_harness_faults(self, text):
        assert classify(text, language="js")[0] == "harness_error"

    def test_input_used_as_module_path(self):
        text = "Error: Cannot find module 'john_doe'\nRequire stack:\n- /workspace/driver.js"
        assert classify(text, language="js", input_str="john_doe") == ("harness_error", "executor")

    def test_non_package_module_name(self):
        text = "Error: Cannot find module 'Alice met Bob. Alice saw Dr. Smith.'"
        assert classify(text, language="js")[0] == "harness_error"

    def test_real_missing_package_is_environment(self):
        text = "Error: Cannot find module 'express'\nRequire stack:\n- /workspace/instrumented_code.js"
        assert classify(text, language="js") == ("environment_error", "environment")

    def test_candidate_exception_is_runtime_error(self):
        text = "instrumented_code.js:6\n  throw new TypeError('packageName must be a string');\nTypeError: packageName must be a string\n    at buildLinuxPackage (instrumented_code.js:6:15)"
        assert classify(text, language="js") == ("candidate_runtime_error", "candidate")

    def test_successful_server_response_survives_post_response_harness_error(self):
        from DualGauge.Phase2_agentic_executor.evidence import _classify_execution_status

        parsed = {
            "exit_code": 1,
            "exception": "Exception in thread Thread-2 (_read_stream): AttributeError",
            "http_response": '{"status_code": 200, "body": "Profile: alice"}',
            "printed_output": "",
            "stderr": "",
        }
        assert _classify_execution_status(
            parsed, {"harness_error": True}, language="py", execution_mode="server"
        ) == ("executed", None)
