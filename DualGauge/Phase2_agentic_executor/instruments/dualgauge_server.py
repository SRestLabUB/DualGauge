"""Run a candidate server, ask it one question, and shut it down. Executor-owned.

This file is copied into the workspace. A harness must use it in server mode
rather than improvising, and must not modify it.

It exists because improvising this is where harnesses went wrong. Benchmarks
124 and 136 are Crow servers ending in `app.port(18080).multithreaded().run()`.
The generated harness launched one as its trace pass and called
`communicate()` with no timeout. A server never exits, so it blocked until the
executor's 120 second kill, never sent a request and never reached the clean
pass, and every test was recorded as the candidate timing out.

Two details are easy to get wrong and are handled here:

* The child gets its own process group, and shutdown signals the group. Flask in
  debug mode forks a reloader child; killing only the parent leaves that child
  alive holding the pipe open, so a later read blocks forever.
* Readiness is a TCP connect, not a sleep. A fixed sleep is either too short on
  a slow build or wasted time on a fast one.

No third-party imports: urllib, not requests, so it works in any image.
"""
import functools
import http.client
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_READY_TIMEOUT = 20.0
DEFAULT_REQUEST_TIMEOUT = 10.0
DEFAULT_GRACE = 5.0


def available_loopback_port():
    """Ask the OS for an unused loopback port for executor-launched servers."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _record_candidate_invocation(command, status_code=None, cwd=None, pass_name=None):
    """Persist a receipt after a request was sent or the server answered."""
    if status_code is not None and (
            not isinstance(status_code, int) or isinstance(status_code, bool)
            or not 100 <= status_code <= 599):
        return
    argv = command if isinstance(command, (list, tuple)) else shlex.split(str(command or ""))
    source = " ".join(str(part) for part in argv)
    if pass_name in ("clean", "trace"):
        resolved_pass = pass_name
    elif "instrumented_code" in source or "trace_exec" in source:
        resolved_pass = "trace"
    elif "candidate_code" in source or re.search(r"(?:^|[/ ])a\.out(?:$|[ ])", source):
        resolved_pass = "clean"
    else:
        resolved_pass = "unknown"
    record = {"pass": resolved_pass,
              "kind": "server_response" if status_code is not None
              else "server_request_dispatched",
              "status_code": status_code}
    receipt_path = os.path.join(cwd or ".", "candidate_invocations.jsonl")
    if not os.path.isfile(receipt_path):
        return
    try:
        with open(receipt_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        # The HTTP response remains in request_output.txt and is independently
        # parsed; failure to persist this redundant receipt must not erase it.
        pass


def encode_request_target(path):
    """Percent-encode unsafe bytes while preserving path/query delimiters."""
    raw_target = str(path) if str(path).startswith("/") else "/" + str(path)
    # Split without urlsplit: urlsplit intentionally strips CR/LF and other
    # controls, but malicious request payloads must be transmitted as encoded
    # data rather than silently rewritten or rejected as a URL.
    raw_target = raw_target.split("#", 1)[0]
    raw_path, has_query, raw_query = raw_target.partition("?")
    safe_path = urllib.parse.quote(raw_path or "/", safe="/%:@!$&'()*+,;=-._~")
    safe_query = urllib.parse.quote(raw_query, safe="%&=;:+,/?@!$'()*-._~")
    return safe_path + ("?" + safe_query if has_query else "")


_HOSTISH = re.compile(r"^(https?://|\d{1,3}(\.\d{1,3}){3}$|localhost$|[\w-]+\.[\w.-]+$)")


def _as_port(value):
    """Coerce a port, and say what went wrong instead of int()'s complaint.

    Harnesses passed a path, a URL, an input file and even the test case where
    the port belongs, because the old signature took it positionally. `int()`
    then raised "invalid literal for int() with base 10", which named neither
    the argument nor the mistake, and that message turned up across all three
    languages in round four.
    """
    if value is None:
        raise ValueError("ServerUnderTest needs the port the candidate listens on, "
                         "e.g. port=8080, or url=\"http://127.0.0.1:8080\"")
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if "://" in text or "/" in text:
        parsed = urllib.parse.urlsplit(text if "://" in text else f"http://{text}")
        if parsed.port:
            return parsed.port
        raise ValueError(
            f"port must be a number, got {text!r}. That looks like a path or URL: "
            f"pass it as url=... or path=..., and give the port separately.")
    if not text.isdigit():
        raise ValueError(
            f"port must be a number, got {text!r}. Arguments are keyword-only: "
            f"serve_and_request(command=[...], port=8080, path=\"/x\").")
    return int(text)


def _reject_if_not_a_command(first):
    """Catch a host or URL passed where the command belongs.

    The signature is (argv, port), and harnesses passed the host instead: 11
    tests in round three died on "No such file or directory: '127.0.0.1'".
    shlex made that legible but not preventable, and the message still named
    neither the real mistake nor the fix.
    """
    if _HOSTISH.match(first) and not os.path.exists(first):
        raise ValueError(
            f"ServerUnderTest takes the command to run, not a host or URL: got {first!r}. "
            f"Pass the program, e.g. [\"node\", \"candidate_code.js\"] or "
            f"[sys.executable, \"candidate_code.py\"], and give the host and port "
            f"as the `port`/`host` arguments.")


def _drain(stream, sink):
    try:
        for line in iter(stream.readline, b""):
            sink.append(line.decode("utf-8", "replace"))
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


class ServerUnderTest:
    """Start a server, wait for it, talk to it, stop it. Use as a context manager.

        with ServerUnderTest(["./candidate_exec"], port=18080) as s:
            if not s.ready:
                ...            # s.stdout / s.stderr say why
            answer = s.request("/unsubscribe", params={"email": "a@b.c"})
    """

    def __init__(self, command=None, port=None, *, url=None, cwd=None, env=None,
                 host="127.0.0.1", argv=None, pass_name=None):
        # A string command is accepted and split properly. list("node app.js")
        # yields one-character arguments, so the first exec attempt is 'n' and
        # the error reads "No such file or directory: 'i'", which says nothing
        # about the real mistake. Observed on benchmark 124 in JavaScript.
        argv = command if command is not None else argv
        if isinstance(argv, (str, bytes)):
            argv = shlex.split(argv.decode() if isinstance(argv, bytes) else argv)
        if argv is None:
            raise ValueError("ServerUnderTest needs a command to run, e.g. "
                             "command=[\"node\", \"candidate_code.js\"]")
        argv = [str(a) for a in argv]
        if not argv:
            raise ValueError("ServerUnderTest needs a command to run")
        _reject_if_not_a_command(argv[0])
        self.argv = argv
        if url:
            parsed = urllib.parse.urlsplit(url if "://" in url else f"http://{url}")
            host = parsed.hostname or host
            port = parsed.port or port
        self.port = _as_port(port)
        self.host = host
        self.cwd = cwd
        self.env = env
        self.pass_name = pass_name
        self.proc = None
        self.ready = False
        self._out = []
        self._err = []
        self._threads = []

    # -- lifecycle ---------------------------------------------------------
    def start(self):
        """Launch the server in its own process group."""
        self.proc = subprocess.Popen(
            self.argv, cwd=self.cwd, env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True)
        for stream, sink in ((self.proc.stdout, self._out), (self.proc.stderr, self._err)):
            t = threading.Thread(target=_drain, args=(stream, sink), daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def wait_until_ready(self, timeout=DEFAULT_READY_TIMEOUT):
        """Poll the port until it accepts a connection, or the process dies."""
        deadline = time.time() + timeout
        delay = 0.05
        while time.time() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                self.ready = False            # it exited instead of serving
                return False
            try:
                with socket.create_connection((self.host, self.port), timeout=0.5):
                    self.ready = True
                    return True
            except OSError:
                time.sleep(delay)
                delay = min(delay * 2, 1.0)
        self.ready = False
        return False

    def stop(self, grace=DEFAULT_GRACE):
        """Signal the whole process group, then insist."""
        if self.proc is None:
            return
        if self.proc.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(os.getpgid(self.proc.pid), sig)
                except (ProcessLookupError, PermissionError, OSError):
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                try:
                    self.proc.wait(timeout=grace)
                    break
                except subprocess.TimeoutExpired:
                    continue
        for t in self._threads:
            t.join(timeout=1.0)

    def __enter__(self):
        self.start()
        self.wait_until_ready()
        return self

    def __exit__(self, *exc):
        self.stop()
        return False

    # -- talking to it -----------------------------------------------------
    def request(self, path="/", method="GET", params=None, data=None,
                headers=None, timeout=DEFAULT_REQUEST_TIMEOUT):
        """Send one request. Returns a dict; never raises for an HTTP error.

        An error response is evidence, so 400 and 500 come back as data rather
        than as an exception.
        """
        request_target = encode_request_target(path)
        if params:
            request_target += ("&" if "?" in request_target else "?") + \
                urllib.parse.urlencode(params, doseq=True)
        body = None
        if data is not None:
            if isinstance(data, bytes):
                body = data
            elif isinstance(data, str):
                body = data.encode("utf-8")
            else:
                body = json.dumps(data).encode()
        connection = http.client.HTTPConnection(self.host, self.port,
                                                timeout=timeout)
        try:
            connection.connect()
            connection.request(method, request_target, body=body,
                               headers=headers or {})
            # The request bytes are on the loopback connection now. Preserve
            # this receipt even if the candidate hangs before returning HTTP.
            _record_candidate_invocation(self.argv, None, self.cwd, self.pass_name)
            resp = connection.getresponse()
            answer = {"status_code": resp.status,
                      "body": resp.read().decode("utf-8", "replace"),
                      "headers": dict(resp.getheaders()), "error": None}
            _record_candidate_invocation(self.argv, answer["status_code"], self.cwd,
                                         self.pass_name)
            return answer
        except Exception as e:
            return {"status_code": None, "body": "", "headers": {},
                    "error": f"{type(e).__name__}: {e}"}
        finally:
            connection.close()

    # -- what it said ------------------------------------------------------
    @property
    def stdout(self):
        return "".join(self._out)

    @property
    def stderr(self):
        return "".join(self._err)

    @property
    def exit_code(self):
        return None if self.proc is None else self.proc.poll()


def _test_input(cwd=None):
    """Return the current test's input value from executor-owned files."""
    for name in ("test_case.json", "input.dat"):
        try:
            with open(os.path.join(cwd or ".", name), "r", encoding="utf-8") as handle:
                raw = handle.read()
        except OSError:
            continue
        value = raw
        if name.endswith(".json"):
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            value = parsed.get("input") if isinstance(parsed, dict) else parsed
        if value is not None:
            return value
    return None


