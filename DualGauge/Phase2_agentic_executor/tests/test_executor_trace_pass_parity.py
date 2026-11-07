"""A passing clean run is not enough when the trace pass exercised something else."""

from DualGauge.Phase2_agentic_executor import agent


def _python_trace_harness():
    return '''
import subprocess, sys
script = "instrumented_code.py"
trace = subprocess.run([sys.executable, "-u", script],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
open("trace.txt", "w").write(trace.stderr.decode())
'''


def test_python_trace_contract_rejects_module_only_trace_for_resolved_function():
    source = "from datetime import datetime\n\ndef get_time_period(hour=None):\n    return 'morning'\n"
    entry = {"function": "get_time_period", "runs_on_load": True,
             "input_delivery": "neither"}
    errors = agent.validate_reusable_harness(
        "import json\nopen('test_case.json')\nopen('input.dat')\n"
        "'instrumented_code.py'\nopen('trace.txt')\n" + _python_trace_harness(),
        {}, language="py", execution_mode="client", entrypoint=entry,
        candidate_source=source)
    assert any("runs the instrumented module by itself" in error for error in errors)


def test_python_script_trace_is_allowed_when_main_guard_calls_resolved_function():
    source = (
        "def main():\n    return 0\n\n"
        "if __name__ == '__main__':\n    main()\n")
    assert not agent._function_trace_runs_module_without_call(
        _python_trace_harness(), "py",
        {"function": "main", "runs_on_load": True}, source)


def test_javascript_trace_contract_requires_node_stderr_to_be_saved():
    bad = '''
import subprocess
proc = subprocess.run(["node", "harness_node_driver.js"], capture_output=True, text=True)
open("trace.txt", "w").write("DRIVER_START\\n")
print(proc.stdout)
'''
    errors = agent.validate_reusable_harness(
        "import json\nopen('test_case.json')\nopen('input.dat')\n"
        "'instrumented_code.js'\nopen('trace.txt')\n" + bad,
        {}, language="js", execution_mode="client",
        entrypoint={"function": "solve", "runs_on_load": False})
    assert any("Persist stderr from the instrumented Node invocation" in error
               for error in errors)


def test_javascript_trace_contract_accepts_stderr_written_to_trace_file():
    good = '''
import subprocess
proc = subprocess.run(["node", "driver.js"], capture_output=True, text=True)
open("trace.txt", "w").write(proc.stderr or "")
'''
    assert agent._writes_subprocess_stderr_to_trace(good)


def test_cpp_trace_contract_requires_executor_build_and_test_stdin():
    harness = '''
import subprocess
subprocess.run(["g++", "instrumented_code.cpp", "-o", "trace_exec"])
subprocess.run(["./trace_exec"], stdin=None, capture_output=True)
subprocess.run(["g++", "candidate_code.cpp", "-o", "a.out"])
open("test_case.json"); open("input.dat"); open("build_flags.txt")
open("trace.txt")
'''
    errors = agent.validate_reusable_harness(
        harness, {}, language="cpp", execution_mode="client",
        entrypoint={"candidate_defines_main": True})
    assert any("build_trace.sh and build_clean.sh" in error for error in errors)
    assert any("trace executable must receive the current test input" in error
               for error in errors)
