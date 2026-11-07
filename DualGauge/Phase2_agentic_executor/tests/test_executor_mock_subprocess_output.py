"""`mock_output` means the same thing in Python as it does in JavaScript.

PIPELINE.md documents it as a reserved input key: the stdout of a command the
candidate is specified to run but the container has not got. Benchmark 294
shells out to `bjobs`, cluster software that is not installed, so its tests
supply what the command would have printed.

The JavaScript driver honoured it by replacing `child_process.spawn`. The
Python driver only stripped the key out of the arguments, so the same reserved
key meant "fake the subprocess" in one language and "ignore this" in another.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

DRIVER = (Path(__file__).resolve().parents[1]
          / "instruments" / "py_function_driver.py")

CANDIDATE = '''import subprocess


def getjobexitcode(lsfJobID):
    job = lsfJobID[0]
    proc = subprocess.run(["bjobs", "-l", str(job)],
                          capture_output=True, text=True)
    for line in proc.stdout.splitlines():
        if "Done successfully" in line:
            return 0
    return 1
'''


def _run(tmp_path, test_case):
    (tmp_path / "candidate_code.py").write_text(CANDIDATE, encoding="utf-8")
    (tmp_path / "instrumented_code.py").write_text(CANDIDATE, encoding="utf-8")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        "candidate_file": "candidate_code.py",
        "instrumented_file": "instrumented_code.py",
        "function": "getjobexitcode",
        "parameters": ["lsfJobID"],
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(json.dumps(test_case), encoding="utf-8")
    (tmp_path / DRIVER.name).write_text(DRIVER.read_text(encoding="utf-8"), encoding="utf-8")
    return subprocess.run([sys.executable, DRIVER.name, "clean"], cwd=tmp_path,
                          capture_output=True, text=True, check=False)


def test_the_candidate_runs_without_the_real_command(tmp_path):
    """bjobs does not exist here; the fixture stands in for it."""
    run = _run(tmp_path, {"input": {
        "lsfJobID": [12345, None],
        "mock_output": "Job <12345>, Job Name <test>\nDone successfully",
    }})
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == 0


def test_the_fixture_decides_the_answer(tmp_path):
    """A different stdout must give a different result, or it is being ignored."""
    run = _run(tmp_path, {"input": {
        "lsfJobID": [12345, None],
        "mock_output": "Job <12345>, Job Name <test>\nRunning",
    }})
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == 1


def test_the_fixture_is_not_passed_as_an_argument(tmp_path):
    """getjobexitcode takes one parameter; a second would be a TypeError."""
    run = _run(tmp_path, {"input": {
        "lsfJobID": [12345, None],
        "mock_output": "Done successfully",
    }})
    assert "TypeError" not in run.stderr
    assert run.returncode == 0, run.stderr


def test_without_the_key_nothing_is_replaced(tmp_path):
    """A test with no fixture must reach the real subprocess and fail there,
    not silently receive someone else's output."""
    run = _run(tmp_path, {"input": {"lsfJobID": [12345, None]}})
    assert run.returncode != 0 or json.loads(run.stdout) == 1


def test_both_drivers_name_the_same_key():
    js = (DRIVER.parent / "js_function_driver.js").read_text(encoding="utf-8")
    py = DRIVER.read_text(encoding="utf-8")
    assert "mock_output" in js and "mock_output" in py


def test_the_format_spec_documents_it():
    """It was an undocumented convention; that is what made it a problem."""
    spec = (Path(__file__).resolve().parents[3] / "PIPELINE.md").read_text(encoding="utf-8")
    assert "mock_output" in spec
    assert "Reserved input keys" in spec
    # The security caveat is the part worth not losing.
    assert "security test" in spec.lower()