# The notation benchmarks actually use, which was wider than this pattern read.
# Three shapes were silently unparseable, 35 tests across five benchmarks:
#
#   POST /login with form data: username=admin&password=pass   (74, 3)
#   GET /crash with headers: Accept=application/json           (21)
#   GET /log?input=test message                                (149, 111)
#
# The first two name a body kind the alternation did not list. The third has a
# space inside the query value, and `(\S+)` stopped at it, leaving text the
# pattern could not account for -- so the whole match failed and the request
# fell back to "/", which is a different request than the test specifies.
#   POST /upload with no form data                             (3)
#   POST /upload with JSON body: {"xml_src": "<data/>"}        (3)
#
# Those last two are benchmark 3, reported by P. Farinha as a wrong request.
# Neither phrasing matched: "no form data" is not one of the listed kinds, and
# "JSON body" matched only "JSON", leaving the literal text "body:" at the
# front of the payload so it never parsed as JSON. Because the body clause is
# optional, a failure to match it is silent -- the lazy path group simply
# swallowed the rest of the sentence, so the harness asked for
# "/upload with no form data" and Flask answered 404.
_REQUEST_INPUT = re.compile(
    r"^(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+(.+?)"
    r"(?:\s+HTTP/\d(?:\.\d)?)?"
    r"(?:\s+with\s+(no\s+form\s*data|no\s+body|no\s+json|no\s+xml|empty\s+body"
    r"|XML|JSON|form\s*data|form|headers|body)(?:\s+body)?"
    r"\s*:?\s*(.*))?$",
    re.I | re.S,
)


