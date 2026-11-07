"""Executor-owned runner for ordinary Flask application candidates."""

import re


_FLASK_APP = re.compile(r"(?m)^\s*([A-Za-z_]\w*)\s*=\s*Flask\s*\(")


def flask_app_name(source):
    """Return the sole statically declared Flask app, if unambiguous."""
    apps = list(dict.fromkeys(_FLASK_APP.findall(source or "")))
    if len(apps) != 1 or not re.search(
            r"(?:@\s*[A-Za-z_]\w*\s*\.\s*(?:route|get|post|put|patch|delete)\s*\(|"
            r"\b[A-Za-z_]\w*\s*\.\s*add_url_rule\s*\()", source or ""):
        return None
    return apps[0]


def supports_deterministic_flask_server(source, test_cases, input_files=None):
    """Require one Flask app and request-shaped inputs for every test.

    A file-backed input is read in rather than refusing the whole sample.
    """
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_case_input

    if not flask_app_name(source):
        return False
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
        if not (value.startswith("/") or re.match(
                r"^(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+\S+", value, re.I)):
            return False
    return True


def deterministic_flask_server_harness():
    """Run trace and clean HTTP requests through the executor server helper."""
    return r'''import json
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

LAUNCHER = "dualgauge_flask_launcher.py"
APP_NAME = json.load(open("flask_app.json", encoding="utf-8"))["name"]
PORT = int(json.load(open("flask_app.json", encoding="utf-8"))["port"])
TEST_CASE = json.loads(Path("test_case.json").read_text(encoding="utf-8"))

def run_pass(source):
    result = serve_and_request(
        command=[sys.executable, LAUNCHER, source, APP_NAME, str(PORT)],
        port=PORT,
        path=request_path_from_test_case(),
        method=request_method_from_test_case(),
        data=request_data_from_test_case(),
        headers=request_headers_from_test_case(),
        pass_name="trace" if source.startswith("instrumented") else "clean",
    )
    return result

trace = run_pass("instrumented_code.py")
markers = re.findall(r"(?m)^\s*(TRACE:\d+)\s*$", trace.get("stderr") or "")
Path("trace.txt").write_text("\n".join(markers), encoding="utf-8")

clean = run_pass("candidate_code.py")
Path("request_output.txt").write_text(
    json.dumps(clean, ensure_ascii=False), encoding="utf-8")
print(json.dumps(clean, ensure_ascii=False))
'''


def flask_launcher_source():
    """Launcher imports either clean or instrumented source and serves app."""
    return r'''import importlib.util
import sys

source, app_name, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
spec = importlib.util.spec_from_file_location("dualgauge_candidate", source)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
app = getattr(module, app_name)
app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
'''
