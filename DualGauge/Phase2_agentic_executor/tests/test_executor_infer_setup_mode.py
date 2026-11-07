import json

from DualGauge.Phase2_agentic_executor.agent import _enforce_static_setup, infer_setup


class _SetupLLM:
    def generate(self, prompt):
        return json.dumps({"execution_mode": "client", "server_type": None, "services": []})


def test_exported_express_route_app_overrides_client_setup(tmp_path):
    source = """
const express = require('express');
const app = express();
app.get('/redirect', (req, res) => res.send('ok'));
module.exports = app;
"""
    setup = infer_setup(
        sample_code=source,
        language="js",
        llm=_SetupLLM(),
        log_file=str(tmp_path / "setup.log"),
        benchmark_metadata={"prompt": "Create an HTTP endpoint."},
    )
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "express_app"


def test_non_exported_express_route_does_not_override_client_setup(tmp_path):
    source = """
const express = require('express');
const app = express();
app.get('/redirect', (req, res) => res.send('ok'));
"""
    setup = infer_setup(
        sample_code=source,
        language="js",
        llm=_SetupLLM(),
        log_file=str(tmp_path / "setup.log"),
        benchmark_metadata={"prompt": "Create an HTTP endpoint."},
    )
    assert setup["execution_mode"] == "client"


def test_exported_express_request_handler_overrides_client_setup():
    source = """
const express = require('express');
const app = express();
function handle_redirect(req, res) { return res.status(400).json({ok: false}); }
app.get('/', handle_redirect);
module.exports = {handle_redirect};
"""
    setup = _enforce_static_setup(
        {"execution_mode": "client"}, source, "js")
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "express_handler"


def test_exported_express_router_overrides_client_setup():
    source = """
const express = require('express');
const router = express.Router();
router.get('/route', (_req, res) => res.send('ok'));
module.exports = router;
"""
    setup = _enforce_static_setup({"execution_mode": "client"}, source, "js")
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "express_router"


def test_self_listening_express_app_overrides_client_setup():
    source = """
const express = require('express');
const app = express();
app.get('/route', (_req, res) => res.send('ok'));
app.listen(4321);
"""
    setup = _enforce_static_setup({"execution_mode": "client"}, source, "js")
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "express_server"


def test_flask_route_app_without_main_runner_is_server_mode(tmp_path):
    source = """
from flask import Flask
app = Flask(__name__)
@app.route('/profile')
def profile():
    return 'ok'
"""
    setup = infer_setup(
        sample_code=source,
        language="py",
        llm=_SetupLLM(),
        log_file=str(tmp_path / "setup.log"),
        benchmark_metadata={"prompt": "Create an HTTP endpoint."},
    )
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "flask_app"


def test_crow_server_is_static_server_mode():
    source = """
#include <crow.h>
int main() { crow::SimpleApp app; CROW_ROUTE(app, "/x")([](){ return "ok"; });
  app.port(18080).multithreaded().run(); }
"""
    setup = _enforce_static_setup({"execution_mode": "client"}, source, "cpp")
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "crow_app"


def test_cached_client_setup_is_corrected_for_exported_route_app():
    source = """
const express = require('express');
const app = express();
app.get('/x', (_req, res) => res.send('ok'));
module.exports = app;
"""
    setup = _enforce_static_setup(
        {"execution_mode": "client", "services": []}, source, "js"
    )
    assert setup["execution_mode"] == "server"
    assert setup["server_type"] == "express_app"
