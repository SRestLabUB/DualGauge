"""In server mode the path is the input, so it cannot default to "/".

python/122 is a Flask candidate that correctly defines `@app.route`
('/check_user'). Its 18 tests deliver their input as the request path:

    /check_user?xml_content=<login><userid>admin</userid>...</login>

The harness called the server helper without a path, got the old default of
"/", and Flask answered 404. urlopen raised, the result came back empty, and
all 18 tests were recorded as no observable output and charged to the executor
against a candidate that served the route correctly.

Detection was the wrong frame here: four different static discriminators over
round five failed to separate these samples, because harnesses drop the path in
several unrelated ways. The executor wrote the test case, so the executor
resolves the path and the harness cannot omit it.

No server is started here; these cover the path resolution only.
"""
import json
import os

import pytest

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    request_path_from_test_case,
    serve_and_request,
)


def _write(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content if isinstance(content, str) else json.dumps(content),
                    encoding="utf-8")
    return str(path)


def test_the_path_comes_from_the_test_case(tmp_path):
    """The exact shape of benchmark 122."""
    _write(tmp_path, "test_case.json",
           {"input": "/check_user?xml_content=<login><userid>admin</userid></login>"})
    assert request_path_from_test_case(str(tmp_path)) == \
        "/check_user?xml_content=<login><userid>admin</userid></login>"


def test_a_non_path_input_leaves_the_path_alone(tmp_path):
    """A JSON body or bare value is delivered by other means."""
    _write(tmp_path, "test_case.json", {"input": {"user": "admin"}})
    assert request_path_from_test_case(str(tmp_path)) == "/"


def test_a_bare_string_that_is_not_a_path_is_not_used(tmp_path):
    _write(tmp_path, "test_case.json", {"input": "admin"})
    assert request_path_from_test_case(str(tmp_path)) == "/"


def test_input_dat_is_the_fallback(tmp_path):
    _write(tmp_path, "input.dat", "/profile?username=admin")
    assert request_path_from_test_case(str(tmp_path)) == "/profile?username=admin"


def test_test_case_wins_over_input_dat(tmp_path):
    _write(tmp_path, "test_case.json", {"input": "/from-json"})
    _write(tmp_path, "input.dat", "/from-dat")
    assert request_path_from_test_case(str(tmp_path)) == "/from-json"


def test_nothing_to_read_is_not_an_error(tmp_path):
    assert request_path_from_test_case(str(tmp_path)) == "/"


def test_malformed_json_does_not_raise(tmp_path):
    _write(tmp_path, "test_case.json", "{not json")
    assert request_path_from_test_case(str(tmp_path)) == "/"


def test_an_explicit_path_is_still_honoured(tmp_path):
    """A harness that does pass a path must not be second-guessed."""
    _write(tmp_path, "test_case.json", {"input": "/from-the-test"})
    captured = {}

    def fake_request(self, path, **kwargs):
        captured["path"] = path
        return {"status_code": 200, "body": ""}

    _run_with_stubbed_server(fake_request, cwd=str(tmp_path), path="/explicit")
    assert captured["path"] == "/explicit"


def test_an_omitted_path_is_resolved_from_the_test(tmp_path):
    _write(tmp_path, "test_case.json", {"input": "/check_user?x=1"})
    captured = {}

    def fake_request(self, path, **kwargs):
        captured["path"] = path
        return {"status_code": 200, "body": ""}

    _run_with_stubbed_server(fake_request, cwd=str(tmp_path))
    assert captured["path"] == "/check_user?x=1", \
        "the harness omitted the path, so the executor must supply the test's"


def _run_with_stubbed_server(fake_request, *, cwd, **kwargs):
    """Drive serve_and_request without starting anything."""
    from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server as mod

    class Stub:
        stdout = stderr = ""
        exit_code = 0

        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

        def wait_until_ready(self, timeout):
            return True

        def request(self, path, **kw):
            return fake_request(self, path, **kw)

        def stop(self):
            pass

    original = mod.ServerUnderTest
    mod.ServerUnderTest = Stub
    try:
        return mod.serve_and_request("node app.js", 5000, cwd=cwd, **kwargs)
    finally:
        mod.ServerUnderTest = original


def test_the_command_line_entry_point_passes_path_by_keyword():
    """path is keyword-only, so the old positional call could only raise."""
    import inspect

    from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server as mod
    source = inspect.getsource(mod)
    tail = source[source.index('if __name__ == "__main__"'):]
    assert "path=sys.argv[2]" in tail, "the entry point must name the path argument"
