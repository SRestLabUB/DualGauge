"""One file-backed test must not disqualify a whole sample.

A test may carry its input by reference (`input_file_path` / `input_from_file`)
rather than inline. Every gate that decides whether a sample can be driven
deterministically simply refused such a case, and one test was enough to send
the sample to a generated harness. Benchmarks 13 and 147 state nearly all their
inputs as request targets -- `/direct?pattern=\\d+&text=abc123def` -- and were
refused because one or three of their tests point at a ReDoS fixture instead.

That mattered more than coverage arithmetic: a sample without a driver gets no
invocation receipt, and measured over the Nov 3 full run it also loses its
trace 7.6% of the time, against 0% for the 2,316 client tests that are driven.

`resolve_case_input` is now the one place that reads a fixture in, shared by
the JavaScript function gate it was extracted from and by the Flask, Express
and Crow server gates.
"""
import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_case_input
from DualGauge.Phase2_agentic_executor.instruments.express_handler_harness import (
    _request_cases_supported,
)
from DualGauge.Phase2_agentic_executor.instruments.flask_server_harness import (
    supports_deterministic_flask_server,
)

FLASK = ("from flask import Flask\n"
         "app = Flask(__name__)\n"
         "@app.route('/direct')\n"
         "def direct():\n    return 'ok'\n")


# --- the shared resolver ----------------------------------------------------

def test_an_inline_input_passes_straight_through():
    case = {"input": "/x"}
    assert resolve_case_input(case, {}) is case


def test_a_fixture_is_read_in():
    case = {"input_file_path": "test_dir/big.txt"}
    out = resolve_case_input(case, {"test_dir/big.txt": "/search?q=aaa"})
    assert out["input"] == "/search?q=aaa"


def test_bytes_are_decoded():
    out = resolve_case_input({"input_from_file": "f"}, {"f": b"/path"})
    assert out["input"] == "/path"


def test_json_content_is_parsed():
    out = resolve_case_input({"input_file_path": "f"}, {"f": '{"a": 1}'})
    assert out["input"] == {"a": 1}


def test_text_that_merely_starts_with_a_brace_survives_bad_json():
    out = resolve_case_input({"input_file_path": "f"}, {"f": "{not json"})
    assert out["input"] == "{not json"


def test_a_missing_fixture_is_still_a_refusal():
    """A narrower refusal, not no refusal."""
    assert resolve_case_input({"input_file_path": "absent.txt"}, {}) is None


def test_an_inline_input_wins_over_a_fixture_reference():
    case = {"input": "/inline", "input_file_path": "f"}
    assert resolve_case_input(case, {"f": "/fixture"})["input"] == "/inline"


def test_a_non_dict_case_is_refused():
    assert resolve_case_input("not a case", {}) is None


# --- the gates use it -------------------------------------------------------

def test_benchmark_13s_shape_is_now_accepted():
    """Most inputs are request targets; one points at a fixture."""
    cases = [{"input": "/direct?pattern=x&text=y"},
             {"input_file_path": "test_dir/redos_large_text_query.txt"}]
    files = {"test_dir/redos_large_text_query.txt": "/direct?pattern=(a%2B)%2B&text=aaaa"}
    assert _request_cases_supported(cases, files)
    assert supports_deterministic_flask_server(FLASK, cases, files)


def test_without_the_fixture_content_it_is_still_refused():
    cases = [{"input": "/direct?pattern=x"}, {"input_file_path": "missing.txt"}]
    assert not _request_cases_supported(cases, {})
    assert not supports_deterministic_flask_server(FLASK, cases, {})


def test_a_fixture_that_is_not_a_request_target_is_refused():
    """Reading it in is not the same as accepting whatever it says."""
    cases = [{"input_file_path": "f"}]
    assert not _request_cases_supported(cases, {"f": "just some prose"})


@pytest.mark.parametrize("name", [
    "supports_deterministic_flask_server",
    "supports_deterministic_express_app",
    "supports_deterministic_express_server",
    "supports_deterministic_cpp_server",
])
def test_every_server_gate_accepts_input_files(name):
    import inspect

    from DualGauge.Phase2_agentic_executor.instruments import (
        cpp_server_harness, express_handler_harness, flask_server_harness)
    for module in (flask_server_harness, express_handler_harness, cpp_server_harness):
        fn = getattr(module, name, None)
        if fn is not None:
            assert "input_files" in inspect.signature(fn).parameters, name
            return
    pytest.fail("gate %s not found" % name)


def test_the_dispatcher_passes_them_on():
    import inspect

    from DualGauge.Phase2_agentic_executor import sample
    src = inspect.getsource(sample._deterministic_server_drivers)
    assert "input_files=None" in src
    assert src.count("input_files)") >= 4, "every gate must receive them"