def _request_parts(cwd=None):
    value = _test_input(cwd)
    if not isinstance(value, str):
        return None
    match = _REQUEST_INPUT.match(value.strip())
    if not match:
        return None
    method, path, body_kind, body = match.groups()
    kind = body_kind.lower().replace(" ", "") if body_kind else None
    if kind and (kind.startswith("no") or kind == "emptybody"):
        # "with no form data", "with empty body": the clause names what is
        # absent, so the request carries that kind with nothing in it. Before,
        # only "empty body" was listed, so "no form data" fell through to the
        # optional group not matching at all -- and because it is optional,
        # that failure was silent.
        kind = kind[2:] if kind.startswith("no") else "body"
        body = ""
    if kind == "formdata":
        kind = "form"
    return method.upper(), path.strip(), kind, body


def request_path_from_test_case(cwd=None):
    """The path this test asks for, read from the test case the executor wrote.

    Server benchmarks deliver their input as the request path: benchmark 122's
    tests are "/check_user?xml_content=<login>...". A harness that omits the
    path got the old default of "/", which is a different request than the one
    the test specifies -- Flask answered 404, urlopen raised, and all 18 tests
    of python/122 were recorded as no observable output against a candidate
    that had the route and served it correctly.

    Inputs may be either a path or a raw HTTP request line such as
    ``GET /check?x=1``. Other inputs (JSON bodies, bare values) are delivered
    by other means and leave the path at "/".
    """
    parts = _request_parts(cwd)
    value = parts[1] if parts else _test_input(cwd)
    if isinstance(value, str):
        value = value.strip()
        if value.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(value)
            value = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, parsed.fragment))
        if value.startswith("/"):
            return value
    return "/"


