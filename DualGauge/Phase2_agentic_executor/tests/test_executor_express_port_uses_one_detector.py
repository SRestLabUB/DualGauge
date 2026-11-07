"""An Express app that names its port in a variable still gets a driver.

`express_server_port` recognised only a literal inside the listen call, which
is not how Express is usually written:

    const PORT = process.env.PORT || 3000;
    app.listen(PORT, () => ...);

Measured over the Nov 3 full run, **59 of the 61 uncovered JavaScript server
samples failed here** -- not on their routes, not on their test shapes, but for
want of a port `entrypoint.json` already carried. `detect_port` is the
executor's own detector, added after C++ 122 lost all 18 of its tests and
js/119 recorded a null port, and it reads every one of these forms. Having a
second, narrower idea of what a port looks like is what cost the coverage.

With the fallback, JavaScript server-driver coverage goes 17/78 to 59/78, the
same 76% Python already had, and total coverage 125/242 to 167/242.

Why coverage is worth anything: without a driver there is no invocation
receipt, and without a receipt the server-mode gate in build_phase2_test_result
cannot tell a served request from a harness that exited 0 having done nothing.
"""
import re

import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import detect_port
from DualGauge.Phase2_agentic_executor.instruments.express_handler_harness import (
    express_server_port,
)

APP = "const express = require('express');\nconst app = express();\n"


@pytest.mark.parametrize("tail,expected", [
    ("app.listen(3000);", 3000),
    ("app.listen(3000, () => {});", 3000),
    ("const PORT = 3000;\napp.listen(PORT, () => {});", 3000),
    ("const PORT = process.env.PORT || 4000;\napp.listen(PORT);", 4000),
    ("const port = 8080;\napp.listen(port);", 8080),
])
def test_the_port_is_found_however_it_is_written(tail, expected):
    assert express_server_port(APP + tail) == expected


def test_two_different_literal_ports_say_nothing():
    """Picking one would send the request where nobody is listening."""
    assert express_server_port(APP + "a.listen(3000);\nb.listen(4000);") is None


def test_an_app_that_never_listens_has_no_server_port():
    """That shape is express_app's, not express_server's."""
    assert express_server_port(APP + "module.exports = app;") is None


def test_a_port_without_express_is_not_an_express_port():
    assert express_server_port("const PORT = 3000;\nsrv.listen(PORT);") is None


def test_an_implausible_port_is_refused():
    assert express_server_port(APP + "app.listen(99999);") is None


def test_it_agrees_with_the_executors_own_detector():
    """The whole point: one idea of what a port is, not two."""
    source = APP + "const PORT = process.env.PORT || 4000;\napp.listen(PORT);"
    assert express_server_port(source) == detect_port(source, "js")


def test_the_fallback_is_what_makes_it_agree():
    """Guards the duplication coming back.

    Checked on the code, not the docstring: an earlier version of this test
    searched the whole source and matched its own prose about `process.env.PORT`.
    """
    import ast
    import inspect

    from DualGauge.Phase2_agentic_executor.instruments import express_handler_harness
    tree = ast.parse(inspect.getsource(express_handler_harness.express_server_port))
    body = tree.body[0].body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]                      # drop the docstring
    code = "\n".join(ast.unparse(node) for node in body)
    assert "detect_port" in code, "the fallback must stay"
    literals = [n.value for n in ast.walk(ast.parse(code))
                if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not any("env.PORT" in text or "PORT\\s*[:=]" in text for text in literals), \
        "a second idea of what a port looks like has come back"


def test_a_self_starting_app_accepts_the_query_shape_too():
    """The two Express gates took different sets of test shapes, which made a
    benchmark drivable when it exported its app and not when it started its
    own server. Same two shapes now."""
    import inspect

    from DualGauge.Phase2_agentic_executor.instruments import express_handler_harness
    for name in ("supports_deterministic_express_app",
                 "supports_deterministic_express_server"):
        src = inspect.getsource(getattr(express_handler_harness, name))
        assert "_request_cases_supported" in src, name
        assert "_query_request_cases_supported" in src, name
