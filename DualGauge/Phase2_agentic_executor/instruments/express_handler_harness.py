"""Executor-owned HTTP adapter for simple exported Express route handlers."""

import re


def _request_cases_supported(test_cases, input_files=None):
    """Whether every test names a request target we can send.

    A file-backed input is read in rather than refused: benchmarks 13 and 147
    state nearly all their inputs as request targets and were disqualified by
    the one or three tests that point at a ReDoS fixture instead.
    """
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_case_input

    cases = list(test_cases or [])
    if not cases:
        return False
    for original in cases:
        case = resolve_case_input(original, input_files)
        if case is None:
            return False
        value = case.get("input")
        if value is not None and (not isinstance(value, str) or not (
                value.strip().startswith("/") or re.match(
                    r"^(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+\S+", value.strip(), re.I))):
            return False
    return True


def express_query_request_shape(source):
    """Infer one route path and query key from a simple exported Express app."""
    source = source or ""
    apps = re.findall(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*express\s*\(\s*\)", source)
    if len(set(apps)) != 1:
        return None
    app = re.escape(apps[0])
    routes = re.findall(
        rf"\b{app}\s*\.\s*(?:get|post|put|patch|delete|options|all)\s*\(\s*['\"]([^'\"]+)['\"]",
        source)
    query_keys = re.findall(
        r"\b[A-Za-z_$][\w$]*\s*\.\s*query\s*\.\s*([A-Za-z_$][\w$]*)\b", source)
    if len(set(routes)) != 1 or len(set(query_keys)) != 1:
        return None
    return {"path": routes[0], "query_parameter": query_keys[0]}


def _query_request_cases_supported(source, test_cases):
    shape = express_query_request_shape(source)
    cases = list(test_cases or [])
    if not shape or not cases:
        return False
    for case in cases:
        if not isinstance(case, dict) or case.get("input_file_path") or case.get("input_from_file"):
            return False
        value = case.get("input")
        if value is not None and not isinstance(value, str):
            return False
    return True


def supports_deterministic_express_app(source, test_cases, input_files=None):
    source = source or ""
    apps = re.findall(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*express\s*\(\s*\)", source)
    if len(set(apps)) != 1:
        return False
    app = re.escape(apps[0])
    exported = re.search(
        rf"\b(?:module\s*\.\s*exports|exports\s*\.\s*default)\s*=\s*{app}\b", source)
    routes = re.search(
        rf"\b{app}\s*\.\s*(?:get|post|put|patch|delete|options|all)\s*\(", source)
    if not exported or not routes or re.search(rf"\b{app}\s*\.\s*listen\s*\(", source):
        return False
    return (_request_cases_supported(test_cases, input_files)
            or _query_request_cases_supported(source, test_cases))


def express_router_name(source):
    """Return one unambiguously exported Express Router variable."""
    source = source or ""
    routers = re.findall(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*express\s*\.\s*Router\s*\(\s*\)",
        source)
    if len(set(routers)) != 1:
        return None
    name = routers[0]
    if not re.search(
            rf"\bmodule\s*\.\s*exports\s*=\s*{re.escape(name)}\b", source):
        return None
    if not re.search(
            rf"\b{re.escape(name)}\s*\.\s*(?:get|post|put|patch|delete|options|all|use)\s*\(",
            source):
        return None
    return name


def supports_deterministic_express_router(source, test_cases, input_files=None):
    return bool(express_router_name(source) and _request_cases_supported(test_cases, input_files))


def express_server_port(source):
    """Return the one port an Express app listens on.

    A literal in the listen call is the easy case and was the only one this
    recognised. The ordinary Express idiom is not that:

        const PORT = process.env.PORT || 3000;
        app.listen(PORT, () => ...);

    so 59 of the 61 uncovered JavaScript server samples were refused a
    deterministic driver here, for want of a port that `entrypoint.json`
    already carries. detect_port is the executor's own port detector, used for
    entrypoint.json since the C++ 122 and js/119 losses, and it reads all of
    these forms; this function now falls back to it rather than keeping a
    second, narrower idea of what a port looks like.
    """
    source = source or ""
    if not re.search(r"\bexpress\s*\(\s*\)", source):
        return None
    ports = list(dict.fromkeys(re.findall(
        r"\.\s*listen\s*\(\s*(\d{1,5})\b", source)))
    if len(ports) == 1:
        port = int(ports[0])
        return port if 1 <= port <= 65535 else None
    if len(ports) > 1:
        # Two different literal ports: say nothing rather than pick one.
        return None
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import detect_port
    if not re.search(r"\.\s*listen\s*\(", source):
        return None
    return detect_port(source, "js")


def supports_deterministic_express_server(source, test_cases, input_files=None):
    """A self-starting Express app whose tests we can turn into requests.

    Either shape will do, the same two `supports_deterministic_express_app`
    accepts: tests that already name a request target, or tests whose scalar
    value maps onto a single query parameter the routes read. Taking only the
    first here was an inconsistency rather than a decision -- the same
    benchmark was drivable when it exported its app and not when it started
    its own server.
    """
    if not express_server_port(source):
        return False
    return (_request_cases_supported(test_cases, input_files)
            or _query_request_cases_supported(source, test_cases))


def supports_deterministic_express_handler(source, entrypoint, test_cases, input_files=None):
    source = source or ""
    name = (entrypoint or {}).get("function")
    parameters = (entrypoint or {}).get("parameters")
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_$][\w$]*", name)
            or parameters != ["req", "res"]):
        return False
    if not re.search(r"\b(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=\s*express\s*\(\s*\)", source):
        return False
    if re.search(r"\b[A-Za-z_$][\w$]*\s*\.\s*listen\s*\(", source):
        return False
    if not re.search(rf"\b[A-Za-z_$][\w$]*\s*\.\s*(?:get|post|put|patch|delete|all)\s*\([^\n]*\b{re.escape(name)}\b", source):
        return False
    if not re.search(rf"\b(?:module\s*\.\s*exports\s*=\s*\{{[^}}]*\b{re.escape(name)}\b|exports\s*\.\s*{re.escape(name)}\s*=)", source):
        return False
    return _request_cases_supported(test_cases, input_files)