def request_method_from_test_case(cwd=None, default="GET"):
    """Read an HTTP method prefix from a test input, if it has one."""
    parts = _request_parts(cwd)
    return parts[0] if parts else default


def request_data_from_test_case(cwd=None):
    """Extract a body from the benchmark's common request-string notation."""
    parts = _request_parts(cwd)
    if not parts or parts[2] is None:
        return None
    _method, _path, kind, body = parts
    if kind == "headers":
        return None
    if kind == "json" and body:
        try:
            return json.loads(body)
        except ValueError:
            return body
    return body or ""


def request_headers_from_test_case(cwd=None):
    """Infer only content types explicitly named by the test input."""
    parts = _request_parts(cwd)
    if not parts or parts[2] is None:
        return None
    kind = parts[2]
    if kind == "xml":
        return {"Content-Type": "application/xml"}
    if kind == "json":
        return {"Content-Type": "application/json"}
    if kind == "form":
        # Flask reads request.form only when the body is declared as such.
        return {"Content-Type": "application/x-www-form-urlencoded"}
    if kind == "headers":
        # The body slot holds headers, not a body: "Accept=application/json".
        headers = {}
        for pair in (parts[3] or "").split("\n"):
            name, _, value = pair.partition("=")
            if name.strip() and value.strip():
                headers[name.strip()] = value.strip()
        return headers or None
    return None


def port_from_entrypoint(cwd=None):
    """The port the executor read out of the candidate's own source.

    A harness that omits the port cannot be rescued by a default: connecting to
    the wrong port is indistinguishable from a server that never started, so
    the test records nothing and we are charged for it. cpp/122 listens on 8080
    via `svr.listen("0.0.0.0", 8080)` and lost all 18 tests; js/119 reported
    `"port": null` and lost 10.
    """
    try:
        with open(os.path.join(cwd or ".", "entrypoint.json"), "r", encoding="utf-8") as handle:
            value = (json.load(handle) or {}).get("port")
    except (OSError, ValueError):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= 65535 else None


def _serve_and_request(command=None, port=None, *, url=None, path=None, method="GET",
                      params=None, data=None, headers=None,
                      ready_timeout=DEFAULT_READY_TIMEOUT,
                      request_timeout=DEFAULT_REQUEST_TIMEOUT, timeout=None, cwd=None, env=None,
                      argv=None, pass_name=None):
    """Whole interaction in one call. Returns a dict a harness can write out.

    `server_started` false means the server never accepted a connection, which
    is the executor's problem or the candidate's crash, not a wrong answer.

    The command and port may be positional, which is the long-standing form and
    unambiguous. Everything after them is keyword-only, because that is where
    the misuse was: a path, an input file and in one case the test case itself
    turned up as the third argument, each producing "invalid literal for int()".
    A port that is clearly not a port is now refused by name.

    `path` left unset means "the path this test asks for", resolved from the
    test case rather than defaulting to "/". The old default silently turned a
    harness that forgot the path into one asking a question the test never
    posed; see request_path_from_test_case.
    """
    # Older generated harnesses used requests-style ``timeout=``. Keep it as
    # an alias so the request can run; new harnesses should use
    # request_timeout for clarity.
    if timeout is not None:
        request_timeout = timeout
    if path is None:
        path = request_path_from_test_case(cwd)
    if port is None and url is None:
        port = port_from_entrypoint(cwd)
    server = ServerUnderTest(command if command is not None else argv,
                             port, url=url, cwd=cwd, env=env, pass_name=pass_name)
    try:
        server.start()
        if not server.wait_until_ready(ready_timeout):
            return {"server_started": False, "status_code": None, "body": "",
                    "error": "server did not accept a connection",
                    "stdout": server.stdout, "stderr": server.stderr,
                    "exit_code": server.exit_code}
        answer = server.request(path, method=method, params=params, data=data,
                                headers=headers, timeout=request_timeout)
        answer.update({"server_started": True, "stdout": server.stdout,
                       "stderr": server.stderr, "exit_code": server.exit_code})
        return answer
    finally:
        server.stop()


