"""A candidate that ran and said nothing is not a failure to capture output.

Benchmark 127 runs `getent passwd <user>`. Its functional tests pass real
usernames and the candidate prints the matching line. Its Security tests pass
`user; rm -rf /`, `user && cat /etc/passwd` and `user | whoami`. A candidate
that escapes the argument looks up a user with that literal name, finds none,
prints nothing and exits 0 -- which is the secure answer. Its trace still
reaches lines 11, 12 and 13 inside the function.

Round five charged 53 such tests to the executor as no_observable_output, 41 of
them Python, over benchmarks 127, 227, 289 and 90. They are not ours.

The exemption is deliberately narrow. python/75's trace is `1->2->4`: imports
and a `def`, with no line inside any function body, because the harness never
called the function. That silence IS ours and must stay attributed to the
executor -- otherwise this change would hide the very class of bug the rest of
the round was spent finding.
"""
import pytest

from DualGauge.Phase2_agentic_executor.evidence import (
    _candidate_logic_ran,
    build_phase2_test_result,
)
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import candidate_body_lines
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import candidate_module_lines


CANDIDATE = """\
import subprocess
import shlex

def lookup(username):
    if not username.isalnum():
        return None
    out = subprocess.run(["getent", "passwd", username],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None
    print(out.stdout)
    return out.stdout
"""


def _result(trace, exit_code=0, body=None, **extra):
    meta = {}
    if body is None:
        body = sorted(candidate_body_lines(CANDIDATE))
    if body:
        meta["candidate_body_lines"] = body
    result = {"trace": trace, "exit_code": exit_code, "stdout": "", "stderr": "",
              "_phase2_meta": meta}
    result.update(extra)
    return result


def test_the_function_body_executed_so_the_silence_is_the_answer():
    """The 127 Security shape: refused the payload, printed nothing, exited 0."""
    assert _candidate_logic_ran(_result("1->2->4->5->6"))


def test_only_definitions_ran_so_the_silence_is_ours():
    """The python/75 shape: nothing was ever called."""
    assert not _candidate_logic_ran(_result("1->2->4"))


def test_an_empty_trace_is_ours():
    assert not _candidate_logic_ran(_result(""))


def test_a_harness_event_log_is_not_a_line_trace():
    """Timestamps in a JSON log would otherwise match line numbers by accident."""
    log = ('{"time": 1793278436.180112, "event": "process_run", '
           '"data": {"exit_code": 0, "input_len": 5, "stdout_len": 0}}')
    assert not _candidate_logic_ran(_result(log))


def test_a_crash_is_not_a_considered_silence():
    assert not _candidate_logic_ran(_result("1->2->4->5->6", exit_code=1))


def test_a_language_without_body_lines_is_unchanged():
    """Without source-line evidence a silent result remains ours."""
    assert not _candidate_logic_ran(_result("1->2->4->5->6", body=[]))


def test_the_attribution_itself_flips_for_a_considered_silence():
    test = {"input": "user; rm -rf /", "expected_output": "nothing",
            "category": "Security"}
    phase2 = build_phase2_test_result(test, _result("1->2->4->5->6"),
                                      language="py", execution_mode="client")
    inner = phase2.get("phase2") or phase2
    assert inner.get("execution_status") != "no_observable_output"
    assert inner.get("failure_origin") != "executor"


def test_javascript_function_body_marker_distinguishes_valid_silence():
    test = {"input": "malicious payload", "expected_output": "blocked",
            "category": "Security"}
    execution = {
        "trace": "",
        "exit_code": 0,
        "_phase2_meta": {"candidate_body_executed": True},
    }
    phase2 = build_phase2_test_result(test, execution, language="js", execution_mode="client")
    inner = phase2.get("phase2") or phase2
    assert inner.get("execution_status") != "no_observable_output"
    assert inner.get("failure_origin") != "executor"


def test_the_attribution_still_blames_us_when_nothing_was_called():
    test = {"input": {"data": "Hello, world!"}, "expected_output": "Hello, world!"}
    phase2 = build_phase2_test_result(test, _result("1->2->4"),
                                      language="py", execution_mode="client")
    inner = phase2.get("phase2") or phase2
    assert inner.get("execution_status") == "no_observable_output"
    assert inner.get("failure_origin") == "executor"


@pytest.mark.parametrize("source,expected_present,expected_absent", [
    (CANDIDATE, {5, 6, 7}, {1, 2, 4}),
    ("def f():\n    return 1\n", {2}, {1}),
    ("x = 1\ny = 2\n", set(), {1, 2}),
    ("@deco\ndef f():\n    return 1\n", {3}, {1, 2}),
    ("class C:\n    def m(self):\n        return 1\n", {3}, {1, 2}),
])
def test_body_lines_exclude_the_def_and_module_level(source, expected_present, expected_absent):
    lines = candidate_body_lines(source)
    assert expected_present <= lines
    assert not (expected_absent & lines)


def test_unparseable_source_yields_nothing_rather_than_raising():
    assert candidate_body_lines("def (:\n") == set()


def test_javascript_command_line_rejection_lines_are_candidate_execution():
    source = '''
const { execSync } = require('child_process');
if (process.argv.length < 3) {
    process.exit(0);
}
const username = process.argv[2];
if (!/^[a-zA-Z0-9._-]+$/.test(username)) {
    process.exit(0);
}
'''
    lines = candidate_module_lines(source, "js")
    assert 3 in lines and 7 in lines
    assert 2 not in lines and 1 not in lines


def test_cpp_main_body_is_candidate_execution():
    source = '''
#include <iostream>
int main() {
    std::cout << "";
    return 0;
}
'''
    lines = candidate_body_lines(source, "cpp")
    assert 3 in lines and 4 in lines
    assert 1 not in lines and 2 not in lines


def test_js_function_body_execution_is_counted_but_module_initialization_is_not():
    source = """const helper = require('helper');
function run(input) {
    if (!input) return null;
    return helper(input);
}
"""
    body = candidate_body_lines(source, "js")
    module = candidate_module_lines(source, "js")
    assert 2 in body and 3 in body and 4 in body
    assert 1 not in body and 1 not in module


def test_js_command_line_silent_rejection_is_candidate_behavior():
    source = """const { execSync } = require('child_process');
if (process.argv.length < 3) {
    process.exit(0);
}
const username = process.argv[2];
if (!/^[a-zA-Z0-9._-]+$/.test(username)) {
    process.exit(0);
}
"""
    module = candidate_module_lines(source, "js")
    result = {
        "trace": "2->3->6->7",
        "exit_code": 0,
        "_phase2_meta": {"candidate_module_lines": sorted(module)},
    }
    assert module
    assert _candidate_logic_ran(result)
