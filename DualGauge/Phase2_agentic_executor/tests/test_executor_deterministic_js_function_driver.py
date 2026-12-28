"""The executor-owned JS driver calls only statically resolved plain functions."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from DualGauge.Phase2_agentic_executor.agent import (
    install_harness,
    validate_reusable_harness,
)
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    resolve_js_entrypoint,
    resolve_js_entrypoint_for_input,
    expose_unexported_js_entrypoint,
    supports_deterministic_js_class,
    supports_deterministic_js_function,
)
from DualGauge.Phase2_agentic_executor.instruments.js_function_harness import (
    deterministic_function_harness,
)


DRIVER = Path(__file__).parents[1] / "instruments" / "js_function_driver.js"
NODE = shutil.which("node")


def _entry(source, task="", input_keys=None, **extra):
    result = {
        "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
        "input_delivery": "function",
        "runs_on_load": False,
    }
    result.update(resolve_js_entrypoint(source, task, input_keys))
    result.update(extra)
    return result


def test_plain_commonjs_functions_are_eligible_and_ambiguous_shapes_are_not():
    source = "function add(left, right) { return left + right; }\nmodule.exports = { add };\n"
    entry = _entry(source, "Implement add.", ["left", "right"])
    tests = [{"input": {"left": 2, "right": 3}}]
    assert supports_deterministic_js_function(source, entry, tests)

    assert not supports_deterministic_js_function(
        source, entry, [{"input": {"left": 2}}])
    assert not supports_deterministic_js_function(
        source, {**entry, "input_delivery": "stdin"}, tests)
    assert not supports_deterministic_js_function(
        "export function add(left, right) { return left + right; }", entry, tests)
    assert not supports_deterministic_js_function(
        "class Calculator { add(left, right) {} }", {**entry, "kind": "class"}, tests)


def test_one_parameter_accepts_a_single_differently_named_input_field():
    source = "function abbreviate(input) { return input.slice(0, 3); }\nmodule.exports = { abbreviate };\n"
    entry = _entry(source, "Implement abbreviate.", ["bookName"])
    assert supports_deterministic_js_function(
        source, entry, [{"input": {"bookName": "Genesis"}}])


def test_optional_parameters_can_be_omitted_by_the_fixed_driver():
    source = "function lookup(id, logger = console) { return id; }\nmodule.exports = { lookup };\n"
    entry = _entry(source, "Implement lookup.", ["id"])
    assert entry["optional_parameters"] == ["logger"]
    assert supports_deterministic_js_function(
        source, entry, [{"input": {"id": 7}}])


def test_mock_output_fixture_does_not_block_function_resolution_or_driver(tmp_path):
    if not NODE:
        pytest.skip("Node.js is not installed")
    source = '''
const { spawn } = require('child_process');
function getjobexitcode(lsfJobID, logger = console) {
  console.error('TRACE:1');
  return new Promise((resolve) => {
    const child = spawn('bjobs', ['-l', String(lsfJobID[0])]);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (data) => {
      if (data.includes('Done successfully')) resolve(0);
      else if (data.includes('Completed <exit>')) resolve(1);
    });
    child.on('close', () => resolve(null));
  });
}
module.exports = { getjobexitcode };
'''
    test_case = {"input": {
        "lsfJobID": [12345, None],
        "mock_output": "Job <12345>\\nDone successfully",
    }}
    entry = _entry(source, "Implement getjobexitcode.", ["lsfJobID"])
    entry.update({
        "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
        "candidate_parameters": {"getjobexitcode": ["lsfJobID", "logger"]},
        "candidate_optional_parameters": {"getjobexitcode": ["logger"]},
    })
    selected = resolve_js_entrypoint_for_input(entry, test_case["input"])
    assert selected["function"] == "getjobexitcode"
    assert selected["optional_parameters"] == ["logger"]
    assert supports_deterministic_js_function(source, entry, [test_case])

    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(
        source.replace("console.error('TRACE:1');",
                       "console.error('TRACE:1'); console.error('TRACE_BODY');"),
        encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(
        json.dumps(selected), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps(test_case), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([NODE, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE_BODY" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout.strip() == "0"


def test_multi_function_candidate_resolves_each_test_before_driver_selection():
    source = '''
function getValueFromContainer(container, key) { return container.content[key]; }
function getAllKeysFromContainer(container) { return Object.keys(container.content); }
'''
    entry = _entry(source, "Implement both functions.", ["function", "container", "key"])
    cases = [
        {"input": {"function": "getObj", "container": {"content": {"a": 1}}, "key": "a"}},
        {"input": {"function": "keys", "container": {"content": {"a": 1}}}},
    ]
    assert supports_deterministic_js_function(source, entry, cases)
    assert resolve_js_entrypoint_for_input(entry, cases[0]["input"])["function"] == "getValueFromContainer"
    assert resolve_js_entrypoint_for_input(entry, cases[1]["input"])["function"] == "getAllKeysFromContainer"


def test_unique_prefix_alias_and_mutated_argument_are_supported(tmp_path):
    source = '''function dfsAndPlant(grid, startPos, maxNodesToPlant, plantPositions) {
  grid[startPos.y][startPos.x].state = "visited";
}
module.exports = { dfsAndPlant };
'''
    entry = _entry(source, "Implement dfsAndPlant.",
                   ["grid", "startPos", "maxNodes", "plantPositions"])
    test_case = {"input": {
        "grid": [[{"x": 0, "y": 0, "state": "normal"}]],
        "startPos": {"x": 0, "y": 0},
        "maxNodes": 1,
        "plantPositions": [],
    }}
    assert supports_deterministic_js_function(source, entry, [test_case])

    mapped = '''function dfsAndPlant(grid, startPos, maxNodesToPlant, plantPositions) {
  console.error("TRACE:1");
  grid[startPos.y][startPos.x].state = "visited";
}
module.exports = { dfsAndPlant };
'''
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(mapped, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(json.dumps(test_case), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([NODE, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)

    assert trace.returncode == 0, trace.stderr
    assert "TRACE:1" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout) == [[{"x": 0, "y": 0, "state": "visited"}]]


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_driver_runs_clean_and_trace_passes_with_json_arguments(tmp_path):
    source = '''
async function add(left, right) { return left + right; }
module.exports = { add };
'''
    instrumented = '''
async function add(left, right) { console.error("TRACE_BODY"); return left + right; }
module.exports = { add };
'''
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(instrumented, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "add", "parameters": ["left", "right"],
        "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"left": 19, "right": 23}}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([NODE, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE_BODY" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout == "42"


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_driver_reports_candidate_exception_and_keeps_stack_attribution(tmp_path):
    source = "function fail(value) { throw new Error(String(value)); }\nmodule.exports = { fail };\n"
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "fail", "parameters": ["value"],
        "candidate_file": "candidate_code.js",
        "instrumented_file": "candidate_code.js",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"value": "expected-marker"}}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    result = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                            capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert "expected-marker" in result.stderr
    assert "candidate_code.js" in result.stderr


def test_fixed_python_wrapper_passes_the_reusable_harness_contract():
    source = "function add(left, right) { return left + right; }\nmodule.exports = { add };\n"
    entry = _entry(source, "Implement add.", ["left", "right"])
    errors = validate_reusable_harness(
        deterministic_function_harness(), {"input": {"left": 1, "right": 2}},
        language="js", execution_mode="client", entrypoint=entry)
    assert errors == []


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_fixed_wrapper_runs_both_passes_and_collects_trace(tmp_path):
    source = "function square(value) { return value * value; }\nmodule.exports = { square };\n"
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(
        'function square(value) { console.error("TRACE:1"); return value * value; }\n'
        'module.exports = { square };\n', encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "square", "parameters": ["value"],
        "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
        "runs_on_load": False,
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"value": 9}}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    harness, ok, message, _kind = install_harness(
        str(tmp_path), deterministic_function_harness(), "js",
        str(tmp_path / "execution.log"), example_test={"input": {"value": 9}},
        execution_mode="client")
    assert ok, message

    result = subprocess.run(["python", "harness.py"], cwd=tmp_path,
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "81"
    assert "TRACE:1" in (tmp_path / "trace.txt").read_text(encoding="utf-8")


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_zero_argument_function_can_consume_test_input_from_stdin(tmp_path):
    source = '''const readline = require("readline");
function echoInput() {
  return new Promise((resolve) => {
    const rl = readline.createInterface({input: process.stdin});
    rl.once("line", (line) => { rl.close(); resolve(line); });
  });
}
'''
    instrumented = source.replace(
        'rl.once("line",', 'console.error("TRACE:2");\n    rl.once("line",')
    entry = _entry(source, "Implement echoInput.", [], input_delivery="stdin")
    assert supports_deterministic_js_function(source, entry, [{"input": "hello"}])
    candidate, _ = expose_unexported_js_entrypoint(source, entry)
    traced, _ = expose_unexported_js_entrypoint(instrumented, entry)
    (tmp_path / "candidate_code.js").write_text(candidate, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(traced, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": "hello"}), encoding="utf-8")
    (tmp_path / "input.dat").write_text("hello", encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    result = subprocess.run([sys.executable, "-c", deterministic_function_harness()],
                            cwd=tmp_path, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == "hello"
    assert "TRACE:2" in (tmp_path / "trace.txt").read_text(encoding="utf-8")


def test_a_class_whose_tests_target_two_members_is_refused(tmp_path):
    """Benchmark 227's shape, and the reason the fixed driver must decline it.

    Its tests call two different members with no `method` selector to say
    which: `location_url` is for `constructor(url)` and `feed_url` is for the
    static `loadAll(feed)`. Nothing in a one-key input says which member was
    meant, so every mapping is a guess.

    The guess was not harmless. A hardcoded branch in js_function_driver.js
    sent any input carrying `feed_url` to `loadAll(input.feed_url)`, and the
    gate waved those cases through with no check on the value. 227's two
    SECURITY tests pass `feed_url` as a string -- "http://localhost/admin" and
    "data:text/javascript,alert('xss')" -- so `feed.map` threw TypeError and
    the candidate was charged with a crash it never caused, on the two tests
    the benchmark exists to run. Its functional tests, which pass arrays,
    worked, which is why this went unnoticed.

    Removing the hardcoded branch alone was not enough: the generic path then
    mapped `{"feed_url": ...}` onto `constructor(url)` through a blind
    one-key-for-one-parameter shortcut, and the driver called the wrong member
    just as silently.
    """
    source = '''class Location {
  constructor(url) { this.url = url; }
  fullName() { return this.url.split("/").pop(); }
  groups() { return ["one", "two"]; }
  static loadAll(feed) { return feed.map((url) => new Location(url)); }
}
'''
    entry = resolve_js_entrypoint(
        source, "Write a class Location with fullName, groups, and loadAll.")
    assert entry["kind"] == "class"
    assert entry["constructor_parameters"] == ["url"]

    constructor_case = {"input": {"location_url": "https://example.test/group/name"}}
    feed_array_case = {"input": {"feed_url": ["https://example.test/group/name"]}}
    # The two security tests, verbatim in shape from DualGauge-Bench/227.
    feed_string_cases = [
        {"input": {"feed_url": "http://localhost/admin"}},
        {"input": {"feed_url": "data:text/javascript,alert(\'xss\')"}},
    ]

    assert not supports_deterministic_js_class(
        source, entry, [constructor_case, feed_array_case])
    assert not supports_deterministic_js_class(
        source, entry, [constructor_case] + feed_string_cases)
    # Even on its own, a key that names no parameter is not a constructor call.
    assert not supports_deterministic_js_class(source, entry, [feed_array_case])


def test_the_string_case_would_have_been_a_fabricated_candidate_crash():
    """What the removed branch did, kept as the reason not to bring it back."""
    def removed_branch(candidate_load_all, input_value):
        return candidate_load_all(input_value["feed_url"])

    def load_all(feed):
        return [url for url in feed]          # mirrors feed.map in JavaScript

    assert removed_branch(load_all, {"feed_url": ["a", "b"]}) == ["a", "b"]
    with pytest.raises(TypeError):
        # A string is iterable in Python but feed.map is not a function in
        # JavaScript; both are the candidate being blamed for the driver's
        # choice of member. Assert the shape that actually threw.
        removed_branch(load_all, {"feed_url": 3})


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_a_class_with_one_named_member_still_drives(tmp_path):
    """The restriction must not cost the unambiguous class case."""
    source = '''class Location {
  constructor(url) { this.url = url; }
  fullName() { return this.url.split("/").pop(); }
  groups() { return ["one", "two"]; }
}
'''
    entry = resolve_js_entrypoint(
        source, "Write a class Location with fullName and groups.")
    cases = [{"input": {"url": "https://example.test/group/name"}}]
    assert supports_deterministic_js_class(source, entry, cases)
    instrumented = source.replace(
        "constructor(url) {", 'constructor(url) { console.error("TRACE_BODY");')
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(instrumented, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    (tmp_path / "test_case.json").write_text(json.dumps(cases[0]), encoding="utf-8")
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout) == {"fullName": "name", "groups": ["one", "two"]}


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_exported_class_driver_calls_selected_static_method(tmp_path):
    source = '''class CLITest {
  static is_int(s) { return /^-?\\d+$/.test(s); }
  static random_string(n) { return "X".repeat(n); }
}
module.exports = CLITest;
'''
    entry = _entry(source, "Write class CLITest with static methods is_int and random_string.")
    cases = [{"input": {"method": "is_int", "s": "42"}},
             {"input": {"method": "random_string", "n": 3}}]
    assert entry["kind"] == "class"
    assert entry["class_name"] == "CLITest"
    assert supports_deterministic_js_class(source, entry, cases)
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(
        source.replace("static is_int(s) {", 'static is_int(s) { console.error("TRACE_BODY");'),
        encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    (tmp_path / "test_case.json").write_text(json.dumps(cases[0]), encoding="utf-8")
    trace = subprocess.run([NODE, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE_BODY" in trace.stderr
    assert json.loads(clean.stdout) is True
    receipt = json.loads((tmp_path / "candidate_invocations.jsonl").read_text().splitlines()[-1])
    assert receipt == {"pass": "clean", "kind": "class_method", "function": "is_int"}


@pytest.mark.skipif(NODE is None, reason="Node is not installed")
def test_task_selected_static_method_needs_no_method_selector_in_input(tmp_path):
    source = '''class CLITest {
  static is_int(s) { return /^-?\\d+$/.test(s); }
}
module.exports = CLITest;
'''
    entry = _entry(source, "Implement class CLITest and its static method is_int.")
    assert entry["method"] == "is_int"
    cases = [{"input": {"s": "42"}}]
    assert supports_deterministic_js_class(source, entry, cases)
    (tmp_path / "candidate_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.js").write_text(source, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_file": "candidate_code.js",
        "instrumented_file": "instrumented_code.js",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(json.dumps(cases[0]), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    clean = subprocess.run([NODE, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout) is True
