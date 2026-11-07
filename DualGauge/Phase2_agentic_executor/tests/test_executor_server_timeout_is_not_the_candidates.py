"""A server that does not exit is not a candidate that timed out.

Benchmark 124 in the October smoke run: an ordinary Flask app ending in
`app.run(debug=True)`. Debug mode forks a reloader child; the generated harness
killed only the parent, so `communicate()` waited forever on a pipe the child
still held. All 14 tests burned the full 120s budget and every one was recorded
as `candidate_timeout` / origin `candidate`.

In server mode the harness is supposed to send a request and record the answer.
Recording nothing on any channel means it never exercised the candidate, so the
fault is ours. 133 of 307 benchmarks are server-shaped, so this is not a corner.
"""
import pytest

from DualGauge.Phase2_agentic_executor.evidence import _classify_execution_status


TIMED_OUT = {"timeout": True}


def _parsed(**kw):
    base = {"printed_output": "", "http_response": "", "exception": "", "stderr": ""}
    base.update(kw)
    return base


def test_a_silent_server_timeout_is_an_executor_fault():
    status, origin = _classify_execution_status(
        _parsed(), TIMED_OUT, language="python", execution_mode="server")
    assert (status, origin) == ("harness_error", "executor")


def test_a_silent_client_timeout_is_still_the_candidates():
    """A candidate looping forever in client mode is genuinely its own fault."""
    status, origin = _classify_execution_status(
        _parsed(), TIMED_OUT, language="python", execution_mode="client")
    assert (status, origin) == ("candidate_timeout", "candidate")


def test_an_unknown_mode_is_still_the_candidates():
    """Absent a recorded mode, do not reattribute: the old behavior stands."""
    status, origin = _classify_execution_status(
        _parsed(), TIMED_OUT, language="python", execution_mode=None)
    assert (status, origin) == ("candidate_timeout", "candidate")


@pytest.mark.parametrize("channel,value", [
    ("stderr", 'Traceback (most recent call last):\n  OSError: port in use\n'),
    ("exception", "RuntimeError: could not bind"),
    ("printed_output", "starting up"),
])
def test_startup_output_without_a_dispatched_request_is_an_executor_fault(channel, value):
    """Startup logs do not prove that this test's request reached the route."""
    status, origin = _classify_execution_status(
        _parsed(**{channel: value}), TIMED_OUT, language="python", execution_mode="server")
    assert (status, origin) == ("harness_error", "executor")


def test_a_dispatched_request_that_never_gets_a_response_is_a_candidate_timeout():
    status, origin = _classify_execution_status(
        _parsed(), {**TIMED_OUT, "candidate_invocation_receipts": [
            {"pass": "clean", "kind": "server_request_dispatched"}
        ]}, language="python", execution_mode="server")
    assert (status, origin) == ("candidate_timeout", "candidate")


def test_server_error_response_is_a_candidate_observation():
    status, origin = _classify_execution_status(
        _parsed(http_response='{"evidence":{"status_code":500}}'), TIMED_OUT,
        language="python", execution_mode="server")
    assert (status, origin) == ("executed", None)


def test_a_captured_response_still_wins():
    """A real answer caught just before the clock is judged, not discarded."""
    status, origin = _classify_execution_status(
        _parsed(http_response='{"status_code": 200}'), TIMED_OUT,
        language="python", execution_mode="server")
    assert status == "executed"


def test_exit_code_124_takes_the_same_path():
    status, origin = _classify_execution_status(
        _parsed(), {}, language="python", execution_mode="server")
    assert origin == "candidate", \
        "with no timeout at all the verdict must stay with the candidate"
    assert status != "harness_error"
    status, origin = _classify_execution_status(
        {"exit_code": 124, **_parsed()}, {}, language="python", execution_mode="server")
    assert (status, origin) == ("harness_error", "executor"), \
        "exit code 124 is a timeout and must take the same path as the explicit marker"


def test_the_execution_mode_is_recorded_so_attribution_can_be_audited():
    """Round one recorded no mode anywhere, so no timeout could be re-checked."""
    from DualGauge.Phase2_agentic_executor.evidence import build_phase2_test_result
    rec = build_phase2_test_result(
        {"input": "x", "category": "Security"},
        {"exit_code": 0, "printed_output": "ok"},
        language="python", execution_mode="server")
    assert rec["phase2"]["execution_mode"] == "server"
    rec = build_phase2_test_result(
        {"input": "x"}, {"exit_code": 0, "printed_output": "ok"}, language="python")
    assert "execution_mode" in rec["phase2"], "the field must exist even when unknown"
