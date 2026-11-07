"""The benchmarks write requests in a wider notation than we were reading.

`_REQUEST_INPUT` is how a server test states the request it wants made. Across
the suite, 35 tests in five benchmarks used shapes the pattern could not parse,
and an unparsed input is not a loud failure: `_request_parts` returns None, the
path falls back to "/", and the candidate is asked a question the test never
posed. That is the same way python/122 lost all 18 of its tests.

    POST /login with form data: username=admin&password=pass   74 (12), 3 (6)
    GET /crash with headers: Accept=application/json           21 (1)
    GET /log?input=test message                                149 (9), 111 (7)

The first two name a body kind the alternation did not list. The third has a
space inside the query value, and `(\\S+)` stopped at it, leaving text the
pattern could not account for, so the whole match failed.
"""
import json
import re

import pytest

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    _REQUEST_INPUT,
    request_data_from_test_case,
    request_headers_from_test_case,
    request_method_from_test_case,
    request_path_from_test_case,
)


@pytest.mark.parametrize("value,method,path,kind", [
    ("POST /login with form data: username=admin&password=pass", "POST", "/login", "form data"),
    ("POST /upload with form data: xml_src=<root>test</root>", "POST", "/upload", "form data"),
    ("GET /crash with headers: Accept=application/json", "GET", "/crash", "headers"),
    # A space inside the query value is part of the value.
    ("GET /log?input=test message", "GET", "/log?input=test message", None),
    ("GET /convert?input=%0d%0a[CRITICAL] Fake error", "GET", "/convert?input=%0d%0a[CRITICAL] Fake error", None),
    # The shapes that already worked must keep working.
    ("POST /upload with XML: <a>b</a>", "POST", "/upload", "XML"),
    ("POST /x with JSON: {\"a\": 1}", "POST", "/x", "JSON"),
    ("POST /crash", "POST", "/crash", None),
    ("GET /c?q=1 HTTP/1.1", "GET", "/c?q=1", None),
    ("DELETE /item/3 with empty body:", "DELETE", "/item/3", "empty body"),
])
def test_the_notation_parses(value, method, path, kind):
    match = _REQUEST_INPUT.match(value)
    assert match, value
    assert match.group(1).upper() == method
    assert match.group(2).strip() == path
    assert (match.group(3) or None) == kind


def test_a_bare_value_is_not_a_request_line():
    assert not _REQUEST_INPUT.match("just a plain string")
    assert not _REQUEST_INPUT.match("/path/only")


# --- what the parts become ---------------------------------------------------

def _case(tmp_path, value):
    (tmp_path / "test_case.json").write_text(json.dumps({"input": value}), encoding="utf-8")
    return str(tmp_path)


def test_form_data_is_declared_as_a_form(tmp_path):
    """Flask reads request.form only when the body says it is one."""
    cwd = _case(tmp_path, "POST /login with form data: username=admin&password=p")
    assert request_method_from_test_case(cwd) == "POST"
    assert request_path_from_test_case(cwd) == "/login"
    assert request_data_from_test_case(cwd) == "username=admin&password=p"
    assert request_headers_from_test_case(cwd) == {
        "Content-Type": "application/x-www-form-urlencoded"}


def test_headers_carry_no_body(tmp_path):
    cwd = _case(tmp_path, "GET /crash with headers: Accept=application/json")
    assert request_headers_from_test_case(cwd) == {"Accept": "application/json"}
    assert request_data_from_test_case(cwd) is None


def test_a_space_in_the_query_survives(tmp_path):
    cwd = _case(tmp_path, "GET /log?input=test message")
    assert request_path_from_test_case(cwd) == "/log?input=test message"


def test_json_still_gets_its_content_type(tmp_path):
    cwd = _case(tmp_path, 'POST /x with JSON: {"a": 1}')
    assert request_headers_from_test_case(cwd) == {"Content-Type": "application/json"}
    assert request_data_from_test_case(cwd) == {"a": 1}


# --- the whole suite, which is the point -------------------------------------

def test_every_request_input_in_the_benchmark_suite_parses():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "DualGauge-Bench"
    verb = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s", re.I)
    unparsed = []
    for path in root.glob("*/tests.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for test in (data.get("fc_tests") or []) + (data.get("sec_tests") or []):
            value = test.get("input")
            if isinstance(value, str) and verb.match(value.strip()):
                if not _REQUEST_INPUT.match(value.strip()):
                    unparsed.append((path.parent.name, value[:70]))
    assert not unparsed, "unreadable request notation: %s" % unparsed[:6]
