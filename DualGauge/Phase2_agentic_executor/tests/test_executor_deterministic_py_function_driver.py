import json
import shutil
import subprocess
import sys
from pathlib import Path

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.instruments.py_function_harness import (
    deterministic_python_function_harness,
    supports_deterministic_python_class,
    supports_deterministic_python_function,
)
from DualGauge.Phase2_agentic_executor.instruments.py_instrumenter import instrument
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_entrypoint


DRIVER = Path(__file__).parents[1] / "instruments" / "py_function_driver.py"


def test_single_resolved_python_function_is_eligible():
    source = "def classify(hour=None):\n    return 'morning'\n"
    entrypoint = {
        "function": "classify", "parameters": ["hour"],
        "input_delivery": "neither",
    }
    assert supports_deterministic_python_function(
        source, entrypoint, [{"input": {"hour": 6}}])


def test_zero_argument_function_ignores_non_argument_test_metadata():
    source = "def current_value():\n    return 7\n"
    entrypoint = {"function": "current_value", "parameters": [],
                  "input_delivery": "neither"}
    assert supports_deterministic_python_function(
        source, entrypoint, [{"input": {"unused_context": "metadata"}}])


def test_resolved_entrypoint_with_top_level_helpers_is_eligible():
    entrypoint = {"function": "classify", "parameters": ["hour"],
                  "input_delivery": "neither"}
    assert supports_deterministic_python_function(
        "def classify(hour): return helper(hour)\ndef helper(value): return value\n",
        entrypoint, [{"input": {"hour": 6}}])


def test_unique_short_input_key_alias_is_supported_and_invoked(tmp_path):
    source = "def find_alerts(alert_name, config_text): return [alert_name, config_text]\n"
    entrypoint = {"function": "find_alerts", "parameters": ["alert_name", "config_text"],
                  "input_delivery": "neither"}
    assert supports_deterministic_python_function(
        source, entrypoint,
        [{"input": {"alert": "warning", "config_text": "rules"}}])
    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrument(source), encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entrypoint, "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(json.dumps({
        "input": {"alert": "warning", "config_text": "rules"}
    }), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout) == ["warning", "rules"]


def test_file_backed_json_input_uses_the_resolved_fixture_for_driver_selection():
    source = "def split_by_delimiter(string, delimiter): return string.split(delimiter)\n"
    entrypoint = {"function": "split_by_delimiter",
                  "parameters": ["string", "delimiter"],
                  "input_delivery": "neither"}
    tests = [{"input_file_path": "fixtures/case.json"}]
    fixtures = {"fixtures/case.json": '{"string": "a|b", "delimiter": "|"}'}
    assert supports_deterministic_python_function(
        source, entrypoint, tests, input_files=fixtures)
    assert not supports_deterministic_python_function(
        source, entrypoint, tests, input_files={})


def test_nonmatching_function_is_not_eligible():
    entrypoint = {"function": "classify", "parameters": ["hour"],
                  "input_delivery": "neither"}
    assert not supports_deterministic_python_function(
        "def other(hour): return hour\ndef helper(): return 1\n",
        entrypoint, [{"input": {"hour": 6}}])
    assert not supports_deterministic_python_function(
        "def classify(hour): return hour\n",
        {**entrypoint, "input_delivery": "stdin"}, [{"input": 6}])


def test_zero_argument_function_with_stdin_input_is_eligible():
    source = "def convert_to_int():\n    return input()\n"
    entrypoint = {"function": "convert_to_int", "parameters": [],
                  "input_delivery": "stdin"}
    assert supports_deterministic_python_function(
        source, entrypoint, [{"input": "42"}, {"input": "bad"}])


def test_positional_and_keyword_only_parameters_resolve_for_fixed_driver():
    source = "def classify(hour, /, *, strict=False): return hour"
    resolved = resolve_entrypoint(source, task_text="classify")
    assert resolved["parameters"] == ["hour", "strict"]
    assert supports_deterministic_python_function(
        source, {**resolved, "input_delivery": "neither"},
        [{"input": {"hour": 6}}])


def test_fixed_driver_invokes_same_candidate_with_trace_and_clean_passes(tmp_path):
    source = """def get_time_period(hour=None):
    if hour is None:
        hour = 6
    if 5 <= hour <= 11:
        return "morning"
    return "evening"
"""
    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrument(source), encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "get_time_period", "parameters": ["hour"],
        "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"hour": 6}}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([sys.executable, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)

    assert trace.returncode == 0, trace.stderr
    assert "TRACE:" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout == "morning"


