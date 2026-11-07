import json
import socket
import subprocess
import sys
from pathlib import Path

from DualGauge.Phase2_agentic_executor.evidence import (
    _candidate_invocation_evidence,
    build_phase2_test_result,
)
from DualGauge.Phase2_agentic_executor.instruments.flask_server_harness import (
    deterministic_flask_server_harness,
    flask_app_name,
    flask_launcher_source,
    supports_deterministic_flask_server,
)
from DualGauge.Phase2_agentic_executor.instruments.express_handler_harness import (
    deterministic_express_handler_harness,
    express_query_request_shape,
    express_router_name,
    express_server_port,
    supports_deterministic_express_app,
    supports_deterministic_express_handler,
    supports_deterministic_express_router,
    supports_deterministic_express_server,
)
from DualGauge.Phase2_agentic_executor.instruments.py_instrumenter import instrument
from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    request_method_from_test_case,
    request_path_from_test_case,
)


SOURCE = '''from flask import Flask, request
app = Flask(__name__)
@app.route("/item", methods=["GET", "POST"])
def handle_item():
    return request.args.get("value", "empty")
'''


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_flask_detector_is_conservative_and_accepts_http_request_lines():
    cases = [{"input": "GET /item?value=hello"}, {"input": "/item?value=world"}]
    assert flask_app_name(SOURCE) == "app"
    assert supports_deterministic_flask_server(SOURCE, cases)
    assert not supports_deterministic_flask_server(SOURCE, [{"input": {"value": "hello"}}])


def test_test_case_request_line_preserves_method_and_path(tmp_path):
    (tmp_path / "test_case.json").write_text(json.dumps({"input": "POST /item?x=1"}))
    assert request_path_from_test_case(tmp_path) == "/item?x=1"
    assert request_method_from_test_case(tmp_path) == "POST"


def test_simple_exported_express_route_is_eligible_for_fixed_http_driver():
    source = '''const express = require("express");
const app = express();
function handle(req, res) { return res.status(400).json({ok: false}); }
app.get("/", handle);
module.exports = {handle};
'''
    entrypoint = {"function": "handle", "parameters": ["req", "res"]}
    cases = [{"input": "GET /?x=1"}, {"input": "/?x=2"}]
    assert supports_deterministic_express_handler(source, entrypoint, cases)
    assert not supports_deterministic_express_handler(
        source.replace("module.exports = {handle};", "module.exports = {};"), entrypoint, cases)
    assert "dualgauge_server" in deterministic_express_handler_harness()


def test_simple_exported_express_app_is_eligible_for_fixed_http_driver():
    source = '''const express = require("express");
const app = express();
app.get("/route", (req, res) => res.status(200).send("ok"));
module.exports = app;
'''
    assert supports_deterministic_express_app(source, [{"input": "GET /route"}])
    assert not supports_deterministic_express_app(
        source + "app.listen(3000);", [{"input": "GET /route"}])


def test_exported_express_app_maps_scalar_inputs_to_its_unique_query_parameter():
    source = '''const express = require("express");
const app = express();
app.get("/route", (req, res) => {
    const contentType = req.query.content_type;
    res.set("Content-Type", contentType);
});
module.exports = app;
'''
    cases = [
        {"input": "/route?content_type=text/html"},
        {"input": "text/html; <script>alert(1)</script>"},
        {"input": ""},
        {"input": None},
    ]
    assert express_query_request_shape(source) == {
        "path": "/route", "query_parameter": "content_type"}
    assert supports_deterministic_express_app(source, cases)
    harness = deterministic_express_handler_harness()
    assert "input_query_parameter" in harness
    assert "params=params" in harness


def test_exported_router_and_self_listening_server_are_eligible():
    router = '''const express = require("express");
const router = express.Router();
router.post("/upload", (_req, res) => res.send("ok"));
module.exports = router;
'''
    server = '''const express = require("express");
const app = express();
app.get("/route", (_req, res) => res.send("ok"));
app.listen(4321);
'''
    assert express_router_name(router) == "router"
    assert supports_deterministic_express_router(
        router, [{"input": "POST /upload with body: hello"}])
    assert express_server_port(server) == 4321
    assert supports_deterministic_express_server(server, [{"input": "GET /route"}])


def test_deterministic_flask_harness_invokes_and_traces_route(tmp_path):
    (tmp_path / "candidate_code.py").write_text(SOURCE)
    (tmp_path / "instrumented_code.py").write_text(instrument(SOURCE))
    (tmp_path / "dualgauge_server.py").write_text(
        Path(__file__).parents[1].joinpath("instruments", "dualgauge_server.py").read_text())
    (tmp_path / "dualgauge_flask_launcher.py").write_text(flask_launcher_source())
    port = _free_port()
    (tmp_path / "flask_app.json").write_text(json.dumps({"name": "app", "port": port}))
    (tmp_path / "test_case.json").write_text(json.dumps({"input": "GET /item?value=observed"}))
    (tmp_path / "harness.py").write_text(deterministic_flask_server_harness())

    result = subprocess.run([sys.executable, "harness.py"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    response = json.loads((tmp_path / "request_output.txt").read_text())
    assert response["status_code"] == 200
    assert response["body"] == "observed"

    trace = (tmp_path / "trace.txt").read_text()
    assert trace
    parsed = {"exit_code": 0, "trace": trace,
              "http_response": json.dumps(response),
              "_phase2_meta": {
                  "candidate_body_lines": [4],
                  "execution_mode": "server",
              }}
    assert _candidate_invocation_evidence(parsed) == "candidate_trace"
    record = build_phase2_test_result({"input": "GET /item?value=observed"}, parsed,
                                     language="py", execution_mode="server")
    assert record["phase2"]["candidate_invocation_validated"] is True
