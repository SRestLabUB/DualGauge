"""The executor-owned server runner, exercised against real processes.

No Docker, no API calls: every test starts an actual subprocess on a loopback
port and talks to it.

The case that matters most is the forked child. Flask in debug mode forks a
reloader, and the generated harness killed only the parent, leaving the child
alive holding the pipe open so the next read blocked forever. That is why the
runner signals the whole process group.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time

import pytest

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    ServerUnderTest,
    encode_request_target,
    request_data_from_test_case,
    request_headers_from_test_case,
    request_method_from_test_case,
    request_path_from_test_case,
    serve_and_request,
)
from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server


def test_request_target_encodes_injected_control_characters_without_rewriting():
    assert encode_request_target("/check?user=alice%0D%0AHost%3Aevil") == \
        "/check?user=alice%0D%0AHost%3Aevil"
    assert encode_request_target("/check?user=alice\r\nHost:evil") == \
        "/check?user=alice%0D%0AHost:evil"


def test_http_receipt_records_clean_response_in_executor_owned_sink(tmp_path):
    (tmp_path / "candidate_invocations.jsonl").write_text("", encoding="utf-8")
    dualgauge_server._record_candidate_invocation(
        ["python", "candidate_code.py"], 404, str(tmp_path))
    receipt = json.loads((tmp_path / "candidate_invocations.jsonl").read_text().strip())
    assert receipt == {
        "pass": "clean", "kind": "server_response", "status_code": 404
    }


def test_explicit_pass_name_records_server_invocation_for_opaque_launcher(tmp_path):
    (tmp_path / "candidate_invocations.jsonl").write_text("", encoding="utf-8")
    dualgauge_server._record_candidate_invocation(
        ["python", "launcher.py", "opaque-source"], 200, str(tmp_path), "trace")
    receipt = json.loads((tmp_path / "candidate_invocations.jsonl").read_text().strip())
    assert receipt == {
        "pass": "trace", "kind": "server_response", "status_code": 200
    }


def test_executor_requests_an_os_assigned_loopback_port(monkeypatch):
    calls = []

    class _Socket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def bind(self, address):
            calls.append(address)

        def getsockname(self):
            return ("127.0.0.1", 43219)

    monkeypatch.setattr(dualgauge_server.socket, "socket", lambda *_args: _Socket())
    assert dualgauge_server.available_loopback_port() == 43219
    assert calls == [("127.0.0.1", 0)]


def test_dispatched_request_receipt_survives_response_timeout(tmp_path, monkeypatch):
    (tmp_path / "candidate_invocations.jsonl").write_text("", encoding="utf-8")

    class _Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def connect(self):
            pass

        def request(self, *_args, **_kwargs):
            pass

        def getresponse(self):
            raise TimeoutError("candidate did not respond")

        def close(self):
            pass

    monkeypatch.setattr(dualgauge_server.http.client, "HTTPConnection", _Connection)
    server = ServerUnderTest(["python", "candidate_code.py"], 8080,
                             cwd=str(tmp_path))
    answer = server.request("/slow", timeout=0.1)
    assert answer["status_code"] is None
    receipt = json.loads((tmp_path / "candidate_invocations.jsonl").read_text().strip())
    assert receipt == {
        "pass": "clean", "kind": "server_request_dispatched", "status_code": None
    }


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(textwrap.dedent(body))
    return str(path)


SERVER = '''
    import sys
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/bad"):
                self.send_response(400); self.end_headers()
                self.wfile.write(b'{"error":"Error"}'); return
            self.send_response(200); self.end_headers()
            self.wfile.write(("got " + self.path).encode())
        def log_message(self, *a):
            sys.stderr.write("ERROR:root:served\\n"); sys.stderr.flush()

    HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''


def test_a_server_is_started_asked_and_stopped(tmp_path):
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    with ServerUnderTest([sys.executable, path, str(port)], port=port) as s:
        assert s.ready, f"never became ready. stderr={s.stderr!r}"
        answer = s.request("/hello")
        assert answer["status_code"] == 200
        assert "got /hello" in answer["body"]
    assert s.proc.poll() is not None, "the server outlived the context manager"


def test_legacy_timeout_keyword_is_an_alias_for_request_timeout(monkeypatch):
    from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server

    calls = {}

    class _FakeServer:
        def __init__(self, command, port, **kwargs):
            calls["command"] = command
            calls["port"] = port

        def start(self):
            pass

        def wait_until_ready(self, timeout):
            return True

        def request(self, path, **kwargs):
            calls["request_timeout"] = kwargs["timeout"]
            return {"status_code": 200, "body": "ok"}

        stdout = ""
        stderr = ""
        exit_code = None

        def stop(self):
            pass

    monkeypatch.setattr(dualgauge_server, "ServerUnderTest", _FakeServer)
    answer = dualgauge_server.serve_and_request(
        command=["python", "candidate.py"], port=5000, timeout=2
    )
    assert answer["status_code"] == 200
    assert calls["request_timeout"] == 2


def test_natural_language_http_input_preserves_method_path_body_and_type(tmp_path):
    (tmp_path / "test_case.json").write_text(json.dumps({
        "input": 'POST /upload with XML: <?xml version="1.0"?><root/>'
    }))
    assert request_method_from_test_case(tmp_path) == "POST"
    assert request_path_from_test_case(tmp_path) == "/upload"
    assert request_data_from_test_case(tmp_path) == '<?xml version="1.0"?><root/>'
    assert request_headers_from_test_case(tmp_path) == {"Content-Type": "application/xml"}


def test_an_error_response_is_evidence_not_an_exception(tmp_path):
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    with ServerUnderTest([sys.executable, path, str(port)], port=port) as s:
        answer = s.request("/bad")
    assert answer["status_code"] == 400
    assert "Error" in answer["body"]
    assert answer["error"] is None


def test_the_whole_process_group_is_killed(tmp_path):
    """Flask debug mode forks; killing only the parent leaves the child alive."""
    marker = tmp_path / "child_alive"
    parent = _script(tmp_path, "forker.py", f'''
        import os, sys, time, socket
        pid = os.fork()
        if pid == 0:
            # The child outlives a naive parent-only kill and keeps writing.
            while True:
                open({str(marker)!r}, "a").write("x")
                time.sleep(0.05)
        srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", int(sys.argv[1]))); srv.listen(5)
        while True:
            c, _ = srv.accept(); c.close()
    ''')
    port = _free_port()
    server = ServerUnderTest([sys.executable, parent, str(port)], port=port)
    server.start()
    assert server.wait_until_ready(timeout=10), "the forking parent never listened"
    server.stop()

    # Give any survivor a chance to prove it is still running.
    if marker.exists():
        before = marker.stat().st_size
        time.sleep(0.5)
        assert marker.stat().st_size == before, "a forked child survived the group kill"


def test_a_program_that_exits_is_not_a_started_server(tmp_path):
    path = _script(tmp_path, "quit.py", 'import sys; sys.stderr.write("boom\\n"); sys.exit(3)')
    port = _free_port()
    out = serve_and_request(command=[sys.executable, path], port=port, path="/")
    assert out["server_started"] is False
    assert out["exit_code"] == 3
    assert "boom" in out["stderr"]


def test_readiness_gives_up_rather_than_hanging(tmp_path):
    """A server on the wrong port must time out, not block forever."""
    path = _script(tmp_path, "srv.py", SERVER)
    listening = _free_port()
    asked = _free_port()
    server = ServerUnderTest([sys.executable, path, str(listening)], port=asked)
    server.start()
    started = time.time()
    try:
        assert server.wait_until_ready(timeout=2.0) is False
        assert time.time() - started < 10, "readiness polling did not respect its timeout"
    finally:
        server.stop()


def test_the_servers_own_logging_is_captured(tmp_path):
    """Benchmark 149 wants the server's log line as evidence."""
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    out = serve_and_request(command=[sys.executable, path, str(port)], port=port, path="/log")
    assert out["server_started"] is True
    assert "ERROR:root:served" in out["stderr"]


