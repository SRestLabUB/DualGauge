"""The binary benchmark fixtures that never reached the workspace.

`discover_input_files` opened every fixture in text mode, so a non-UTF-8 file
raised UnicodeDecodeError into a bare `except: pass` and was dropped. Nine
SQLite databases were among the casualties.
"""
from types import SimpleNamespace
from unittest.mock import patch

from DualGauge.Phase2_agentic_executor import sample
from DualGauge.Phase2_agentic_executor.layout import discover_input_files


def test_binary_fixtures_are_loaded_and_written_to_the_workspace(tmp_path):
    """Binary benchmark fixtures were silently dropped; they must reach the workspace.

    `open(..., 'r')` raised UnicodeDecodeError on every non-UTF-8 fixture and the
    bare `except: pass` swallowed it, so SQLite databases, archives and media
    files never existed in the workspace the candidate ran in.
    """
    _, files = discover_input_files('124')
    assert 'test_dir/users.db' in files
    blob = files['test_dir/users.db']
    assert isinstance(blob, bytes) and blob.startswith(b'SQLite format 3')

    model = SimpleNamespace(
        generate=lambda prompt: (_ for _ in ()).throw(AssertionError('No harness should be generated')))
    with patch.object(sample, 'prepare_instrumented_source'), \
            patch.object(sample.AuxiliaryServiceManager, 'setup',
                         return_value={'failures': [{'type': 'mysql', 'error': 'stop before harness'}]}):
        sample.execute_sample('print(1)', 'candidate.py', [{'input': 'x'}], [], files,
                              model, False, 1, str(tmp_path), keep_workdir=True,
                              workdir_base=str(tmp_path),
                              # Declared, not inferred: an inferred failure is now
                              # dropped and would not stop before harness generation.
                              benchmark_metadata={'service_setup': {'services': [{'type': 'mysql'}]}},
                              cached_setup={'execution_mode': 'client', 'services': [{'type': 'mysql'}]})
    written = tmp_path / 'workspace' / 'test_dir' / 'users.db'
    assert written.exists(), 'binary fixture was not written to the workspace'
    assert written.read_bytes() == blob