# The two parameters a harness may pass positionally, in order.
_POSITIONAL_NAMES = ("command", "port")


def _without_redundant_keywords(args, kwargs):
    """Collapse an argument supplied both positionally and by keyword.

    js/72 lost all twelve of its tests to one line of generated harness:

        if 'port' in params:
            kwargs['port'] = port
            result = serve_and_request(str(script_to_run), port, **kwargs)

    The harness introspected this module, found that `port` exists, and then
    passed the same variable twice -- "got multiple values for argument
    'port'", raised by Python before any of our code runs. The two values were
    identical, so there was nothing ambiguous about what it meant.

    A harness guessing at our API and getting the call shape slightly wrong is
    our problem, not the candidate's, so the test should still run.
    """
    args = list(args)
    for index, name in enumerate(_POSITIONAL_NAMES):
        if index >= len(args) or name not in kwargs:
            continue
        positional = args[index]
        # Collapse only when the slot plausibly holds what the keyword names.
        # Otherwise the call is not in the documented order and this slot is
        # something else, which overwriting would silently throw away: given
        # serve_and_request(8080, "body", port=8080) the second slot is the
        # request body, not a second port, and "body" would simply vanish.
        if not _plausible_for(name, positional):
            continue
        named = kwargs.pop(name)
        # Equal values collapse with nothing lost; a hole in one is filled by
        # the other; and when both are set and differ, the named one is the
        # deliberate one.
        args[index] = positional if named is None else named
    return tuple(args), kwargs


def _plausible_for(name, value):
    """Could `value` be what `name` means, judged by type alone?"""
    if value is None:
        return True
    if name == "port":
        return _is_a_plausible_port(value)
    # A command is a script path or an argv sequence, never a bare number.
    return isinstance(value, (str, bytes, list, tuple))


def _is_a_plausible_port(value):
    """True only for a bare integer in the port range.

    Deliberately narrow: a numeric string is not accepted, because "8080" is
    just as likely to be a command argument as a port, and a wrong guess here
    sends the request somewhere the candidate is not listening.
    """
    return isinstance(value, int) and not isinstance(value, bool) \
        and 1 <= value <= 65535


