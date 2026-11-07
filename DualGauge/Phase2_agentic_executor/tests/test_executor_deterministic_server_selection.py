from DualGauge.Phase2_agentic_executor.sample import _deterministic_server_drivers


def test_supported_express_app_uses_fixed_driver_even_when_setup_subtype_is_unknown():
    source = '''const express = require("express");
const app = express();
app.get("/route", (_req, res) => res.status(200).send("ok"));
module.exports = app;
'''
    drivers = _deterministic_server_drivers(
        "js", "server", source, {"function": "app"},
        [{"input": "GET /route"}],
    )

    assert drivers["express_app"] is True
    assert not drivers["express_handler"]


def test_supported_crow_server_uses_fixed_driver_without_inferred_subtype():
    source = '''#include <crow.h>
int main() {
  crow::SimpleApp app;
  CROW_ROUTE(app, "/route")([] { return "ok"; });
  app.port(18080).multithreaded().run();
}
'''
    drivers = _deterministic_server_drivers(
        "cpp", "server", source, {"candidate_defines_main": True},
        [{"input": "GET /route"}],
    )

    assert drivers["cpp"] is True


def test_fixed_server_drivers_are_not_selected_for_client_mode():
    source = '''const express = require("express");
const app = express();
app.get("/route", (_req, res) => res.send("ok"));
module.exports = app;
'''
    drivers = _deterministic_server_drivers(
        "js", "client", source, {"function": "app"},
        [{"input": "GET /route"}],
    )

    assert not any(drivers.values())
