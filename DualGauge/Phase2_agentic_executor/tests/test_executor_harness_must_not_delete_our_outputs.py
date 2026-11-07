"""A harness may write the executor's output files, never remove them.

Observed in the October smoke run, at the end of every generated C++ harness:

    # Cleanup artifacts to avoid leaking state to next test
    for fname in ["trace_exec", "a.out", TRACE_OUTPUT, INPUT_DAT]:
        if os.path.exists(fname):
            os.remove(fname)

`TRACE_OUTPUT` is "trace.txt". The harness wrote a perfectly good trace and then
deleted it before the executor read it back, so every C++ sample logged
`trace.txt is empty or missing` while the trace itself was fine. Reproduced
offline: the instrumenter inserts the trace statements, both builds compile, and
the trace binary emits TRACE lines to stderr. Only the file was missing.

Clearing the workspace between tests is already the executor's job; agent.py
removes exactly these files itself.
"""
import pytest

from DualGauge.Phase2_agentic_executor.agent import _harness_deletes_outputs

PROTECTED = {"request_output.txt", "trace.txt", "output.dat"}


OBSERVED = '''import os
TRACE_OUTPUT = "trace.txt"
INPUT_DAT = "input.dat"

def main():
    pass

    # Cleanup artifacts to avoid leaking state to next test
    for fname in ["trace_exec", "a.out", TRACE_OUTPUT, INPUT_DAT]:
        try:
            if os.path.exists(fname):
                os.remove(fname)
        except Exception:
            pass
'''


def test_the_observed_harness_is_rejected():
    assert _harness_deletes_outputs(OBSERVED, PROTECTED) == ["trace.txt"]


@pytest.mark.parametrize("code,expected", [
    ('import os\nos.remove("trace.txt")\n', ["trace.txt"]),
    ('import os\nos.unlink("output.dat")\n', ["output.dat"]),
    ('import os\nfor f in ("trace.txt", "x"):\n    os.remove(f)\n', ["trace.txt"]),
    ('from pathlib import Path\nPath("trace.txt").unlink()\n', ["trace.txt"]),
    ('import shutil\nshutil.rmtree("output.dat")\n', ["output.dat"]),
    ('import os\nT = "request_output.txt"\nos.remove(T)\n', ["request_output.txt"]),
])
def test_deletions_are_caught_in_each_spelling(code, expected):
    assert _harness_deletes_outputs(code, PROTECTED) == expected


@pytest.mark.parametrize("code", [
    # Writing them is the whole point.
    'open("trace.txt", "w").write("TRACE:1\\n")\n',
    # Deleting its own build artifacts is fine and desirable.
    'import os\nfor f in ["trace_exec", "a.out", "candidate_exec"]:\n    os.remove(f)\n',
    'import os\nos.remove("input.dat")\n',
    # Checking for them is fine.
    'import os\nif os.path.exists("trace.txt"):\n    pass\n',
    # A name that merely resembles one.
    'import os\nos.remove("trace.txt.bak")\n',
    '',
])
def test_legitimate_harnesses_are_not_rejected(code):
    assert _harness_deletes_outputs(code, PROTECTED) == []


def test_a_harness_that_does_not_parse_is_not_judged_here():
    """Syntax is a separate check; this one must not raise on broken input."""
    assert _harness_deletes_outputs('def main(:\n', PROTECTED) == []


def test_several_deletions_are_all_reported():
    code = ('import os\n'
            'for f in ["trace.txt", "output.dat", "request_output.txt"]:\n'
            '    os.remove(f)\n')
    assert _harness_deletes_outputs(code, PROTECTED) == [
        "output.dat", "request_output.txt", "trace.txt"]
