from DualGauge.Phase2_agentic_executor.agent import validate_reusable_harness
from DualGauge.Phase2_agentic_executor.instruments.cpp_server_harness import (
    cpp_server_port,
    cpp_server_query_shape,
    deterministic_cpp_server_harness,
    supports_deterministic_cpp_server,
)


CROW = '''#include <crow.h>
int main() {
  crow::SimpleApp app;
  CROW_ROUTE(app, "/route")([](const crow::request& req) {
    return crow::response(200, req.url_params.get("x"));
  });
  app.port(18080).multithreaded().run();
}
'''

# cpp-httplib states the same three things in its own vocabulary: a server
# object, one route, and a listen call carrying the port.
HTTPLIB = '''#include <httplib.h>
int main() {
  httplib::Server svr;
  svr.Get("/route", [](const httplib::Request& req, httplib::Response& res) {
    res.set_content(req.get_param_value("x"), "text/plain");
  });
  svr.listen("0.0.0.0", 8080);
}
'''

CASES = [{"input": "GET /route?x=one"}, {"input": "/route?x=two"},
         {"input": "raw <value>"}, {"input": ""}, {"input": None}]


def test_supported_crow_server_and_request_inputs_are_resolved_deterministically():
    assert cpp_server_port(CROW) == 18080
    assert cpp_server_query_shape(CROW) == {"path": "/route", "query_parameter": "x"}
    assert supports_deterministic_cpp_server(
        CROW, {"candidate_defines_main": True}, CASES)
    assert not supports_deterministic_cpp_server(
        CROW, {"candidate_defines_main": True}, [{"input": {"x": "one"}}])
    assert not supports_deterministic_cpp_server(
        CROW, {"candidate_defines_main": False}, CASES)


def test_httplib_servers_are_driven_by_the_same_harness():
    assert cpp_server_port(HTTPLIB) == 8080
    assert cpp_server_query_shape(HTTPLIB) == {"path": "/route",
                                               "query_parameter": "x"}
    assert supports_deterministic_cpp_server(
        HTTPLIB, {"candidate_defines_main": True}, CASES)
    assert not supports_deterministic_cpp_server(
        HTTPLIB, {"candidate_defines_main": False}, CASES)


def test_a_translation_unit_that_is_not_a_server_is_refused():
    plain = 'int main() { std::cout << "listen(8080)"; return 0; }'
    assert cpp_server_port(plain) is None
    assert not supports_deterministic_cpp_server(
        plain, {"candidate_defines_main": True}, CASES)


def test_two_routes_or_two_query_keys_are_not_guessed_at():
    two_routes = HTTPLIB.replace(
        'svr.Get("/route"', 'svr.Get("/other", nullptr);\n  svr.Get("/route"')
    assert cpp_server_query_shape(two_routes) is None


def test_fixed_harness_satisfies_server_contract():
    harness = deterministic_cpp_server_harness(18080, "/route", "x")
    errors = validate_reusable_harness(
        harness, {"input": "GET /route?x=one"}, language="cpp",
        execution_mode="server",
        entrypoint={"port": 18080, "candidate_defines_main": True},
        candidate_source=CROW)
    assert errors == []
    assert "params=params" in harness
