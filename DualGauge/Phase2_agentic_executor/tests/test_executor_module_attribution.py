"""A data file required as a module is our bug, not a missing package.

Round four recorded 73 JavaScript environment errors. Only one came from a real
service failure; the rest were "Cannot find module" where the module was the
test input: document.txt, log.txt, subdir/nested.txt, remove_me.txt, and in one
case an entire JWT. The harness had passed the input to require(), and we were
charging the image for a missing package.

Two reasons it slipped through. npm package names may legally contain dots and
slashes, so `document.txt` satisfied the package-name check. And the value is
normally a field inside the test input rather than the whole of it, so an
equality test did not see it.
"""
import pytest

from DualGauge.Phase2_agentic_executor.evidence import _harness_fault_reason


@pytest.mark.parametrize("module,test_input", [
    ("document.txt", '{"file": "document.txt"}'),
    ("log.txt", '{"path": "log.txt"}'),
    ("subdir/nested.txt", '{"p": "subdir/nested.txt"}'),
    ("remove_me.txt", '{"target": "remove_me.txt"}'),
    ("data.json", '{"cfg": "data.json"}'),
    ("users.db", '{"dbname": "users.db"}'),
    ("report.pdf", '{"doc": "report.pdf"}'),
])
def test_a_data_file_is_never_a_package(module, test_input):
    reason = _harness_fault_reason(f"Cannot find module '{module}'", test_input)
    assert reason, f"{module} should be a harness fault"
    assert "data file" in reason or "test input" in reason


def test_a_value_embedded_in_the_input_is_caught():
    """The whole JWT, which is what one benchmark actually passed."""
    token = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoiYWxpY2UifQ._5wWv"
    reason = _harness_fault_reason(f"Cannot find module '{token}'",
                                   '{"token": "%s"}' % token)
    assert reason == "harness passed the test input to require()"


@pytest.mark.parametrize("module", ["express", "lodash", "jsonwebtoken", "@scope/pkg"])
def test_a_genuine_missing_package_is_not_blamed_on_the_harness(module):
    """Charging a real packaging gap to the harness would hide it."""
    assert _harness_fault_reason(f"Cannot find module '{module}'", '{"x": 1}') is None
    assert _harness_fault_reason(f"Cannot find module '{module}'", None) is None


def test_a_package_named_in_the_input_is_not_a_false_positive():
    """A short name appearing in the input must not flip a real package."""
    assert _harness_fault_reason("Cannot find module 'fs'", '{"use": "fs"}') is None


def test_workspace_files_are_still_caught():
    assert _harness_fault_reason("Cannot find module 'instrumented_code.js'", None)


def test_temporary_node_driver_syntax_error_is_a_harness_fault():
    error = ("/tmp/tmpabc/harness_node_driver.js:6\n"
             "const script = ;\nSyntaxError: Unexpected token ')'\n")
    assert _harness_fault_reason(error) == "generated Node driver has a syntax error"
