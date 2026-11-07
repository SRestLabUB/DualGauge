"""A harness that passes the same argument twice must not lose its tests.

js/72 lost all twelve of its tests in round six to one generated line:

    if 'port' in params:
        kwargs['port'] = port
        result = serve_and_request(str(script_to_run), port, **kwargs)

The harness introspected dualgauge_server, saw that `port` is a parameter, and
then supplied it positionally and by keyword. Python raises "got multiple
values for argument 'port'" before the function body runs, so every test
recorded RUNTIME_ERROR and was attributed to the executor.

Measured over all of round six's RUNTIME_ERROR traces, this was the only such
class and it cost exactly those twelve tests -- one sample, fully explained.
The two values were the same variable, so there was no ambiguity about intent.

The signature must stay introspectable, because the harness branches on
`'port' in params`: a bare *args wrapper would make that test false and send
the harness down its other path.
"""
import inspect

import pytest

from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server
from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    _without_redundant_keywords,
    serve_and_request,
)


# --- the signature a harness introspects -----------------------------------

def test_the_named_parameters_are_still_visible():
    """The harness's own branch depends on this; wrapping must not hide them."""
    params = inspect.signature(serve_and_request).parameters
    assert "port" in params
    assert "command" in params


def test_the_keyword_only_parameters_survive_the_wrapper():
    params = inspect.signature(serve_and_request).parameters
    assert params["path"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["url"].kind is inspect.Parameter.KEYWORD_ONLY


def test_command_and_port_are_still_the_positional_pair():
    params = list(inspect.signature(serve_and_request).parameters)
    assert params[:2] == ["command", "port"]


# --- the reconciliation ----------------------------------------------------

def test_js_72s_exact_call_shape_no_longer_raises():
    args, kwargs = _without_redundant_keywords(("script.js", 8080),
                                               {"port": 8080, "path": "/"})
    assert args == ("script.js", 8080)
    assert kwargs == {"path": "/"}


def test_a_keyword_fills_a_positional_hole():
    args, kwargs = _without_redundant_keywords(("script.js", None), {"port": 9090})
    assert args == ("script.js", 9090)
    assert "port" not in kwargs


def test_the_named_value_wins_a_genuine_disagreement():
    """A harness disagreeing with itself has no intent to honour, but the
    deliberately named argument is the better guess than the slot."""
    args, _ = _without_redundant_keywords(("script.js", 8080), {"port": 9090})
    assert args == ("script.js", 9090)


def test_a_none_keyword_does_not_erase_a_real_positional():
    args, kwargs = _without_redundant_keywords(("script.js", 8080), {"port": None})
    assert args == ("script.js", 8080)
    assert "port" not in kwargs


def test_command_reconciles_the_same_way():
    args, kwargs = _without_redundant_keywords(("script.js",), {"command": "script.js"})
    assert args == ("script.js",)
    assert kwargs == {}


@pytest.mark.parametrize("args,kwargs", [
    ((), {"command": "a", "port": 1}),          # all keyword
    (("a",), {"port": 1}),                       # the documented form
    (("a", 1), {}),                              # both positional
    (("a", 1), {"path": "/x"}),                  # positional plus keyword-only
])
def test_calls_that_already_worked_are_untouched(args, kwargs):
    assert _without_redundant_keywords(args, kwargs) == (args, kwargs)


def test_an_unknown_keyword_is_left_for_python_to_reject():
    """Reconciling must not become a general argument swallower."""
    args, kwargs = _without_redundant_keywords(("a", 1), {"nonsense": True})
    assert kwargs == {"nonsense": True}


# --- the call actually binds ------------------------------------------------

def test_the_wrapper_passes_the_reconciled_call_through(monkeypatch):
    seen = {}

    def fake(*args, **kwargs):
        seen["args"], seen["kwargs"] = args, kwargs
        return {"server_started": True}

    monkeypatch.setattr(dualgauge_server, "_serve_and_request", fake)
    answer = dualgauge_server.serve_and_request("script.js", 8080, port=8080, path="/")
    assert answer == {"server_started": True}
    assert seen["args"] == ("script.js", 8080)
    assert seen["kwargs"] == {"path": "/"}


def test_the_duplicate_no_longer_raises_a_type_error(monkeypatch):
    """The failure itself: binding, not behaviour."""
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *a, **k: {"server_started": True})
    try:
        dualgauge_server.serve_and_request("script.js", 8080, port=8080)
    except TypeError as exc:  # pragma: no cover - the regression
        pytest.fail(f"round six's js/72 failure is back: {exc}")


# --- python/72: the port in the command slot --------------------------------
#
# Measured over every serve_and_request call in round six's harnesses there are
# roughly thirty distinct call shapes and only twenty-one calls use the keyword
# form, so position is not something a harness reliably gets right. Two shapes
# cost every test in their sample: the duplicate above, and this one.
#
#     result = serve_and_request(port, payload)
#
# command became the integer 8080 and ServerUnderTest did [str(a) for a in
# argv] -- "TypeError: 'int' object is not iterable" -- for eleven tests.

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (  # noqa: E402
    _in_the_documented_order,
    _is_a_plausible_port,
)


@pytest.mark.parametrize("value,expected", [
    (8080, True),
    (1, True),
    (65535, True),
    (0, False),
    (70000, False),
    (-1, False),
    ("8080", False),      # a numeric string is as likely an argument as a port
    (True, False),        # bool is an int subclass; it is not a port
    (None, False),
    (8080.0, False),
])
def test_only_a_bare_integer_in_range_is_a_port(value, expected):
    assert _is_a_plausible_port(value) is expected


