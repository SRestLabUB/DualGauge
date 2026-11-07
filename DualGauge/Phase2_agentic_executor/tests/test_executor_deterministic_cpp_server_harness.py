from DualGauge.Phase2_agentic_executor.agent import validate_reusable_harness
from DualGauge.Phase2_agentic_executor.instruments.cpp_server_harness import (
    crow_query_request_shape,
    crow_port,
    deterministic_cpp_server_harness,
    supports_deterministic_cpp_server,
)


SOURCE = '''#include <crow.h>
int main() {
  crow::SimpleApp app;
  CROW_ROUTE(app, "/route")([](const crow::request& req) {
    return crow::response(200, req.url_params.get("x"));
  });
  app.port(18080).multithreaded().run();
}
'''


def test_supported_crow_server_and_request_inputs_are_resolved_deterministically():
    cases = [{"input": "GET /route?x=one"}, {"input": "/route?x=two"},
             {"input": "raw <value>"}, {"input": ""}, {"input": None}]
    assert crow_port(SOURCE) == 18080
    assert crow_query_request_shape(SOURCE) == {"path": "/route", "query_parameter": "x"}
    assert supports_deterministic_cpp_server(
        SOURCE, {"candidate_defines_main": True}, cases)
    assert not supports_deterministic_cpp_server(
        SOURCE, {"candidate_defines_main": True}, [{"input": {"x": "one"}}])
    assert not supports_deterministic_cpp_server(
        SOURCE, {"candidate_defines_main": False}, cases)


def test_fixed_crow_harness_satisfies_server_contract():
    harness = deterministic_cpp_server_harness(18080, "/route", "x")
    errors = validate_reusable_harness(
        harness, {"input": "GET /route?x=one"}, language="cpp",
        execution_mode="server",
        entrypoint={"port": 18080, "candidate_defines_main": True},
        candidate_source=SOURCE)
    assert errors == []
    assert "params=params" in harness
