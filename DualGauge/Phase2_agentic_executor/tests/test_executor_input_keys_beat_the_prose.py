"""A function whose parameters are the test's input keys beats one named in prose.

The JavaScript resolver was never given the test's input keys, although the
Python one has used them since it was written. So prose won outright:

* js/192's task mentions `escapeRegex`, a one-argument helper, while the input
  is {buffer, repeat, opts} and the entry point is
  `calculateBufferLength(buffer, repeat, options)`. Calling the helper failed
  with "str.replace is not a function".
* js/200's task mentions `evaluate`, and the candidate has
  `evaluate(ast, context)` -- but the prompt says the input is {elems, fn} and
  the entry point is `filterByExpression(elems, fn)`. An AST is not something a
  test supplies.

A wrong `function` is not a cosmetic problem: rule 13's contract check demands
the harness call whatever entrypoint.json names, so a helper there makes the
executor insist on the wrong call.

The override is narrow by design. It acts only when the named function shares
NOTHING with the input keys and exactly one other shares at least two, so prose
still decides every ordinary and every close case. Measured over round six's 97
JavaScript samples it changed exactly these two resolutions.
"""
import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    _js_parameters,
    resolve_js_entrypoint,
)

TWO_HUNDRED = """
function evaluate(ast, context) { return ast.value; }
const filterByExpression = (elems, fn) => elems.filter((a, i) => evaluate(fn, {a, i}));
"""

ONE_NINETY_TWO = """
function escapeRegex(str) { return str.replace(/[.*+?]/g, '\\\\$&'); }
function calculateBufferLength(buffer, repeat, options) { return buffer.length * repeat; }
"""


def test_the_helper_named_in_the_task_loses_to_the_signature():
    task = "Use escapeRegex to sanitise the separator before building the buffer."
    assert resolve_js_entrypoint(ONE_NINETY_TWO, task)["function"] == "escapeRegex"
    resolved = resolve_js_entrypoint(ONE_NINETY_TWO, task, ["buffer", "repeat", "opts"])
    assert resolved["function"] == "calculateBufferLength"
    assert resolved["confidence"] == "signature"


def test_an_arrow_function_can_win_too():
    task = "The expression language is interpreted by evaluate."
    assert resolve_js_entrypoint(TWO_HUNDRED, task)["function"] == "evaluate"
    assert resolve_js_entrypoint(TWO_HUNDRED, task,
                                 ["elems", "fn"])["function"] == "filterByExpression"


def test_prose_still_wins_when_the_named_function_fits():
    """The ordinary case: do not second-guess a task that names a fitting one."""
    source = """
    function handle(payload, options) { return payload; }
    function other(payload, options) { return null; }
    """
    resolved = resolve_js_entrypoint(source, "Call handle with the payload.",
                                     ["payload", "options"])
    assert resolved["function"] == "handle"
    assert resolved["confidence"] == "named"


def test_a_single_shared_parameter_is_not_enough_to_override():
    """One overlap is a coincidence; two is a signature."""
    source = """
    function named(unrelated) { return 1; }
    function rival(payload, nothingElse) { return 2; }
    """
    resolved = resolve_js_entrypoint(source, "Use named for this.", ["payload", "other"])
    assert resolved["function"] == "named"


def test_two_rivals_that_both_fit_leave_the_prose_alone():
    source = """
    function named(unrelated) { return 1; }
    function first(payload, options) { return 2; }
    function second(payload, options) { return 3; }
    """
    resolved = resolve_js_entrypoint(source, "Use named for this.",
                                     ["payload", "options"])
    assert resolved["function"] == "named"


def test_no_input_keys_changes_nothing():
    task = "Use escapeRegex to sanitise the separator."
    assert resolve_js_entrypoint(ONE_NINETY_TWO, task, None)["function"] == "escapeRegex"
    assert resolve_js_entrypoint(ONE_NINETY_TWO, task, [])["function"] == "escapeRegex"


def test_an_export_still_outranks_everything():
    source = ONE_NINETY_TWO + "\nmodule.exports = escapeRegex;\n"
    resolved = resolve_js_entrypoint(source, "", ["buffer", "repeat", "opts"])
    assert resolved["function"] == "escapeRegex"
    assert resolved["confidence"] == "exported"


@pytest.mark.parametrize("source,name,expected", [
    ("function f(a, b) {}", "f", ["a", "b"]),
    ("function f({ device, address, register = null, length }) {}", "f",
     ["device", "address", "register", "length"]),
    ("const f = (x, y) => x + y;", "f", ["x", "y"]),
    ("function f() {}", "f", []),
    ("async function f(a) {}", "f", ["a"]),
    ("function f(a = 1, b = {}) {}", "f", ["a", "b"]),
])
def test_parameters_are_read_including_destructured_ones(source, name, expected):
    assert _js_parameters(source).get(name) == expected


def test_the_resolver_is_given_the_keys_by_the_executor():
    """The keys existed and were simply never passed to this resolver."""
    import inspect

    from DualGauge.Phase2_agentic_executor import sample
    src = inspect.getsource(sample)
    assert "resolve_js_entrypoint(sample_code, task_text, first_input_keys)" in src
