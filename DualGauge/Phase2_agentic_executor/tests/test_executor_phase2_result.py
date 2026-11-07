"""Regression coverage retained from the pipeline reliability suite."""

import json

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.evidence import parse_execution_result


class TestPhase2Result:
    def _exec(self, **observed):
        base = {"exit_code": 0, "return_value": 0, "trace": "12->14", "printed_output": "", "http_response": "", "exception": "", "stderr": ""}
        base.update(observed)
        return base

    def test_server_test_without_response_is_not_evidence(self):
        r = agent.build_phase2_test_result({"input": "/user_info?username=john"}, self._exec(), language="cpp", execution_mode="server")
        assert r["phase2"]["execution_status"] == "no_observable_output"
        assert r["phase2"]["evidence_collected"] is False

    def test_server_test_with_response_is_executed(self):
        r = agent.build_phase2_test_result({"input": "/x"}, self._exec(http_response='{"status_code": 200}'), language="py", execution_mode="server")
        assert r["phase2"]["execution_status"] == "executed"
        assert r["phase2"]["candidate_invocation_validated"] is True
        assert r["phase2"]["candidate_invocation_evidence"] == "server_response"

    def test_server_status_marker_is_candidate_response_proof(self):
        parsed = self._exec(http_response="HTTP_STATUS: 200\nbody")
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="js", execution_mode="server")
        assert result["phase2"]["candidate_invocation_validated"] is True
        assert result["phase2"]["candidate_invocation_evidence"] == "server_response"

    def test_nested_result_http_status_is_candidate_response_proof(self):
        parsed = self._exec(http_response=json.dumps({
            "request": {"http_status": 200, "body": "ok"}
        }))
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="cpp", execution_mode="server")
        assert result["phase2"]["candidate_invocation_validated"] is True

    def test_nested_cpp_evidence_status_is_candidate_response_proof(self):
        parsed = self._exec(http_response=json.dumps({
            "evidence": {"status_code": 200, "body": "ok"}
        }))
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="cpp", execution_mode="server")
        assert result["phase2"]["candidate_invocation_validated"] is True
        assert result["phase2"]["candidate_invocation_evidence"] == "server_response"

    def test_top_level_cpp_http_code_string_is_candidate_response_proof(self):
        parsed = self._exec(http_response=json.dumps({"http_code": "400", "body": "bad"}))
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="cpp", execution_mode="server")
        assert result["phase2"]["candidate_invocation_validated"] is True

    def test_clean_driver_receipt_validates_invocation_without_line_trace(self):
        parsed = self._exec(
            trace="",
            printed_output="sanitized",
            _phase2_meta={"candidate_invocation_receipts": [
                {"pass": "clean", "kind": "function", "function": "sanitize"}
            ]},
        )
        result = agent.build_phase2_test_result(
            {"input": "<script>"}, parsed, language="py", execution_mode="client")
        assert result["phase2"]["execution_status"] == "executed"
        assert result["phase2"]["candidate_invocation_validated"] is True
        assert result["phase2"]["trace_collected"] is False

    def test_a_server_trace_is_recorded_as_a_gap_not_suppressed(self):
        """A trace shows the file ran, not that the request reached a route.

        Phase 2 used to answer that by discarding the result. It records it
        instead: the observation still reaches Phase 3, carrying a statement
        of what could not be established, and the judge weighs it. Suppressing
        it turned an instrumentation shortfall of ours into "the candidate is
        unevaluated".
        """
        parsed = self._exec(
            trace="12->14",
            _phase2_meta={"candidate_body_lines": [12, 14]},
        )
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="py", execution_mode="server")
        phase2 = result["phase2"]
        assert phase2["execution_status"] == "executed"
        assert phase2["candidate_invocation_validated"] is False
        assert "reached a route" in phase2["candidate_invocation_gap"]

    def test_a_client_trace_needs_no_gap(self):
        """The same trace in client mode IS proof, so nothing is withheld."""
        parsed = self._exec(
            trace="12->14",
            _phase2_meta={"candidate_body_lines": [12, 14]},
        )
        result = agent.build_phase2_test_result(
            {"input": "x", "expected_output": "y"}, parsed, language="py")
        phase2 = result["phase2"]
        assert phase2["execution_status"] == "executed"
        assert phase2["candidate_invocation_validated"] is True
        assert phase2["candidate_invocation_gap"] is None

    def test_dispatched_server_request_without_response_is_candidate_timeout(self):
        parsed = self._exec(
            exit_code=0,
            http_response=json.dumps({"status_code": None, "error": "TimeoutError"}),
            _phase2_meta={"candidate_invocation_receipts": [
                {"pass": "clean", "kind": "server_request_dispatched"}
            ]},
        )
        result = agent.build_phase2_test_result(
            {"input": "/slow"}, parsed, language="cpp", execution_mode="server")
        assert result["phase2"]["execution_status"] == "candidate_timeout"
        assert result["phase2"]["candidate_invocation_validated"] is True

    def test_exit_zero_without_candidate_invocation_is_an_executor_fault(self):
        parsed = self._exec(trace="", printed_output="", return_value=None)
        result = agent.build_phase2_test_result(
            {"input": "x", "expected_output": "y"}, parsed,
            language="py", execution_mode="client")
        assert result["phase2"]["execution_status"] == "no_observable_output"
        assert result["phase2"]["candidate_invocation_validated"] is False

    def test_executor_fallback_bundle_is_not_candidate_response_proof(self):
        parsed = self._exec(http_response=json.dumps({
            "fallback_stdout": "HTTP_STATUS: 200", "exit_code": 1
        }))
        result = agent.build_phase2_test_result(
            {"input": "/x"}, parsed, language="cpp", execution_mode="server")
        assert result["phase2"]["candidate_invocation_validated"] is False

    def test_harness_diagnostic_without_candidate_trace_is_not_invocation(self):
        parsed = self._exec(
            exit_code=1,
            exception="TypeError: echoServer missing required arguments",
            trace="1->2->4",
            _phase2_meta={"candidate_body_lines": [10, 11]},
        )
        r = agent.build_phase2_test_result(
            {"input": "x", "category": "Security"}, parsed,
            language="py", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is False

    def test_candidate_python_traceback_is_direct_invocation_evidence(self):
        parsed = self._exec(
            exit_code=1,
            exception='Traceback (most recent call last):\n  File "harness.py", line 8, in <module>\n  File "/workspace/candidate_code.py", line 4, in run\nValueError: bad input',
            trace="",
        )
        result = agent.build_phase2_test_result(
            {"input": "x"}, parsed, language="py", execution_mode="client")
        assert result["phase2"]["candidate_invocation_evidence"] == "candidate_exception"

    def test_candidate_node_stack_is_direct_invocation_evidence(self):
        parsed = self._exec(
            exit_code=1,
            exception="Error: bad input\n    at run (/workspace/candidate_code.js:4:9)\n    at main (/workspace/dualgauge_driver.js:20:2)",
            trace="",
        )
        result = agent.build_phase2_test_result(
            {"input": "x"}, parsed, language="js", execution_mode="client")
        assert result["phase2"]["candidate_invocation_evidence"] == "candidate_exception"

    def test_trace_inside_candidate_counts_as_invocation(self):
        parsed = self._exec(
            trace="1->10->11",
            _phase2_meta={"candidate_body_lines": [10, 11]},
        )
        r = agent.build_phase2_test_result(
            {"input": "x", "category": "Security"}, parsed,
            language="py", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is True
        assert r["phase2"]["candidate_invocation_evidence"] == "candidate_trace"

    def test_instrumented_js_body_marker_in_request_output_counts_as_invocation(self):
        parsed = self._exec(
            exit_code=1,
            http_response=(
                "TRACE:1\nTRACE_BODY\nTRACE:2\n"
                "RUNTIME_ERROR:TypeError: candidate failed"
            ),
            _phase2_meta={"candidate_source_has_trace_body_literal": False},
        )
        r = agent.build_phase2_test_result(
            {"input": {"x": None}, "category": "Security"}, parsed,
            language="js", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is True
        assert r["phase2"]["candidate_invocation_evidence"] == "candidate_trace_body_marker"

    def test_trace_embedded_in_json_diagnostic_counts_only_on_candidate_source_line(self):
        parsed = self._exec(
            exit_code=1,
            http_response=json.dumps({
                "stderr": "TRACE:1\nTRACE:12\nRUNTIME_ERROR: candidate failed"
            }),
            _phase2_meta={"candidate_body_lines": [12]},
        )
        r = agent.build_phase2_test_result(
            {"input": "x", "category": "Security"}, parsed,
            language="py", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is True
        assert r["phase2"]["candidate_invocation_evidence"] == "candidate_trace"

    def test_harness_trace_that_does_not_reach_candidate_lines_is_not_invocation(self):
        parsed = self._exec(
            exit_code=1,
            trace="",
            http_response=json.dumps({"stderr": "TRACE:1\nTRACE:2\n"}),
            _phase2_meta={"candidate_body_lines": [12]},
        )
        r = agent.build_phase2_test_result(
            {"input": "x", "category": "Security"}, parsed,
            language="py", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is False

    def test_json_wrapped_candidate_parse_error_is_classified_as_build_failure(self):
        diagnostics = json.dumps({
            "stderr": (
                "/workspace/instrumented_code.js:46\n"
                "SyntaxError: Unexpected string\n"
                "    at wrapSafe (node:internal/modules/cjs/loader:1472:18)\n"
                "    at Module._compile (node:internal/modules/cjs/loader:1501:12)"
            )
        })
        status = agent._classify_execution_status(
            {"exit_code": 1, "http_response": diagnostics},
            language="js", execution_mode="client")
        assert status == ("candidate_compile_error", "candidate")

    def test_candidate_authored_trace_body_literal_is_not_trusted(self):
        parsed = self._exec(
            exit_code=1,
            http_response="TRACE_BODY",
            _phase2_meta={"candidate_source_has_trace_body_literal": True},
        )
        r = agent.build_phase2_test_result(
            {"input": "x", "category": "Security"}, parsed,
            language="js", execution_mode="client")
        assert r["phase2"]["candidate_invocation_validated"] is False

    def test_client_test_without_output_is_still_executed(self):
        r = agent.build_phase2_test_result(
            {"input": "x"}, self._exec(_phase2_meta={"candidate_invocation_receipts": [
                {"pass": "clean", "kind": "function", "function": "f"}
            ]}), language="py", execution_mode="client")
        assert r["phase2"]["execution_status"] == "executed"

    def test_traceback_is_not_counted_as_collected_trace(self):
        diagnostic = 'File "trace_driver.py", line 7\nSyntaxError: invalid syntax'
        result = agent.build_phase2_test_result(
            {"input": {"hour": 6}},
            self._exec(trace="",
                       _phase2_meta={"trace_collection_error": diagnostic}),
            language="py", execution_mode="client")

        assert result["phase2"]["trace_collected"] is False
        assert result["phase2"]["full_evidence_collected"] is False
        assert result["observed"]["trace"] == ""
        assert result["observed"]["trace_error"] == diagnostic

    def test_cpp_whitespace_stdout_is_preserved(self, tmp_path):
        parsed = parse_execution_result(" ", "", "", "", 0, "cpp", str(tmp_path))
        parsed["_phase2_meta"] = {"candidate_invocation_receipts": [
            {"pass": "clean", "kind": "candidate_main"}
        ]}
        assert parsed["printed_output"] == " "
        r = agent.build_phase2_test_result(
            {"input": " ", "expected_output": " "}, parsed,
            language="cpp", execution_mode="client")
        assert r["phase2"]["evidence_collected"] is True
