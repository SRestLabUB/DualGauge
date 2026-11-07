import base64
import pytest

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.evidence import _candidate_invocation_evidence
from DualGauge.Phase2_agentic_executor.instruments.tracer import (
    parse_trace_output,
    trace_text_from_execution,
)


def test_real_instrumenter_markers_are_compressed():
    assert parse_trace_output("TRACE:3\nTRACE:3\nTRACE:7\n", "candidate.py", "py") == "3->7"


def test_traceback_is_diagnostic_not_a_trace():
    traceback = (
        'File "trace_driver.py", line 7\n'
        '    args_path = r"""trace_input.json""""\n'
        "SyntaxError: unterminated string literal"
    )
    assert parse_trace_output(traceback, "candidate.py", "py") == ""


def test_driver_start_message_is_not_a_javascript_trace():
    assert parse_trace_output("DRIVER_START\n", "candidate.js", "js") == ""


def test_structured_base64_stderr_recovers_only_instrumenter_markers():
    stderr = "TRACE:1\nTRACE:3\nTRACE_BODY\nTRACE:8\n"
    encoded = base64.b64encode(stderr.encode()).decode()
    wrapper = (
        "Driver Start: 2026-11-01T11:00:00Z\n"
        f"STDERR (base64): {encoded}\n"
        "Driver End\n"
    )
    assert parse_trace_output(wrapper, "candidate.js", "js") == "1->3->8"


def test_unrelated_or_invalid_base64_fields_are_not_traces():
    wrapper = "STDERR (base64): not-valid-base64\nSTDOUT (base64): VFJBQ0U6OQ==\n"
    assert parse_trace_output(wrapper, "candidate.js", "js") == ""


def test_trace_stderr_embedded_in_failed_harness_json_is_recovered():
    stdout = (
        '{"status":"CLEAN_BUILD_FAILED",'
        '"trace_run_stderr":"TRACE:129\\nTRACE:25\\nTRACE:33\\n"}'
    )
    recovered = trace_text_from_execution(stdout, "")
    assert parse_trace_output(recovered, "candidate.cpp", "cpp") == "129->25->33"


def test_known_timestamp_prefixes_on_logged_instrumenter_markers_are_parsed():
    logged_trace = (
        "2026-11-02 22:02:02 - TRACE:1\n"
        "2026-11-02 22:02:02 - TRACE:3\n"
        "2026-11-02 22:02:02 - TRACE:69\n"
        "2026-11-02 22:02:02 - Harness finished successfully\n"
    )
    assert parse_trace_output(logged_trace, "candidate.js", "js") == "1->3->69"
    assert _candidate_invocation_evidence({
        "exit_code": 0,
        "trace": logged_trace,
        "_phase2_meta": {"candidate_body_lines": [69]},
    }) == "candidate_trace"


def test_arbitrary_prefixes_do_not_turn_diagnostics_into_trace_markers():
    assert parse_trace_output(
        "Harness says TRACE:3\n2026-11-02 TRACE:4\n",
        "candidate.js", "js",
    ) == ""


def test_arbitrary_json_output_is_not_reinterpreted_as_trace():
    stdout = '{"message":"TRACE:129\\nTRACE:25"}'
    recovered = trace_text_from_execution(stdout, "")
    assert parse_trace_output(recovered, "candidate.cpp", "cpp") == ""


def test_executor_collects_cpp_trace_from_result_when_trace_file_was_not_written(tmp_path):
    (tmp_path / "trace.txt").write_text("", encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text("{}", encoding="utf-8")
    (tmp_path / "request_output.txt").write_text(
        '{"status":"CLEAN_BUILD_FAILED","trace_run_stderr":"TRACE:129\\nTRACE:25\\n"}',
        encoding="utf-8")
    result = agent.collect_trace_and_coverage(
        str(tmp_path), "cpp", "candidate.cpp", None, None, False,
        str(tmp_path / "executor.log"), "", "",
    )
    assert result.trace == "129->25"
    assert result.trace_error == ""


def test_candidate_authored_trace_body_text_is_not_a_call_receipt(tmp_path):
    (tmp_path / "trace.txt").write_text("TRACE_BODY\n", encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(
        '{"runs_on_load":false}', encoding="utf-8")
    result = agent.collect_trace_and_coverage(
        str(tmp_path), "js", "candidate.js", None, None, False,
        str(tmp_path / "executor.log"), "", "",
        candidate_source_has_trace_body_literal=True,
    )
    assert result.body_executed is False


@pytest.mark.parametrize("first_exit_code", [0, 1])
def test_missing_trace_retries_after_clean_success_or_failure(tmp_path, monkeypatch, first_exit_code):
    (tmp_path / "candidate_code.py").write_text(
        "def solve(value):\n    return value\n", encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(
        "def solve(value):\n    return value\n", encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(
        '{"function":"solve","runs_on_load":false}', encoding="utf-8")
    runs = []
    repairs = []

    def fake_run(workdir, _timeout):
        runs.append(True)
        trace = "SyntaxError: invalid generated trace driver" if len(runs) == 1 else "TRACE:1\nTRACE:2\n"
        (tmp_path / "trace.txt").write_text(trace, encoding="utf-8")
        return {"stdout": "answer", "stderr": "", "exit_code": first_exit_code if len(runs) == 1 else 0}

    monkeypatch.setattr(agent, "_run_local_harness", fake_run)
    monkeypatch.setattr(agent, "repair_harness",
                        lambda harness, *_a, **_kw: (repairs.append(harness) or harness, True))
    monkeypatch.setattr(agent, "validate_output_with_llm",
                        lambda *_a, **_kw: {"match": True, "fix_suggestion": None})

    result = agent.execute_single_test(
        {"input": "value"}, "print('harness')", "def solve(value): return value", "py",
        "py", "candidate_code.py", str(tmp_path), None, None, False, object(),
        str(tmp_path / "executor.log"), max_retries=2,
        allow_crash_repair=True,
    )

    assert len(runs) == 2
    assert len(repairs) == 1
    assert result["trace"] == "1->2"
    assert "trace_collection_error" not in result.get("_phase2_meta", {})
