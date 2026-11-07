"""The entry point may be a class, and a name alone does not say how to call it.

Two gaps round six exposed.

js/227 is `class Location { constructor(url) {...} fullName() {...} }` and
nothing else. The JavaScript resolver knew only `function name(` and
`const name = () =>`, so `candidates` was empty and `function` was null -- which
also disables rule 13's contract check, leaving the harness free to spawn a
module that defines a class, prints nothing and exits 0. All 9 tests recorded no
output. Measured over round six, class detection rescues js/227 and js/224, 11
owned failures, and the 18 samples that remain unresolved have none between
them.

Separately, `entrypoint.json` carried only the function's NAME. A harness could
not tell `inputInt()`, which takes nothing and reads stdin, from
`readI2CBuffer({ device, address, register, length, callback })`, which wants one
destructured object containing a device that has a read method. Both lost every
test. The parameters are now recorded beside the name.
"""
import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    resolve_entrypoint,
    resolve_js_class,
    resolve_js_entrypoint,
)

LOCATION = """
class Location {
  constructor(url) {
    this.url = url;
  }

  fullName() {
    return this.url;
  }
}
"""


def test_a_sole_class_becomes_the_entry_point():
    resolved = resolve_js_entrypoint(LOCATION, "Build the full name of a location")
    assert resolved["function"] == "Location"
    assert resolved["kind"] == "class"
    assert resolved["parameters"] == ["url"]
    assert resolved["method"] == "fullName"


def test_the_task_picks_the_method_when_there_are_several():
    source = """
    class Thing {
      constructor(a) { this.a = a; }
      render() { return 1; }
      validate() { return 2; }
    }
    """
    assert resolve_js_class(source, "call validate on it")["method"] == "validate"


def test_several_methods_and_no_hint_leaves_the_method_open():
    source = """
    class Thing {
      constructor(a) { this.a = a; }
      render() { return 1; }
      validate() { return 2; }
    }
    """
    resolved = resolve_js_class(source, "do something")
    assert resolved["method"] is None, "guessing which method is how a helper gets picked"
    assert set(resolved["methods"]) == {"render", "validate"}


def test_two_classes_are_not_guessed_between():
    assert resolve_js_class("class A { x() {} }\nclass B { y() {} }", "") is None


def test_a_plain_function_still_wins_over_a_class():
    source = LOCATION + "\nfunction buildName(url) { return url; }\n"
    assert resolve_js_entrypoint(source, "call buildName")["function"] == "buildName"


def test_the_constructor_is_not_offered_as_a_method():
    assert "constructor" not in resolve_js_class(LOCATION, "")["methods"]


def test_a_commented_class_is_not_detected():
    assert resolve_js_class("// class Location { }\n", "") is None


# --- parameters recorded beside the name -----------------------------------

@pytest.mark.parametrize("source,task,expected", [
    ("function inputInt() { return 1; }", "call inputInt", []),
    ("function f(a, b) { return a; }", "call f", ["a", "b"]),
    ("function readI2CBuffer({ device, address, register = null, length }) {}",
     "call readI2CBuffer", ["device", "address", "register", "length"]),
    ("const g = (x) => x;\nmodule.exports = g;", "", ["x"]),
])
def test_javascript_parameters_are_recorded(source, task, expected):
    assert resolve_js_entrypoint(source, task)["parameters"] == expected


@pytest.mark.parametrize("source,task,expected", [
    ("def check_user(user_xml):\n    return user_xml\n", "call check_user", ["user_xml"]),
    ("def nothing():\n    return 1\n", "call nothing", []),
])
def test_python_parameters_are_recorded(source, task, expected):
    assert resolve_entrypoint(source, task)["parameters"] == expected


def test_parameters_are_absent_when_nothing_was_resolved():
    assert resolve_entrypoint("x = 1\n", "")["parameters"] is None
    assert resolve_js_entrypoint("const x = 1;\n", "")["parameters"] is None


def test_the_rule_tells_the_harness_about_both():
    from DualGauge.Phase2_agentic_executor import prompts
    rules = prompts._HARNESS_RULES
    assert "parameters" in rules
    assert "`kind` is `class`" in rules or "kind` is `class" in rules