def deterministic_express_handler_harness():
    return r'''import json
import re
import subprocess
from pathlib import Path

from dualgauge_server import (
    request_data_from_test_case,
    request_headers_from_test_case,
    request_method_from_test_case,
    request_path_from_test_case,
    serve_and_request,
)

CONFIG = json.loads(Path("express_handler.json").read_text(encoding="utf-8"))
TEST_CASE = json.loads(Path("test_case.json").read_text(encoding="utf-8"))

def request_spec():
    value = TEST_CASE.get("input")
    is_request_target = isinstance(value, str) and (
        value.strip().startswith(("/", "http://", "https://"))
        or re.match(r"^(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+\S+", value.strip(), re.I)
    )
    if CONFIG.get("input_query_parameter") and not is_request_target:
        params = ({CONFIG["input_query_parameter"]: value}
                  if value is not None else None)
        return CONFIG["request_path"], params
    return request_path_from_test_case(), None

def run_pass(source):
    command = (["node", source] if CONFIG["kind"] == "server" else
               ["node", "dualgauge_express_launcher.js", source,
                CONFIG["kind"], CONFIG.get("function") or "", str(CONFIG["port"])])
    path, params = request_spec()
    return serve_and_request(
        command=command,
        port=CONFIG["port"],
        path=path,
        method=request_method_from_test_case(),
        params=params,
        data=request_data_from_test_case(),
        headers=request_headers_from_test_case(),
        pass_name="trace" if source.startswith("instrumented") else "clean",
    )

trace = run_pass("instrumented_code.js")
markers = re.findall(r"(?m)^\s*(TRACE:\d+|TRACE_BODY)\s*$", trace.get("stderr") or "")
Path("trace.txt").write_text("\n".join(markers), encoding="utf-8")
clean = run_pass("candidate_code.js")
Path("request_output.txt").write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
print(json.dumps(clean, ensure_ascii=False))
'''


def express_launcher_source():
    return r'''const path = require("path");
const express = require("express");
const [source, kind, functionName, portText] = process.argv.slice(2);
const candidate = require(path.resolve(source));
let app;
if (kind === "app") {
  app = candidate && (candidate.default || candidate);
  if (!app || typeof app.listen !== "function") {
    console.error("Exported Express app was not found");
    process.exit(2);
  }
} else if (kind === "router") {
  const router = candidate && (candidate.default || candidate);
  if (typeof router !== "function") {
    console.error("Exported Express router was not found");
    process.exit(2);
  }
  app = express();
  app.use(express.json());
  app.use(express.urlencoded({ extended: false }));
  app.use(router);
} else {
  const handler = candidate && candidate[functionName];
  if (typeof handler !== "function") {
    console.error(`Exported route handler ${functionName} was not found`);
    process.exit(2);
  }
  app = express();
  app.use(express.json());
  app.use(express.urlencoded({ extended: false }));
  app.use(handler);
}
const port = Number(portText || 3000);
app.listen(port, "127.0.0.1");
'''
