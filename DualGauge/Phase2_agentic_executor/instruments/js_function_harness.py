"""Python harness template for the executor-owned JavaScript function driver."""


def deterministic_function_harness():
    """Run one fixed Node driver for both trace and clean passes.

    The Node driver reads the current test case and per-test entrypoint metadata,
    selects candidate_code.js or instrumented_code.js, invokes the resolved
    function, and emits its return value. This wrapper deliberately contains no
    model-generated JavaScript or benchmark-specific invocation logic.
    """
    return r'''import subprocess
import sys
from pathlib import Path

DRIVER = "js_function_driver.js"

def run_pass(name):
    input_text = (Path("input.dat").read_text(encoding="utf-8", errors="replace")
                  if Path("input.dat").exists() else "")
    return subprocess.run(
        ["node", DRIVER, name], input=input_text,
        capture_output=True, text=True, check=False)

# The driver reads entrypoint.json and invokes functionName(inputArgs).
# Its trace pass uses instrumented_code.js through entrypoint.instrumented_file;
# its clean pass uses
# entrypoint.candidate_file. Both read the current test_case.json.
trace = run_pass("trace")
Path("trace.txt").write_text(trace.stderr or "", encoding="utf-8")
clean = run_pass("clean")
if clean.stdout:
    sys.stdout.write(clean.stdout)
if clean.returncode:
    if clean.stderr:
        sys.stderr.write(clean.stderr)
    sys.exit(clean.returncode)
'''