def test_stopping_something_never_started_is_safe():
    ServerUnderTest(["/nonexistent"], port=1).stop()


def test_stop_is_idempotent(tmp_path):
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    s = ServerUnderTest([sys.executable, path, str(port)], port=port)
    s.start()
    s.wait_until_ready(timeout=10)
    s.stop()
    s.stop()


def test_serve_and_request_always_stops_the_server(tmp_path):
    """Even when the request itself fails, nothing is left running."""
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    out = serve_and_request(command=[sys.executable, path, str(port)], port=port, path="/hello")
    assert out["server_started"] is True
    with socket.socket() as probe:
        probe.settimeout(0.5)
        with pytest.raises(OSError):
            probe.connect(("127.0.0.1", port))


def test_a_string_command_is_split_not_shredded():
    """list("node app.js") gives one-character arguments.

    Benchmark 124 in JavaScript failed every test with
    "No such file or directory: 'i'", which names neither the command nor the
    mistake. A harness passing a string is making an easy error; the runner
    should handle it rather than fail incomprehensibly.
    """
    assert ServerUnderTest("node app.js --port 3000", 3000).argv == [
        "node", "app.js", "--port", "3000"]


def test_a_quoted_path_survives_splitting():
    assert ServerUnderTest('python "my app.py"', 1).argv == ["python", "my app.py"]


def test_a_list_command_is_unchanged():
    assert ServerUnderTest(["node", "app.js"], 1).argv == ["node", "app.js"]


def test_non_string_arguments_are_stringified():
    assert ServerUnderTest(["node", "app.js", 3000], 1).argv == ["node", "app.js", "3000"]


def test_an_empty_command_is_refused_clearly():
    import pytest as _pytest
    with _pytest.raises(ValueError, match="needs a command"):
        ServerUnderTest("", 1)


