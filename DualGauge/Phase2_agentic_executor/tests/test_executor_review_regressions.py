"""Behavioral regressions from the October end-to-end review; no API calls.

Each test exercises the real lifecycle rather than inspecting source text. The
scope here is deliberately narrow: the review's R01 fix direction (requiring a
recorded, valid candidate invocation before judging) and its single-execution
harness contract were NOT adopted, so nothing below asserts them.
"""
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from DualGauge.Phase2_agentic_executor import sample
from DualGauge.Phase2_agentic_executor.instruments.py_instrumenter import instrument
from DualGauge.Phase2_agentic_executor.layout import discover_input_files
from DualGauge.Phase2_agentic_executor.sandbox.service_manager import (
    AuxiliaryServiceManager,
    ServiceSetupError,
)


# A candidate that consumes its fixture: it reports what it found and then
# destroys it. Run twice against one workspace without a reset, the second run
# reports "missing".
CONSUMING_CANDIDATE = (
    'from pathlib import Path\n'
    'p = Path("victim.txt")\n'
    'if p.exists():\n'
    '    print(p.read_text().strip())\n'
    '    p.unlink()\n'
    'else:\n'
    '    print("missing")\n'
)

# A deliberately single-pass harness. The production prompts still specify a
# trace pass followed by a clean pass, and that intra-test contamination (review
# R02) remains open. This fixture runs one pass so these tests isolate the part
# that IS fixed: the executor resetting the workspace between tests and between
# retry attempts.
ONE_PASS_HARNESS = '''import subprocess
import sys

script = "instrumented_code.py"
run = subprocess.run([sys.executable, script], capture_output=True, text=True)
with open("trace.txt", "w") as handle:
    handle.write("\\n".join(l for l in run.stderr.splitlines() if l.startswith("TRACE:")))
print(run.stdout, end="")
print("\\n".join(l for l in run.stderr.splitlines() if not l.startswith("TRACE:")),
      end="", file=sys.stderr)
sys.exit(run.returncode)
'''


class HarnessModel:
    """Model stub that answers by prompt kind, not by call order.

    Any harness-generation or harness-repair prompt gets `ONE_PASS_HARNESS`;
    each output-validation prompt consumes the next scripted verdict. Keying on
    the prompt kind keeps these tests from breaking when the executor inserts an
    extra repair round.
    """

    def __init__(self, *verdicts):
        self.verdicts = list(verdicts)
        self.harness_calls = 0
        self.validations = 0

    def generate(self, prompt):
        if 'validating whether a test' in prompt:
            self.validations += 1
            return self.verdicts.pop(0) if self.verdicts else '{"match": true, "issue": null, "fix": null}'
        self.harness_calls += 1
        return '```python\n' + ONE_PASS_HARNESS + '\n```'