def test_python_72s_call_becomes_a_port_and_a_body():
    args, kwargs = _in_the_documented_order((8080, "payload=1"), {})
    assert args == ()
    assert kwargs == {"port": 8080, "data": "payload=1"}


def test_legacy_five_argument_server_request_is_normalized():
    args, kwargs = _in_the_documented_order(
        (["./server"], 8080, "/upload", "POST", "<root/>"), {})
    assert args == (["./server"], 8080)
    assert kwargs == {"path": "/upload", "method": "POST", "data": "<root/>"}


def test_a_lone_port_is_understood():
    args, kwargs = _in_the_documented_order((8080,), {})
    assert args == ()
    assert kwargs == {"port": 8080}


def test_the_command_is_not_needed_from_the_harness():
    """Why dropping the command slot costs nothing: the command is the
    executor's own fact in entrypoint.json, not the harness's to supply."""
    _, kwargs = _in_the_documented_order((8080, {"a": 1}), {})
    assert "command" not in kwargs


@pytest.mark.parametrize("args,kwargs", [
    (("script.js", 8080), {}),                     # the documented order
    (("script.js", 8080), {"path": "/x"}),
    ((["python", "c.py"], 8080), {}),              # argv list first
    ((), {"command": "s.js", "port": 80}),         # all keyword
    (("script.js",), {}),                          # command only
])
def test_a_correctly_ordered_call_is_left_alone(args, kwargs):
    assert _in_the_documented_order(args, kwargs) == (args, kwargs)


def test_an_explicit_port_keyword_wins_over_the_reorder():
    """The harness that names the port knows what it means; believe it."""
    args, kwargs = _in_the_documented_order((8080,), {"port": 9090})
    assert args == (8080,)
    assert kwargs == {"port": 9090}


def test_an_explicit_url_stops_the_reorder_too():
    args, kwargs = _in_the_documented_order((8080,), {"url": "http://h:1/"})
    assert args == (8080,)


def test_a_body_already_named_is_not_overwritten():
    args, kwargs = _in_the_documented_order((8080, "ignored"), {"data": "kept"})
    assert kwargs["data"] == "kept"
    assert kwargs["port"] == 8080


def test_params_already_named_also_protects_the_body_slot():
    _, kwargs = _in_the_documented_order((8080, "ignored"), {"params": {"a": 1}})
    assert kwargs.get("data") is None


def test_arguments_we_cannot_place_are_left_to_fail(monkeypatch):
    """Silently dropping a third argument would hide a real harness bug."""
    args, kwargs = _in_the_documented_order((8080, "body", "extra"), {})
    assert args == ("extra",), "the leftover must still reach the signature"


def test_both_repairs_compose(monkeypatch):
    seen = {}
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *a, **k: seen.update(args=a, kwargs=k) or {})
    # A harness that both reorders and duplicates.
    dualgauge_server.serve_and_request(8080, "body", port=8080)
    assert seen["kwargs"]["port"] == 8080
    assert seen["kwargs"]["data"] == "body"


# --- a keyword the runner does not offer ------------------------------------
#
# The third shape, found in the Nov 4 cohort run. A harness guessing at this
# API passes arguments that were never on offer -- `input_delivery`, `host`
# and `cookies` were the three seen -- and Python raises during binding,
# before any of our code or the candidate's runs. 11 tests in the cohort and
# 22 in the Nov 3 full run, where every one was charged to the candidate.

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (  # noqa: E402
    _ACCEPTED_KEYWORDS,
    _without_unknown_keywords,
)


def test_an_unknown_keyword_is_dropped_and_named():
    kwargs, ignored = _without_unknown_keywords({"path": "/x", "input_delivery": "stdin"})
    assert kwargs == {"path": "/x"}
    assert ignored == {"input_delivery"}


def test_the_keywords_we_do_offer_survive():
    known = {"path": "/x", "method": "POST", "params": {"a": 1}, "data": "b",
             "headers": {}, "url": "http://h/", "cwd": ".", "env": {}}
    kwargs, ignored = _without_unknown_keywords(known)
    assert kwargs == known
    assert not ignored


def test_the_accepted_set_is_bound_from_the_real_function():
    """Reading the signature at call time let a test double empty the set and
    drop `path` and `method` along with the unknown names."""
    assert {"command", "port", "path", "method", "params", "data",
            "headers", "url"} <= _ACCEPTED_KEYWORDS


def test_the_drop_is_recorded_rather_than_silent(monkeypatch):
    """A harness that asked for cookies wanted cookies sent; the request we
    make is not the one it meant, and the record should show that."""
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *a, **k: {"server_started": True})
    answer = dualgauge_server.serve_and_request("s.js", 8080, host="x", cookies={"a": 1})
    assert answer["ignored_arguments"] == ["cookies", "host"]


def test_nothing_is_added_when_every_keyword_is_known(monkeypatch):
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *a, **k: {"server_started": True})
    answer = dualgauge_server.serve_and_request("s.js", 8080, path="/x")
    assert "ignored_arguments" not in answer


def test_the_call_no_longer_raises(monkeypatch):
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *a, **k: {"server_started": True})
    try:
        dualgauge_server.serve_and_request("s.js", 8080, input_delivery="stdin")
    except TypeError as exc:  # pragma: no cover - the regression
        pytest.fail("benchmark 136's failure is back: %s" % exc)
