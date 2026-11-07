"""Loading a module is not the same as running one of its functions.

Two signals were being treated as one. For JavaScript, `candidate_body_executed`
was set either by the instrumenter's TRACE_BODY marker, which really does mean a
function body ran, or -- when `runs_on_load` is true and TRACE_BODY is absent --
by *any* `TRACE:<line>` in the output. For a server, `runs_on_load` is true and
its own startup emits trace lines, so the weak path claimed a function body had
run whenever the file loaded.

`_candidate_invocation_evidence` made the same conflation on the other side, by
merging `candidate_body_lines` into `candidate_module_lines` before intersecting
them with the trace. Once merged there is no way to ask which kind of line was
reached.

Both are now kept apart. `_candidate_logic_ran` still accepts either, because
its question is whether the candidate ran at all -- a module-level program that
correctly prints nothing is the candidate's answer, not our missing output.
"""
import inspect

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.evidence import (
    _candidate_invocation_evidence,
    _candidate_logic_ran,
)


def _result(trace="", exit_code=0, **meta):
    return {"trace": trace, "exit_code": exit_code, "_phase2_meta": meta}


# --- the two signals are distinct -------------------------------------------

def test_a_function_body_line_is_invocation():
    assert _candidate_invocation_evidence(
        _result("12->14", candidate_body_lines=[12, 14])) == "candidate_trace"


def test_a_module_line_alone_is_only_startup():
    assert _candidate_invocation_evidence(
        _result("3->4", candidate_module_lines=[3, 4])) == "candidate_trace_startup_only"


def test_a_body_line_wins_when_both_are_reached():
    """Loading the module and then calling into it is still an invocation."""
    assert _candidate_invocation_evidence(
        _result("3->12", candidate_body_lines=[12],
                candidate_module_lines=[3])) == "candidate_trace"


def test_the_weak_javascript_signal_is_reported_as_startup():
    assert _candidate_invocation_evidence(
        _result(candidate_module_executed=True)) == "candidate_trace_startup_only"


def test_the_strong_javascript_signal_is_reported_as_invocation():
    assert _candidate_invocation_evidence(
        _result(candidate_body_executed=True)) == "candidate_trace"


# --- but silence still belongs to the candidate either way -------------------

def test_module_level_execution_still_counts_as_the_candidate_running():
    """benchmark 127's shape: a candidate that correctly prints nothing."""
    assert _candidate_logic_ran(_result(candidate_module_executed=True)) is True
    assert _candidate_logic_ran(_result(candidate_body_executed=True)) is True


def test_a_nonzero_exit_is_not_a_clean_run():
    assert _candidate_logic_ran(
        _result(exit_code=1, candidate_module_executed=True)) is False


# --- the wiring ---------------------------------------------------------------

def test_the_runs_on_load_fallback_no_longer_claims_a_body_ran():
    """The weak path must set the module flag, never the body flag."""
    src = inspect.getsource(agent.collect_trace_and_coverage)
    start = src.index('if entrypoint.get("runs_on_load") is True:')
    assigned = src[start:start + 200]
    assert "candidate_module_executed = bool(" in assigned
    assert "candidate_body_executed = bool(" not in assigned


def test_both_flags_reach_the_record():
    src = inspect.getsource(agent)
    assert 'result_meta["candidate_body_executed"] = True' in src
    assert 'result_meta["candidate_module_executed"] = True' in src


def test_the_collector_returns_named_fields():
    """It returned a bare tuple, and adding a field silently shifted what the
    callers' indexes meant; two of the three call sites read the wrong one."""
    assert agent.TraceCollection._fields == (
        "trace", "coverage", "body_executed", "module_executed", "trace_error")


def test_server_mode_still_refuses_a_trace():
    """Kept deliberately: a body line does not prove a request was routed."""
    import inspect as _inspect

    from DualGauge.Phase2_agentic_executor import evidence
    src = _inspect.getsource(evidence.build_phase2_test_result)
    gate = src[src.index('if execution_mode == "server":'):]
    accepted = gate[:gate.index("status, origin")]
    assert '"candidate_trace"' not in accepted
    assert '"server_response"' in accepted