@pytest.mark.parametrize('source', [
    'from sys import version\nprint(1)\n',
    'import sys as system\nprint(1)\n',
    'def f():\n    import sys\nprint(1)\n',
    '"""doc"""\nfrom __future__ import annotations\nprint(1)\n',
    'import os as _dualgauge_emit_0\nprint(1)\n',
])
def test_instrumenter_import_bindings(source):
    """R10: tracing must not depend on how the candidate imports sys."""
    result = subprocess.run([sys.executable, '-c', instrument(source)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == '1'
    assert 'TRACE:' in result.stderr


@pytest.mark.parametrize('source', [
    'sys = None\nprint(1)\n',
    'print = lambda *a, **k: __import__("builtins").print("custom")\nprint(1)\n',
    'def f():\n """function doc"""\n return f.__doc__\nprint(f())\n',
    'class C:\n """class doc"""\nprint(C.__doc__)\n',
])
def test_instrumentation_preserves_candidate_semantics(source):
    """R10: instrumenting must not change what the candidate does or prints."""
    original = subprocess.run([sys.executable, '-c', source], capture_output=True, text=True)
    traced = subprocess.run([sys.executable, '-c', instrument(source)], capture_output=True, text=True)
    assert traced.returncode == original.returncode == 0, traced.stderr
    assert traced.stdout == original.stdout
    assert 'TRACE:' in traced.stderr


def test_setup_failure_releases_resources(tmp_path):
    """R08: a fault before the test loop still releases every resource."""
    class Docker:
        cleaned = closed = False

        def create_container(self, **kw):
            return object()

        def execute_in_container(self, *a, **kw):
            return {'exit_code': 0, 'stdout': '', 'stderr': ''}

        def cleanup_container(self, container):
            self.cleaned = True

        def close(self):
            self.closed = True

    docker = Docker()
    model = SimpleNamespace(generate=lambda prompt: 'unused')
    original = model.generate
    with patch.object(sample, 'DockerManager', lambda **kw: docker), \
            patch.object(sample, 'prepare_instrumented_source'), \
            patch.object(sample, 'infer_setup', side_effect=RuntimeError('setup failed')):
        with pytest.raises(RuntimeError, match='setup failed'):
            sample.execute_sample('print(1)', 'candidate.py', [{'input': 'x'}], [], {},
                                  model, True, 1, str(tmp_path))
    assert docker.cleaned and docker.closed
    assert model.generate is original


def test_ftp_failed_launch_is_not_a_service(tmp_path):
    """R06: FTP must use container paths and must not report a failed start."""
    class Docker:
        def execute_in_container(self, container, command, **kw):
            assert str(tmp_path) not in command
            return {'exit_code': 1, 'stderr': 'failed'}

    manager = AuxiliaryServiceManager(str(tmp_path), str(tmp_path / 'log'), True, Docker(), object())
    with pytest.raises(ServiceSetupError):
        manager._setup_ftp_service({'type': 'ftp', 'port': 2121}, 0)
    script = (tmp_path / '.svc_ftp_0.py').read_text()
    assert str(tmp_path) not in script


DECLARED_MYSQL = {'service_setup': {'services': [{'type': 'mysql'}]}}


def test_a_declared_service_that_fails_is_an_environment_fault(tmp_path):
    """R07: a service the BENCHMARK declared is required, so its absence is ours."""
    model = SimpleNamespace(
        generate=lambda prompt: (_ for _ in ()).throw(AssertionError('No harness should be generated')))
    with patch.object(sample.AuxiliaryServiceManager, 'setup',
                      return_value={'failures': [{'type': 'mysql', 'error': 'unsupported'}]}):
        records, _ = sample.execute_sample(
            'print(1)', 'candidate.py', [{'input': 'x'}], [], {}, model, False, 1, str(tmp_path),
            benchmark_metadata=DECLARED_MYSQL,
            cached_setup={'execution_mode': 'client', 'services': [{'type': 'mysql'}]})
    assert records[0]['phase2']['execution_status'] == 'environment_error'
    assert records[0]['phase2']['failure_origin'] == 'environment'
    assert not (tmp_path / 'workspace').exists(), 'the early return must release the workspace'


def test_an_inferred_service_that_fails_is_nobody_s_fault(tmp_path):
    """A service infer_setup guessed at is not required, so a failed guess is dropped.

    Benchmark 57 declares no services. In the first smoke run infer_setup
    guessed a sqlite service and pointed it at a .py file; the DDL guard
    rejected it and the whole sample was charged to the environment. A model's
    wrong guess must not inflate the environment-failure rate.
    """
    attempted = []
    model = SimpleNamespace(generate=lambda prompt: attempted.append(1) or 'print(1)')
    with patch.object(sample.AuxiliaryServiceManager, 'setup',
                      return_value={'failures': [{'type': 'sqlite', 'error': 'not SQLite DDL'}]}):
        records, stats = sample.execute_sample(
            'print(1)', 'candidate.py', [{'input': 'x'}], [], {}, model, False, 1, str(tmp_path),
            benchmark_metadata={},
            cached_setup={'execution_mode': 'client', 'services': [{'type': 'sqlite'}]})
    assert attempted, 'execution should have proceeded instead of aborting the sample'
    assert stats.get('dropped_inferred_services'), 'the dropped guess should be recorded'
    assert all(r['phase2']['failure_origin'] != 'environment' for r in records), \
        'a guessed service must not be charged to the environment'


def test_fixture_is_restored_between_tests(tmp_path):
    """R02: one test's writes must not become the next test's starting state."""
    model = HarnessModel()
    records, _ = sample.execute_sample(
        CONSUMING_CANDIDATE, 'candidate.py',
        [{'input': 'one', 'expected_output': 'fixture'}],
        [{'input': 'two', 'expected_behavior/output': 'reads the fixture'}],
        {'victim.txt': 'fixture'}, model, False, 1, str(tmp_path), timeout=30,
        cached_setup={'execution_mode': 'client', 'services': []})
    observed = [r['observed']['printed_output'].strip() for r in records]
    assert observed == ['fixture', 'fixture'], observed


def test_fixture_is_restored_before_a_retry_attempt(tmp_path):
    """R02: a retry must re-run the candidate against the original fixture."""
    model = HarnessModel('{"match": false, "issue": "n/a", "fix": "Keep the same invocation and retry"}',
                         '{"match": true, "issue": null, "fix": null}')
    records, _ = sample.execute_sample(
        CONSUMING_CANDIDATE, 'candidate.py',
        [{'input': 'x', 'expected_output': 'fixture'}], [],
        {'victim.txt': 'fixture'}, model, False, 2, str(tmp_path), timeout=30,
        cached_setup={'execution_mode': 'client', 'services': []})
    assert model.validations >= 2, 'the retry path was never taken, so this proves nothing'
    assert records[0]['observed']['printed_output'].strip() == 'fixture'