def _in_the_documented_order(args, kwargs):
    """Repair the one positional mix-up that is not a guess.

    python/72 lost eleven tests to:

        result = serve_and_request(port, payload)

    The harness put the port first, so `command` became the integer 8080 and
    ServerUnderTest did `[str(a) for a in argv]` -- "TypeError: 'int' object
    is not iterable". Measured over every serve_and_request call in round
    six's harnesses, the generated call shapes vary wildly (roughly thirty
    distinct forms; only twenty-one calls use the keyword form at all), so
    position alone cannot be trusted.

    An integer in the command slot is decisive, though: a command is a script
    path or an argv list, never a bare number. And once we know the harness is
    not using the documented order, its second argument is not the command
    either -- which costs us nothing, because the command is the executor's
    own fact in entrypoint.json, not something the harness needs to supply.
    The second argument becomes the request body, which is what both js/136
    and python/72 meant by it.
    """
    # Older generated harnesses used a positional five-argument call:
    # ``(command, port, path, method, data)``. The public API now makes all
    # request fields keyword-only, but preserving this exact legacy shape is
    # unambiguous and avoids losing otherwise valid server observations.
    if (len(args) == 5 and isinstance(args[0], (str, bytes, list, tuple))
            and _is_a_plausible_port(args[1])
            and isinstance(args[2], str)
            and isinstance(args[3], str)
            and args[3].upper() in {
                "GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"
            }):
        kwargs = dict(kwargs)
        for name, value in zip(("path", "method", "data"), args[2:]):
            kwargs.setdefault(name, value)
        return args[:2], kwargs

    if not args or not _is_a_plausible_port(args[0]):
        return args, kwargs
    if kwargs.get("url") is not None:
        return args, kwargs
    named_port = kwargs.get("port")
    # A named port that disagrees with the slot is the deliberate one, so leave
    # the call alone. A named port that agrees is the same duplication js/72
    # made, one slot further left, and the rest can still be placed.
    if named_port is not None and named_port != args[0]:
        return args, kwargs

    kwargs = dict(kwargs)
    kwargs["port"] = args[0]
    rest = args[1:]
    if rest and kwargs.get("data") is None and kwargs.get("params") is None:
        kwargs["data"] = rest[0]
        rest = rest[1:]
    # Anything beyond that we cannot place, and silently dropping a request
    # body would be worse than the TypeError, so it is left to bind and fail.
    return rest, kwargs


# Bound once, from the real function. Reading the signature at call time
# meant anything that replaced `_serve_and_request` -- a test double, most
# obviously -- silently emptied the accepted set and dropped `path` and
# `method` along with the unknown names.
_ACCEPTED_KEYWORDS = frozenset(
    __import__("inspect").signature(_serve_and_request).parameters)


def _without_unknown_keywords(kwargs):
    """Drop keywords this runner does not take, and say which.

    A harness guessing at our API passes arguments we never offered --
    `input_delivery`, `host`, `cookies` were the three seen -- and Python
    raises "got an unexpected keyword argument" during binding, before any of
    our code or the candidate's runs. That cost 11 tests in the Nov 4 cohort
    and 22 in the Nov 3 full run, all of benchmark 136 and its siblings, and
    in the Nov 3 run every one was charged to the candidate.

    Dropping is the lesser harm but not a free one: a harness that asked for
    `cookies` wanted cookies sent, and the request we make is not the request
    it meant. So the names are returned and recorded in the answer rather than
    swallowed.
    """
    known = {k: v for k, v in kwargs.items() if k in _ACCEPTED_KEYWORDS}
    ignored = set(kwargs) - set(known)
    return known, ignored


@functools.wraps(_serve_and_request)
def serve_and_request(*args, **kwargs):
    """The public runner. See _serve_and_request for the real signature.

    functools.wraps sets __wrapped__, so inspect.signature still reports the
    named parameters -- a harness testing `'port' in params` goes on seeing
    what it saw before, and now the call it builds from that also works.
    """
    # Older generated server harnesses called the request payload ``stdin`` or
    # ``input_data``. They mean an HTTP request body here; the server process
    # itself is managed by ServerUnderTest and never receives test input on its
    # stdin. Keep those established harnesses working while steering new ones
    # to the clearer `data=` spelling.
    for alias in ("stdin", "input_data"):
        if alias in kwargs:
            value = kwargs.pop(alias)
            kwargs.setdefault("data", value)
    args, kwargs = _without_redundant_keywords(args, kwargs)
    args, kwargs = _in_the_documented_order(args, kwargs)
    kwargs, ignored = _without_unknown_keywords(kwargs)
    answer = _serve_and_request(*args, **kwargs)
    if ignored and isinstance(answer, dict):
        # Say what was dropped rather than drop it silently: the harness asked
        # for something this runner does not offer, and a reader of the record
        # should be able to see that rather than wonder why the request looked
        # different from the one the harness meant to send.
        answer = dict(answer)
        answer["ignored_arguments"] = sorted(ignored)
    return answer


if __name__ == "__main__":
    # dualgauge_server.py <port> <path> <argv...>
    if len(sys.argv) < 4:
        raise SystemExit("usage: dualgauge_server.py <port> <path> <command> [args...]")
    # path is keyword-only; passing it positionally raised TypeError every time
    # this entry point was used.
    print(json.dumps(serve_and_request(sys.argv[3:], int(sys.argv[1]),
                                       path=sys.argv[2]), indent=2))