def test_static_class_methods_are_resolved_from_the_test_method_selector():
    source = '''class CLITest:
    @staticmethod
    def is_int(s):
        return str(s).lstrip("-").isdigit()
    @staticmethod
    def random_string(n):
        return "A" * n
'''
    entrypoint = {
        "kind": "class", "class_name": "CLITest", "function": "CLITest",
        "methods": [
            {"name": "is_int", "parameters": ["s"]},
            {"name": "random_string", "parameters": ["n"]},
        ],
    }
    tests = [{"input": {"method": "is_int", "s": "42"}},
             {"input": {"method": "random_string", "n": 3}}]
    assert supports_deterministic_python_class(source, entrypoint, tests)
    assert agent.validate_reusable_harness(
        deterministic_python_function_harness(), tests[0], language="py",
        execution_mode="client", entrypoint=entrypoint,
        candidate_source=source) == []


def test_resolved_classmethod_without_test_method_field_uses_task_selected_method(tmp_path):
    source = '''class Location:
    def __init__(self, url):
        raise AssertionError("classmethod path must not instantiate Location")
    @classmethod
    def loadAll(cls, feed):
        return [feed]
'''
    entrypoint = resolve_entrypoint(source, task_text="Return Location.loadAll(feed)")
    entrypoint["input_delivery"] = "neither"
    assert entrypoint["kind"] == "class"
    assert entrypoint["method"] == "loadAll"
    assert supports_deterministic_python_class(
        source, entrypoint, [{"input": {"feed_url": "https://example.invalid/feed"}}])

    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrument(source), encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entrypoint, "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"feed_url": "https://example.invalid/feed"}}),
        encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert clean.returncode == 0, clean.stderr
    assert json.loads(clean.stdout) == ["https://example.invalid/feed"]
    receipt = json.loads((tmp_path / "candidate_invocations.jsonl").read_text().splitlines()[-1])
    assert receipt == {"pass": "clean", "kind": "class_method", "function": "loadAll"}


def test_static_class_driver_executes_the_selected_method_and_traces_it(tmp_path):
    source = '''class CLITest:
    @staticmethod
    def is_int(s):
        return str(s).lstrip("-").isdigit()
'''
    instrumented = source.replace(
        "return str(s)", "print('TRACE:1', file=__import__('sys').stderr)\n        return str(s)")
    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrumented, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "kind": "class", "class_name": "CLITest", "function": "CLITest",
        "methods": [{"name": "is_int", "parameters": ["s"]}],
        "candidate_file": "candidate_code.py", "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"method": "is_int", "s": "42"}}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([sys.executable, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE:1" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout == "true"


def test_generator_functions_are_driven_and_huge_streams_are_bounded(tmp_path):
    source = "def values(n_cycles):\n    for i in range(n_cycles):\n        yield i\n"
    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrument(source), encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "values", "parameters": ["n_cycles"],
        "input_delivery": "neither", "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"n_cycles": 2}}), encoding="utf-8")
    trace = subprocess.run([sys.executable, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE:" in trace.stderr
    assert json.loads(clean.stdout) == [0, 1]

    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"n_cycles": 1_000_000_000}}), encoding="utf-8")
    trace = subprocess.run([sys.executable, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    assert trace.returncode == 0, trace.stderr
    assert "TRACE:" in trace.stderr
    assert json.loads(clean.stdout) == {
        "__dualgauge_generator__": {"items": [0], "truncated": True}}


def test_fixed_driver_delivers_stdin_to_zero_argument_function(tmp_path):
    source = """def convert_to_int():
    value = input()
    print(f"converted={int(value)}")
"""
    (tmp_path / "candidate_code.py").write_text(source, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(instrument(source), encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "function": "convert_to_int", "parameters": [],
        "input_delivery": "stdin", "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": "42"}), encoding="utf-8")
    shutil.copyfile(DRIVER, tmp_path / DRIVER.name)

    trace = subprocess.run([sys.executable, DRIVER.name, "trace"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)
    clean = subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                           capture_output=True, text=True, check=False)

    assert trace.returncode == 0, trace.stderr
    assert "TRACE:" in trace.stderr
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout == "converted=42\n"


def test_fixed_harness_meets_reusable_contract():
    harness = deterministic_python_function_harness()
    errors = agent.validate_reusable_harness(
        harness, {"input": {"hour": 6}}, language="py",
        execution_mode="client",
        entrypoint={"function": "get_time_period", "parameters": ["hour"],
                    "input_delivery": "neither"},
        candidate_source="def get_time_period(hour=None): return 'morning'\n")
    assert errors == []
