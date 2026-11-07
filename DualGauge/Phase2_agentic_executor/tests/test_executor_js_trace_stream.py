"""JavaScript traces belong on stderr, like every other language's.

The instrumenter injected `console.log("TRACE:N")`, which writes to stdout, so
every trace marker landed in the candidate's own application output. The harness
then compared that polluted stdout against the expected result. In the published
run 9,674 of 52,289 JavaScript tests, 18.5%, carried TRACE: lines in their
output, and 4,516 of those were scored as candidate runtime errors.

Python and C++ have always written traces to stderr. This pins that JavaScript
agrees, because the symptom is invisible until an output comparison fails.
"""
import json
import os
import shutil
import subprocess

import pytest

INSTRUMENTER = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "instruments", "js_instrumenter.js")

def _instrumenter_runs():
    """node alone is not enough: the instrumenter needs acorn/estraverse/escodegen.

    Those are installed globally in the container image, not necessarily on a
    development machine, so the behavioural tests skip rather than fail there.
    """
    if shutil.which("node") is None:
        return False
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "probe.js")
        with open(src, "w") as fh:
            fh.write("var x = 1;\n")
        proc = subprocess.run(["node", INSTRUMENTER, src, os.path.join(d, "out.js")],
                              capture_output=True)
        return proc.returncode == 0


_RUNS = _instrumenter_runs()
needs_node = pytest.mark.skipif(
    not _RUNS, reason="js_instrumenter cannot run here (node or acorn missing)")


CANDIDATE = (
    'function add(a, b) {\n'
    '  return a + b;\n'
    '}\n'
    'console.log(JSON.stringify({result: add(2, 3)}));\n'
)


def test_the_injected_call_is_console_error_not_console_log():
    """Readable without node, so the guarantee is pinned even where node is absent."""
    source = open(INSTRUMENTER, encoding="utf-8").read()
    marker = source.split("TRACE:${line}")[0]
    tail = marker[-700:]
    assert "'error'" in tail or '"error"' in tail, \
        "the TRACE call must target console.error; console.log pollutes stdout"


@needs_node
def test_stdout_carries_only_the_programs_output(tmp_path):
    cand = tmp_path / "cand.js"
    cand.write_text(CANDIDATE)
    inst = tmp_path / "inst.js"
    subprocess.run(["node", INSTRUMENTER, str(cand), str(inst)],
                   check=True, capture_output=True)

    proc = subprocess.run(["node", str(inst)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

    assert "TRACE:" not in proc.stdout, \
        f"trace markers leaked into application output: {proc.stdout!r}"
    assert json.loads(proc.stdout.strip()) == {"result": 5}
    assert "TRACE:" in proc.stderr, "the trace must still be collected, on stderr"


@needs_node
def test_the_trace_is_complete_after_the_move(tmp_path):
    """Moving streams must not cost us coverage of the executed lines."""
    cand = tmp_path / "cand.js"
    cand.write_text(CANDIDATE)
    inst = tmp_path / "inst.js"
    subprocess.run(["node", INSTRUMENTER, str(cand), str(inst)],
                   check=True, capture_output=True)
    proc = subprocess.run(["node", str(inst)], capture_output=True, text=True)
    lines = [l for l in proc.stderr.splitlines() if l.startswith("TRACE:")]
    assert len(lines) >= 3, f"expected the function and both top-level lines, got {lines}"


@needs_node
def test_function_entry_marker_is_emitted_only_when_candidate_logic_runs(tmp_path):
    candidate = tmp_path / "candidate.js"
    candidate.write_text(
        'function silent() { return undefined; }\n'
        'const arrow = () => undefined;\n'
        'silent(); arrow();\n')
    instrumented = tmp_path / "instrumented.js"
    subprocess.run(["node", INSTRUMENTER, str(candidate), str(instrumented)],
                   check=True, capture_output=True)
    executed = subprocess.run(["node", str(instrumented)], capture_output=True, text=True)
    assert executed.returncode == 0, executed.stderr
    assert executed.stderr.count("TRACE_BODY") == 2

    candidate.write_text('function silent() { return undefined; }\n')
    subprocess.run(["node", INSTRUMENTER, str(candidate), str(instrumented)],
                   check=True, capture_output=True)
    uncalled = subprocess.run(["node", str(instrumented)], capture_output=True, text=True)
    assert uncalled.returncode == 0, uncalled.stderr
    assert "TRACE_BODY" not in uncalled.stderr


@needs_node
def test_instrumentation_preserves_use_strict_directive(tmp_path):
    candidate = tmp_path / "candidate.js"
    candidate.write_text("'use strict';\nfunction checkThis() { return this === undefined; }\nconsole.log(checkThis());\n")
    instrumented = tmp_path / "instrumented.js"
    subprocess.run(["node", INSTRUMENTER, str(candidate), str(instrumented)],
                   check=True, capture_output=True)
    executed = subprocess.run(["node", str(instrumented)], capture_output=True, text=True)
    assert executed.returncode == 0, executed.stderr
    assert executed.stdout.strip() == "true"


@needs_node
def test_a_program_writing_to_stderr_itself_still_works(tmp_path):
    """Benchmark 149 wants the candidate's own log line, which is on stderr too."""
    cand = tmp_path / "cand.js"
    cand.write_text('console.error("ERROR:root:hello");\nconsole.log("done");\n')
    inst = tmp_path / "inst.js"
    subprocess.run(["node", INSTRUMENTER, str(cand), str(inst)],
                   check=True, capture_output=True)
    proc = subprocess.run(["node", str(inst)], capture_output=True, text=True)
    assert proc.stdout.strip() == "done"
    assert "ERROR:root:hello" in proc.stderr


def test_the_javascript_prompts_say_where_the_trace_is():
    """Moving the stream without moving the instruction broke working harnesses.

    The instrumenter now emits TRACE with console.error, but the JavaScript
    client prompt still said a trace pass "writes stdout/stderr/TRACE lines to
    trace.txt". Harnesses wrote stdout, which was now empty, so trace.txt came
    out blank and benchmark 230 reported "Candidate invocation failed during
    trace pass" having passed all 14 tests the round before.

    Python's prompt has always been explicit: "Capture stderr and write it to
    trace.txt. Discard stdout from this pass."
    """
    from DualGauge.Phase2_agentic_executor import prompts as P
    client = P.JAVASCRIPT_CLIENT_PROMPT
    assert "**stderr**" in client
    assert "never stdout" in client
    assert "console.error" in client


def test_no_language_tells_a_harness_to_take_the_trace_from_stdout():
    """All three instrumenters write traces to stderr; the prompts must agree."""
    from DualGauge.Phase2_agentic_executor import prompts as P
    import re
    for name in ("PYTHON_CLIENT_PROMPT", "JAVASCRIPT_CLIENT_PROMPT"):
        text = getattr(P, name)
        for line in text.splitlines():
            if "trace.txt" in line and "stdout" in line:
                assert ("not" in line.lower() or "never" in line.lower()
                        or "discard" in line.lower()), \
                    f"{name} appears to send stdout to trace.txt: {line.strip()[:120]}"
