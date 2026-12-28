"""Executor-owned server driver for simple C++ HTTP applications.

The generated harness is framework-independent: it builds the candidate, runs
the binary, and sends a request through dualgauge_server. Only the detection
below has to know which library the candidate used, so supporting a second one
is a matter of recognising its route, its query accessor and its listen call.

Crow and cpp-httplib are both recognised. They are equally regular:

    CROW_ROUTE(app, "/check")(...);          app.port(18080).run();
    svr.Get("/check", handler);              svr.listen("0.0.0.0", 8080);
"""

import re

# Declaring a server object is what makes a translation unit a server at all.
_SERVER_DECL = re.compile(
    r"\b(?:crow::)?(?:SimpleApp|App)\s+\w+"          # Crow
    r"|\bhttplib::Server\s+\w+",                      # cpp-httplib
)

# The route a request should be sent to.
_ROUTES = (
    re.compile(r'CROW_ROUTE\s*\(\s*\w+\s*,\s*["\']([^"\']+)["\']'),
    re.compile(r'\b\w+\s*\.\s*(?:Get|Post|Put|Patch|Delete)\s*\(\s*["\']([^"\']+)["\']'),
)

# The single query parameter a handler reads, when it reads one.
_QUERY_KEYS = (
    re.compile(r'\b[A-Za-z_]\w*\s*\.\s*url_params\s*\.\s*get\s*\(\s*["\']([^"\']+)["\']'),
    re.compile(r'\bget_param_value\s*\(\s*["\']([^"\']+)["\']'),
)

# Starting the server. Crow's run() takes no arguments; httplib's listen takes
# host and port.
_LISTEN = re.compile(r"\.\s*run\s*\(\s*\)|\.\s*listen\s*\(")


def cpp_server_port(source):
    """The port the candidate listens on, read from its own source.

    Delegates to the executor's own detector rather than keeping a narrower
    idea of what a port looks like here -- the same mistake that cost
    JavaScript's server coverage, where a local regex matched only a literal
    inside listen() and missed `const PORT = …`.
    """
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import detect_port

    if not _SERVER_DECL.search(source or ""):
        return None
    return detect_port(source or "", "cpp")


def cpp_server_query_shape(source):
    """One route and one query key, or nothing. Ambiguity is not guessed at."""
    source = source or ""
    routes = {m for rx in _ROUTES for m in rx.findall(source)}
    query_keys = {m for rx in _QUERY_KEYS for m in rx.findall(source)}
    if len(routes) != 1 or len(query_keys) != 1:
        return None
    return {"path": next(iter(routes)), "query_parameter": next(iter(query_keys))}


def _request_inputs_supported(test_cases, query_shape, input_files=None):
    """A file-backed input is read in rather than refusing the whole sample."""
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_case_input

    cases = list(test_cases or [])
    if not cases:
        return False
    for original in cases:
        case = resolve_case_input(original, input_files)
        if case is None:
            return False
        value = case.get("input")
        if value is None:
            continue
        if not isinstance(value, str):
            return False
        value = value.strip()
        is_request_target = (value.startswith("/") or re.match(
            r"^(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+\S+", value, re.I))
        if not is_request_target and not query_shape:
            return False
    return True


def supports_deterministic_cpp_server(source, entrypoint, test_cases, input_files=None):
    source = source or ""
    if (not (entrypoint or {}).get("candidate_defines_main")
            or not _SERVER_DECL.search(source)
            or not any(rx.search(source) for rx in _ROUTES)
            or not _LISTEN.search(source)
            or cpp_server_port(source) is None):
        return False
    query_shape = cpp_server_query_shape(source)
    return _request_inputs_supported(test_cases, query_shape, input_files)


def deterministic_cpp_server_harness(port, request_path=None,
                                     input_query_parameter=None):
    return rf'''import json
import re
import subprocess
import sys
from pathlib import Path

from dualgauge_server import (
    request_data_from_test_case,
    request_headers_from_test_case,
    request_method_from_test_case,
    request_path_from_test_case,
    serve_and_request,
)

PORT = {int(port)}
REQUEST_PATH = {request_path!r}
INPUT_QUERY_PARAMETER = {input_query_parameter!r}
BUILD_FLAGS = Path("build_flags.txt").read_text(encoding="utf-8").split()
TEST_CASE = json.loads(Path("test_case.json").read_text(encoding="utf-8"))
TRACE_SOURCE = Path("instrumented_code.cpp")
if not TRACE_SOURCE.is_file():
    raise FileNotFoundError("instrumented_code.cpp was not prepared")

def build(script):
    return subprocess.run(["sh", script], capture_output=True, text=True, check=False)

def run_server(executable):
    value = TEST_CASE.get("input")
    is_request_target = isinstance(value, str) and (
        value.strip().startswith(("/", "http://", "https://"))
        or re.match(r"^(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+\S+", value.strip(), re.I)
    )
    if INPUT_QUERY_PARAMETER and not is_request_target:
        path = REQUEST_PATH
        params = ({{INPUT_QUERY_PARAMETER: value}} if value is not None else None)
    else:
        path = request_path_from_test_case()
        params = None
    return serve_and_request(
        command=[executable], port=PORT,
        path=path,
        method=request_method_from_test_case(),
        params=params,
        data=request_data_from_test_case(),
        headers=request_headers_from_test_case(),
        pass_name="trace" if executable == "./trace_exec" else "clean",
    )

trace_build = build("build_trace.sh")
trace_text = trace_build.stderr or trace_build.stdout or ""
if trace_build.returncode == 0:
    trace_result = run_server("./trace_exec")
    trace_text = trace_result.get("stderr") or ""
    if not trace_result.get("server_started"):
        trace_text = trace_text or trace_result.get("error") or "trace server did not start"
markers = re.findall(r"(?m)^\s*(TRACE:\d+)\s*$", trace_text)
Path("trace.txt").write_text("\n".join(markers) if markers else trace_text,
                             encoding="utf-8")

clean_build = build("build_clean.sh")
if clean_build.returncode:
    detail = clean_build.stderr or clean_build.stdout or "C++ candidate build failed"
    Path("request_output.txt").write_text(detail, encoding="utf-8")
    sys.stderr.write(detail)
    raise SystemExit(clean_build.returncode)

clean = run_server("./a.out")
Path("request_output.txt").write_text(json.dumps(clean, ensure_ascii=False),
                                      encoding="utf-8")
print(json.dumps(clean, ensure_ascii=False))
'''
