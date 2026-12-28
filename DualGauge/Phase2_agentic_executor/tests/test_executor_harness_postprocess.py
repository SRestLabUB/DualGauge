"""Regression coverage retained from the pipeline reliability suite."""
import pytest
import shutil
import subprocess
import sys

from DualGauge.Phase2_agentic_executor import agent


class TestHarnessPostprocess:
    def test_invalid_decode_error_handler_is_normalized(self):
        source = 'text = proc.stderr.decode("replace")\n'
        result = agent.postprocess_harness(source, "py")
        assert 'proc.stderr.decode("utf-8", errors="replace")' in result

    def test_contract_rejects_isinstance_without_a_type(self):
        errors = agent.validate_reusable_harness(
            "import json\n"
            "test = json.load(open('test_case.json'))\n"
            "open('input.dat').read()\n"
            "'instrumented_code'\n"
            "'trace.txt'\n"
            "isinstance(test)\n",
            {}, language="py", execution_mode="client")
        assert any("isinstance() needs at least 2 positional arguments" in e
                   for e in errors)

    def test_contract_rejects_communicate_after_manual_stdin_close(self):
        source = '''
import subprocess
proc = subprocess.Popen(["program"], stdin=subprocess.PIPE)
proc.stdin.close()
proc.communicate()
'''
        assert agent._communicates_after_closing_stdin(source) == ["proc"]
        assert agent._communicates_after_closing_stdin(
            'proc = subprocess.Popen(["x"])\nproc.communicate()') == []

    @pytest.mark.parametrize("src", [
        'cmd = ["g++", "-w", "-std=c++17", src, "-o", "a.out", "-fprofile-arcs", "-ftest-coverage"]',
        'cmd = ["g++", "-fprofile-arcs -ftest-coverage", "x"]',
        'os.system("g++ -w x.cpp -fprofile-arcs -ftest-coverage -o a")',
    ])
    def test_gcov_flags_removed_and_std_upgraded(self, src):
        out = agent.postprocess_harness(src, "cpp")
        assert "profile-arcs" not in out and "test-coverage" not in out and "c++17" not in out
        compile(out, "harness", "exec")

    def test_contract_requires_build_flags(self):
        errors = agent.validate_reusable_harness("open('test_case.json'); open('input.dat'); 'instrumented_code'; 'trace.txt'", {}, language="cpp", execution_mode="client")
        assert any("build_flags.txt" in e for e in errors)

    def test_contract_rejects_copying_candidate_onto_itself(self):
        src = '''
from pathlib import Path
import shutil
candidate = Path("candidate_code.js")
shutil.copy(candidate, Path("candidate_code.js"))
'''
        assert agent._copies_a_file_to_itself(src) == ["candidate_code.js"]

    def test_contract_resolves_entrypoint_paths_for_copy_check(self):
        src = '''
import shutil
candidate_file = entrypoint_meta.get("candidate_file")
candidate_path = Path(candidate_file)
candidate_harness_name = "candidate_code.js"
shutil.copyfile(candidate_path, Path(candidate_harness_name))
'''
        assert agent._copies_a_file_to_itself(
            src, {"candidate_file": "candidate_code.js"}) == ["candidate_code.js"]

    def test_contract_accepts_copying_distinct_files(self):
        src = '''
from pathlib import Path
import shutil
candidate = Path("candidate_code.js")
trace = Path("instrumented_code.js")
shutil.copy(candidate, trace)
'''
        assert agent._copies_a_file_to_itself(src) == []

    def test_contract_rejects_bytes_input_in_text_subprocess_mode(self):
        src = '''
import subprocess
input_bytes = b""
input_bytes = open("input.dat", "rb").read()
subprocess.run(["node", "driver.js"], input=input_bytes, text=True)
'''
        assert agent._subprocess_uses_bytes_with_text_mode(src)

    def test_contract_accepts_string_input_in_text_subprocess_mode(self):
        src = '''
import subprocess
input_text = open("input.dat", "r").read()
subprocess.run(["node", "driver.js"], input=input_text, text=True)
'''
        assert not agent._subprocess_uses_bytes_with_text_mode(src)

    def test_js_contract_rejects_an_undeclared_module_alias(self):
        assert agent._js_uses_undeclared_module_alias(
            'driver = "if (typeof mod === \'function\') { run(mod); }"')
        assert not agent._js_uses_undeclared_module_alias(
            'driver = "const mod = require(candidatePath); run(mod);"')

    def test_triple_quoted_js_format_string_escapes_object_braces(self):
        src = '''
def build():
    script_path_json = "\\\"candidate_code.js\\\""
    function_name_json = "\\\"run\\\""
    params_json = "[]"
    driver = """
const options = {};
const script = {SCRIPT_P};
const fn = {FUNC_NAME_P};
const params = {PARAMS_P};
""".format()
'''
        sanitized, changed = agent._sanitize_harness_braces(src)
        assert changed
        compile(sanitized, "harness", "exec")

    def test_plain_js_replace_template_uses_single_javascript_braces(self):
        src = '''
def build(script_name):
    driver_template = """
const mod = require(script);
const fallback = mod || {{}};
""".replace("{SCRIPT}", script_name)
    return driver_template
'''
        sanitized, changed = agent._sanitize_harness_braces(src)
        assert changed
        compile(sanitized, "harness", "exec")
        namespace = {}
        exec(sanitized, namespace)
        assert "mod || {}" in namespace["build"]("candidate.js")

    def test_named_format_of_js_driver_preserves_javascript_braces(self):
        src = '''
driver_template = """
const mod = require("{scriptName}");
const options = {};
function run() { return options; }
"""
def build(scriptName):
    return driver_template.format(scriptName=scriptName)
'''
        sanitized, changed = agent._sanitize_harness_braces(src)
        assert changed
        namespace = {}
        exec(sanitized, namespace)
        driver = namespace["build"]("candidate.js")
        assert 'require("candidate.js")' in driver
        assert 'const options = {};' in driver
        assert 'function run() { return options; }' in driver

    def test_line_oriented_stdin_gets_newline_without_changing_other_values(self):
        src = '''
input_text = "42"
subprocess.run(["node", "driver.js"], input=input_text, text=True)
'''
        normalized, changed = agent._normalize_line_oriented_subprocess_input(src)
        assert changed
        calls = []
        namespace = {"subprocess": type("Subprocess", (), {
            "run": staticmethod(lambda *args, **kwargs: calls.append(kwargs["input"]))
        })}
        exec(normalized, namespace)
        assert namespace["input_text"] == "42"
        assert calls == ["42\n"]
        assert namespace["_dualgauge_line_input"]("42\n") == "42\n"

    def test_non_process_input_keyword_is_not_rewritten(self):
        src = 'candidate.run(input="42")\n'
        normalized, changed = agent._normalize_line_oriented_subprocess_input(src)
        assert not changed
        assert normalized == src

    def test_server_contract_catches_bad_request_arguments(self):
        errors = agent._server_runner_contract_violations(
            'serve_and_request(command=["node", "app.js"], port=8080, body=data)')
        assert any("unsupported keyword" in error for error in errors)
        assert not agent._server_runner_contract_violations(
            'ServerUnderTest(command=["node", "app.js"], port=8080, host="127.0.0.1")')

    def test_server_contract_rejects_request_path_used_as_command(self):
        errors = agent._server_runner_contract_violations(
            'serve_and_request(path, port=8080)')
        assert any("request path/input as the server command" in error
                   for error in errors)

    def test_cpp_trace_binary_must_be_executed_after_build(self):
        compile_only = '''
trace_cmd = ["g++", "instrumented_code.cpp", "-o", "trace_exec"]
subprocess.run(trace_cmd, capture_output=True, text=True)
trace_build.stderr
'''
        assert not agent._cpp_trace_executable_is_run(compile_only)
        invoked = '''
trace_cmd = ["g++", "instrumented_code.cpp", "-o", "trace_exec"]
subprocess.run(trace_cmd, capture_output=True, text=True)
subprocess.run(["./trace_exec"], stdin=open("input.dat"), capture_output=True)
'''
        assert agent._cpp_trace_executable_is_run(invoked)

    @pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
    def test_runtime_generated_node_driver_is_syntax_checked_before_execution(self, tmp_path):
        src = '''
import subprocess
with open("harness_node_driver.js", "w") as handle:
    handle.write("const broken = ;\\n")
subprocess.run(["node", "harness_node_driver.js"], check=True)
'''
        guarded, changed = agent._guard_runtime_node_drivers(src)
        assert changed
        compile(guarded, "harness.py", "exec")
        proc = subprocess.run([sys.executable, "-c", guarded], cwd=tmp_path,
                              capture_output=True, text=True, check=False)
        assert proc.returncode != 0
        assert "Executor-generated Node driver failed node --check" in proc.stderr
        assert "SyntaxError" in proc.stderr

    @pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
    def test_runtime_generated_empty_object_with_doubled_braces_is_repaired(self, tmp_path):
        src = '''import subprocess
with open("node_driver.js", "w") as handle:
    handle.write("let testCase = {{}};\\n")
subprocess.run(["node", "node_driver.js"], check=True)
'''
        guarded, changed = agent._guard_runtime_node_drivers(src)
        assert changed
        proc = subprocess.run([sys.executable, "-c", guarded], cwd=tmp_path,
                              capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert (tmp_path / "node_driver.js").read_text() == "let testCase = {};\n"

    def test_runtime_node_guard_does_not_claim_candidate_syntax_errors(self):
        guarded, changed = agent._guard_runtime_node_drivers("print('hello')\n")
        assert changed
        namespace = {}
        exec(guarded, namespace)
        assert namespace["_dualgauge_node_script"](
            ["node", "candidate_code.js"]) is None

    def test_workspace_require_path_must_match_entrypoint_metadata(self):
        entrypoint = {"candidate_file": "candidate_code.js",
                      "instrumented_file": "instrumented_code.js"}
        assert agent._js_workspace_require_mismatches(
            'const mod = require("/workspace/old_candidate.js");', entrypoint) == [
                "/workspace/old_candidate.js"]
        assert not agent._js_workspace_require_mismatches(
            'const mod = require("/workspace/instrumented_code.js");', entrypoint)

    def test_dynamic_require_path_cannot_come_from_test_input(self):
        harness = '''
driver = "const scriptName = testCase.input; const mod = require(scriptName);"
'''
        assert agent._js_dynamic_require_arguments(harness)

    def test_class_contract_requires_a_real_method_call(self):
        entrypoint = {"function": "Location", "kind": "class",
                      "methods": [{"name": "fullName"}], "runs_on_load": False}
        assert agent._ignores_a_module_that_runs_nothing(
            'new Location(url); methodName = "fullName";', entrypoint)
        assert not agent._ignores_a_module_that_runs_nothing(
            'const instance = new Location(url); instance.fullName();', entrypoint)

    def test_install_harness_adds_runtime_node_guard(self, tmp_path):
        (tmp_path / "entrypoint.json").write_text("{}", encoding="utf-8")
        harness, ok, _, _kind = agent.install_harness(
            str(tmp_path), "import subprocess\nprint('ready')\n", "js",
            str(tmp_path / "phase2.log"))
        assert ok
        assert "_dualgauge_checked_popen" in harness
        assert "node --check" in harness

    def test_contract_rejects_harness_output_verdicts(self):
        errors = agent.validate_reusable_harness(
            'print("OUTPUT_MISMATCH Expected: null Actual: None")',
            {}, language="js")
        assert any("Phase 3" in error for error in errors)

    def test_contract_rejects_expected_output_fallbacks(self):
        errors = agent.validate_reusable_harness(
            'expected = test_case.get("expected_output"); print(expected)',
            {}, language="js")
        assert any("expected output/behavior" in error for error in errors)

    def test_function_trace_must_use_the_driver(self):
        entry = {"function": "inputInt", "runs_on_load": False}
        js = 'trace_proc = subprocess.run(["node", trace_script], input=data)'
        py = 'trace_proc = subprocess.run([sys.executable, script], stdin=data)'
        assert agent._function_trace_runs_module_without_call(js, "js", entry)
        assert agent._function_trace_runs_module_without_call(py, "py", entry)
        assert not agent._function_trace_runs_module_without_call(
            'subprocess.run(["node", driver_path, trace_script])', "js", entry)
        assert not agent._function_trace_runs_module_without_call(
            js, "js", {"function": None, "runs_on_load": True})

    def test_a_unique_entrypoint_may_be_called_through_a_generic_module_export(self):
        entry = {"function": "get_root", "candidates": ["get_root"],
                 "runs_on_load": False}
        harness = '''
fn = module_exports[next(iter(module_exports))]
result = fn.apply(None, args)
'''
        assert not agent._ignores_a_module_that_runs_nothing(harness, entry)

    def test_ambiguous_entrypoints_still_require_an_explicit_call(self):
        entry = {"function": "wanted", "candidates": ["wanted", "helper"],
                 "runs_on_load": False}
        harness = 'fn = module_exports[next(iter(module_exports))]\nresult = fn.apply(None, args)'
        assert agent._ignores_a_module_that_runs_nothing(harness, entry)