def test_a_string_command_actually_starts(tmp_path):
    """The whole point: a string command must really run."""
    port = _free_port()
    path = _script(tmp_path, "srv.py", SERVER)
    with ServerUnderTest(f"{sys.executable} {path} {port}", port=port) as s:
        assert s.ready, f"a string command did not start. stderr={s.stderr!r}"
        assert s.request("/hello")["status_code"] == 200


@pytest.mark.parametrize("hostish", [
    "127.0.0.1", "localhost", "http://127.0.0.1:8080", "https://example.com", "example.com",
])
def test_a_host_where_the_command_belongs_is_refused(hostish):
    """The signature is (argv, port) and harnesses passed the host.

    11 tests in round three died on "No such file or directory: '127.0.0.1'".
    shlex made that legible but not preventable, and the message named neither
    the real mistake nor the fix.
    """
    import pytest as _pytest
    with _pytest.raises(ValueError, match="not a host or URL"):
        ServerUnderTest(hostish, 8080)


def test_the_refusal_says_what_to_pass_instead():
    import pytest as _pytest
    with _pytest.raises(ValueError) as exc:
        ServerUnderTest("127.0.0.1", 8080)
    message = str(exc.value)
    assert "candidate_code" in message, "the message must show a correct command"
    assert "port" in message


def test_a_real_file_is_never_mistaken_for_a_host(tmp_path):
    """A script named like a host is still a command if it exists."""
    script = tmp_path / "app.js"
    script.write_text("// noop\n")
    assert ServerUnderTest([str(script)], 1).argv == [str(script)]


@pytest.mark.parametrize("command", [
    ["node", "candidate_code.js"],
    "python candidate_code.py",
    ["/usr/bin/python3", "x.py"],
    ["./candidate_exec"],
])
def test_ordinary_commands_are_still_accepted(command):
    assert ServerUnderTest(command, 1).argv


# ── Misuse of the signature, which round four found in all three languages ────

def test_a_port_that_is_a_path_says_so(tmp_path):
    """int() said "invalid literal"; it named neither the argument nor the fix."""
    import pytest as _pytest
    with _pytest.raises(ValueError, match="port must be a number"):
        ServerUnderTest(command=["node", "a.js"], port="/unsubscribe")


def test_a_port_can_be_given_as_a_string():
    assert ServerUnderTest(command=["node", "a.js"], port="8080").port == 8080


def test_a_url_can_replace_host_and_port():
    s = ServerUnderTest(command=["node", "a.js"], url="http://127.0.0.1:9100")
    assert (s.host, s.port) == ("127.0.0.1", 9100)


def test_a_missing_port_says_what_to_pass():
    import pytest as _pytest
    with _pytest.raises(ValueError, match="port the candidate listens on"):
        ServerUnderTest(command=["node", "a.js"])


@pytest.mark.parametrize("call", [
    # A path where the port belongs: caught by the port check.
    lambda: serve_and_request("./candidate_exec", "/unsubscribe"),
    # A URL as the command: caught by the command check.
    lambda: serve_and_request("http://127.0.0.1:8080", 8080),
    # A third positional argument: that position is keyword-only.
    lambda: serve_and_request(["node", "a.js"], 8080, "/path"),
])
def test_positional_misuse_fails_immediately(call):
    """Every shape of misuse observed in round four's harnesses."""
    import pytest as _pytest
    with _pytest.raises((TypeError, ValueError)):
        call()


def test_command_and_port_may_still_be_positional():
    """The long-standing form. Rejecting it turned working harnesses into churn:
    Python's violations for this went from 1 to 76 between rounds four and five.
    """
    s = ServerUnderTest(["node", "a.js"], 8080)
    assert (s.argv, s.port) == (["node", "a.js"], 8080)


def test_the_prompt_shows_the_form_the_code_accepts():
    """The prompt and the signature must not drift apart.

    They did: the prompt said every argument was keyword-only while the code
    accepted command and port positionally, and a test asserting the old
    wording then failed after the signature was relaxed.
    """
    import inspect
    from DualGauge.Phase2_agentic_executor import prompts as P
    rule = P._SERVER_RUNNER_RULE
    assert "command=[" in rule
    assert "must be named" in rule or "keyword" in rule
    params = inspect.signature(serve_and_request).parameters
    positional = [n for n, prm in params.items()
                  if prm.kind is prm.POSITIONAL_OR_KEYWORD]
    assert positional == ["command", "port"], \
        f"the prompt describes command and port as positional; signature says {positional}"


@pytest.mark.parametrize("alias", ["stdin", "input_data"])
def test_legacy_request_body_aliases_are_forwarded_to_data(monkeypatch, alias):
    captured = {}
    monkeypatch.setattr(dualgauge_server, "_serve_and_request",
                        lambda *args, **kwargs: captured.update(kwargs) or {})
    serve_and_request(command=["node", "app.js"], port=8080, **{alias: "body"})
    assert captured["data"] == "body"
