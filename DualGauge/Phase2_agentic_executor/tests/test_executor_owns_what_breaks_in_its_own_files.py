"""A failure inside a file the executor wrote is not the candidate's.

Two round-six samples were charged to the candidate for our own mistakes, and
both were invisible because the attribution rules named only harness.py:

    python/72   11 tests  traceback innermost frame = dualgauge_server.py
    javascript/192  12    SyntaxError in harness_node_driver.js, line 152

In js/192 node never loaded the candidate at all -- the driver the harness
generated did not parse -- and the result still read candidate_runtime_error.

Reclassifying every one of round six's 1233 candidate-attributed tests under
these rules moves exactly these 23 and nothing else, so "failures we own" was
understated by 23 tests (executor 200 -> 223). The direction matters: a rule
that pulled genuine candidate failures onto us would flatter the benchmark.
"""
import pytest

from DualGauge.Phase2_agentic_executor.evidence import (
    _innermost_frame_is_harness,
    _is_our_file,
    _js_syntax_error_is_in_our_file,
)

PYTHON_72 = '''Server harness execution failed: 'int' object is not iterable
Traceback (most recent call last):
  File "/workspace/harness.py", line 128, in main
    result = serve_and_request(port, payload)
  File "/workspace/dualgauge_server.py", line 301, in serve_and_request
    server = ServerUnderTest(command if command is not None else argv,
  File "/workspace/dualgauge_server.py", line 124, in __init__
    argv = [str(a) for a in argv]
TypeError: 'int' object is not iterable
'''

CANDIDATE_RAISED = '''Traceback (most recent call last):
  File "/workspace/harness.py", line 40, in main
    result = run(payload)
  File "/workspace/candidate_code.py", line 7, in run
    return 1 / 0
ZeroDivisionError: division by zero
'''

JS_192 = """TRACE:/workspace/harness_node_driver.js:152
TRACE:})();
TRACE:^
TRACE:
TRACE:SyntaxError: Unexpected token '}'
TRACE:    at wrapSafe (node:internal/modules/cjs/loader:1472:18)
TRACE:    at Module._compile (node:internal/modules/cjs/loader:1501:20)
"""

JS_7 = """Harness started
Wrote driver: harness_node_driver_250d150c67d64e029e03f738abee11a7.js
Driver finished with return code: 1
SyntaxError: Unexpected end of JSON input
    at JSON.parse (<anonymous>)
    at /workspace/candidate_code.js:9:14
"""


# --- which files are ours --------------------------------------------------

@pytest.mark.parametrize("name", [
    "harness.py", "driver.py", "runner.py",
    "dualgauge_server.py", "dualgauge_call.js", "dualgauge_http.py",
    "harness_node_driver.js", "harness_node_driver_250d150c.js",
    "harness-2.py", "harness.mjs",
])
def test_our_own_files_are_recognised(name):
    assert _is_our_file(name)


@pytest.mark.parametrize("name", [
    "candidate_code.py", "candidate_code.js", "instrumented_code.js",
    "loader.js", "app.py", "server.js", "index.mjs",
    # Not ours merely for containing the word.
    "my_harness_helper.py",
])
def test_the_candidates_files_are_not_ours(name):
    assert not _is_our_file(name)


# --- python/72 -------------------------------------------------------------

def test_a_traceback_ending_in_our_runner_is_ours():
    assert _innermost_frame_is_harness(PYTHON_72)


def test_a_traceback_ending_in_the_candidate_is_still_the_candidates():
    """The rule must not reach through harness.py to claim every traceback."""
    assert not _innermost_frame_is_harness(CANDIDATE_RAISED)


def test_a_bare_mention_of_the_harness_with_no_frames_still_counts():
    """Pre-existing behaviour, kept: some logs carry no frame lines at all."""
    assert _innermost_frame_is_harness("harness.py blew up somehow")


def test_nothing_at_all_is_not_ours():
    assert not _innermost_frame_is_harness("")


# --- javascript/192 --------------------------------------------------------

def test_a_syntax_error_in_our_driver_is_ours():
    assert _js_syntax_error_is_in_our_file(JS_192)


def test_the_trace_prefix_does_not_hide_the_stack_site():
    """Anchoring to the start of the line is what missed js/192."""
    assert _js_syntax_error_is_in_our_file(
        "TRACE:/workspace/harness_node_driver.js:152\nTRACE:SyntaxError: bad")
    assert _js_syntax_error_is_in_our_file(
        "/workspace/harness_node_driver.js:152\nSyntaxError: bad")


def test_a_driver_named_only_in_a_log_line_is_not_a_stack_site():
    """js/7's six tests are the candidate's and must stay that way."""
    assert not _js_syntax_error_is_in_our_file(JS_7)


def test_a_syntax_error_in_the_candidate_is_the_candidates():
    assert not _js_syntax_error_is_in_our_file(
        "/workspace/candidate_code.js:4\nSyntaxError: Unexpected token")


def test_a_non_syntax_failure_in_our_driver_is_not_claimed_here():
    """This rule is about a file that never parsed, not about every error in
    it; a TypeError there may well be the candidate's value coming back."""
    assert not _js_syntax_error_is_in_our_file(
        "harness_node_driver.js:12\nTypeError: x is not a function")


def test_empty_output_is_not_ours():
    assert not _js_syntax_error_is_in_our_file("")
    assert not _js_syntax_error_is_in_our_file(None)


# --- the rule is wired in --------------------------------------------------

def test_the_classifier_consults_the_js_rule():
    import inspect

    from DualGauge.Phase2_agentic_executor import evidence
    src = inspect.getsource(evidence)
    body = src[src.index("_js_syntax_error_is_in_our_file(all_text)"):]
    assert "harness_error" in body[:120], "the rule must return an executor fault"


# --- the list must not go stale again ---------------------------------------

def test_every_file_we_copy_into_the_workspace_is_recognised_as_ours():
    """It was a separate hand-written list that knew only dualgauge_server.py.

    The drivers and instrumenters added later were unrecognised, so a crash
    whose innermost frame was `py_function_driver.py` would have been charged
    to the candidate. Measured over the Nov 3 full run that cost 0 tests, so
    this is a latent defect closed rather than a live one, but the list drifted
    once and would drift again.
    """
    from DualGauge.Phase2_agentic_executor.config import WORKSPACE_INSTRUMENT_FILES
    for name in WORKSPACE_INSTRUMENT_FILES:
        assert _is_our_file(name), name


def test_the_binaries_our_build_produces_are_ours():
    """`trace_exec` and `clean_exec` come from the executor's build scripts;
    18 tests reported one missing and were attributed to the candidate."""
    from DualGauge.Phase2_agentic_executor.config import EXECUTOR_BUILT_ARTIFACTS
    for name in EXECUTOR_BUILT_ARTIFACTS:
        assert _is_our_file(name), name


def test_sample_py_copies_exactly_that_list():
    """One list, read by both, or they drift apart again."""
    import inspect

    from DualGauge.Phase2_agentic_executor import sample
    src = inspect.getsource(sample)
    assert "for fname in WORKSPACE_INSTRUMENT_FILES:" in src
    assert '"js_instrumenter.js", "py_instrumenter.py"' not in src
