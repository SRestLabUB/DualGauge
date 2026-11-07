"""Executor-owned server driver for simple Crow C++ applications."""

import re


def crow_port(source):
    ports = list(dict.fromkeys(re.findall(r"\.\s*port\s*\(\s*(\d{1,5})\s*\)", source or "")))
    if len(ports) != 1:
        return None
    port = int(ports[0])
    return port if 1 <= port <= 65535 else None


def crow_query_request_shape(source):
    """Infer one Crow route and query key when the tests provide scalar values."""
    source = source or ""
    routes = re.findall(r'CROW_ROUTE\s*\(\s*\w+\s*,\s*["\']([^"\']+)["\']', source)
    query_keys = re.findall(
        r'\b[A-Za-z_]\w*\s*\.\s*url_params\s*\.\s*get\s*\(\s*["\']([^"\']+)["\']',
        source)
    if len(set(routes)) != 1 or len(set(query_keys)) != 1:
        return None
    return {"path": routes[0], "query_parameter": query_keys[0]}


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
            or not re.search(r"\bCROW_ROUTE\s*\(", source)
            or not re.search(r"\b(?:crow::)?(?:SimpleApp|App)\s+\w+", source)
            or not re.search(r"\.\s*run\s*\(\s*\)", source)
            or crow_port(source) is None):
        return False
    query_shape = crow_query_request_shape(source)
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
